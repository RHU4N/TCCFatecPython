"""Usuários: pesquisa, filtros, recuperação de acesso e histórico.

Senhas, hashes e salts nunca aparecem. "Último acesso" vem do LOGIN_SUCCESS
mais recente no histórico já carregado (não há gravação administrativa no login
nem leitura do histórico por linha); sem o evento, mostra "Não disponível".
"""
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QGridLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from src.services.identity import PASSWORD_HINT
from src.services.password_recovery import PasswordRecovery
from src.services.library_paths import normalize_text
from src.ui.combo import ComboBox
from src.ui.admin_common import ROLE_LABELS, format_day, format_moment, iso_day
from src.ui.admin_table import AdminTable, ChoiceFilter, Column, DateFilter, FlagFilter
from src.ui.layout_utils import build_dialog_header, fit_initial_size
from src.ui.styles import apply_theme
from src.ui.text_safety import plain_label, plain_question


class UserDialog(QDialog):
    """Cadastro e edição de uma conta."""
    def __init__(self, parent, user=None):
        super().__init__(parent)
        apply_theme(QApplication.instance())
        title_text = "Editar usuário" if user else "Novo usuário"
        self.setWindowTitle(title_text)
        self.resize(520, 580)
        self.setMinimumSize(420, 360)
        self.user = user

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(build_dialog_header("FATEC  •  USUÁRIOS", title_text))

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(20, 14, 20, 16)
        body_layout.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(10)

        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setObjectName("noticeBox")
        content_layout.addWidget(self.note)

        card = QFrame()
        card.setObjectName("dialogCard")
        self.form = form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        form.setVerticalSpacing(8)
        self.ra = QLineEdit(user.ra if user else "")
        self.name = QLineEdit(user.nome if user else "")
        self.email = QLineEdit(user.email_institucional if user else "")
        self.role = ComboBox()
        self.role.addItem("Aluno", "STUDENT")
        self.role.addItem("Administrador", "ADMIN")
        self.role.setCurrentIndex(max(0, self.role.findData(user.role if user else "STUDENT")))
        self.active = QCheckBox("Conta ativa")
        self.active.setChecked(user.active if user else True)
        for label, widget in (
            ("Perfil", self.role),
            ("RA", self.ra),
            ("Nome", self.name),
            ("E-mail institucional", self.email),
        ):
            widget.setAccessibleName(label)
            form.addRow(label + ":", widget)
        form.addRow(self.active)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setToolTip(PASSWORD_HINT)
        self.temporary = QCheckBox("Exigir troca da senha no primeiro acesso")
        self.temporary.setChecked(True)
        if not user:
            self.password.setPlaceholderText("Ao menos 8 caracteres, com letras e números")
            form.addRow("Senha inicial:", self.password)
            form.addRow(self.temporary)
        content_layout.addWidget(card)
        content_layout.addStretch(1)
        scroll.setWidget(content)
        body_layout.addWidget(scroll, 1)

        self.role.currentIndexChanged.connect(lambda _index: self._sync_role_fields())
        self._sync_role_fields()

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Salvar")
        buttons.button(QDialogButtonBox.Save).setProperty("variant", "primary")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        body_layout.addWidget(buttons)
        outer.addWidget(body, 1)
        fit_initial_size(self)

    def _sync_role_fields(self):
        is_admin = self.role.currentData() == "ADMIN"
        show_ra = (not is_admin) or bool(self.user and self.user.ra)
        self.form.setRowVisible(self.ra, show_ra)
        self.form.labelForField(self.ra).setText("Identificador legado (opcional):" if is_admin else "RA:")
        self.form.labelForField(self.name).setText("Nome (opcional):" if is_admin else "Nome:")
        self.form.labelForField(self.email).setText("E-mail administrativo:" if is_admin else "E-mail institucional:")
        self.email.setPlaceholderText("biblioteca@exemplo.com" if is_admin else "nome@aluno.cps.sp.gov.br")
        if is_admin:
            self.note.setText(
                "Contas de administrador autenticam por e-mail e senha (qualquer domínio válido). "
                "Alterar ou criar administradores exige permissão Windows na pasta administrativa."
            )
        else:
            self.note.setText(
                "O e-mail de alunos precisa ter um domínio autorizado. E-mails antigos continuam válidos se não forem alterados. "
                "O e-mail não é verificado junto à instituição."
            )


class CodeDialog(QDialog):
    """Mostra o código de recuperação UMA vez; ele não é gravado."""

    def __init__(self, parent, user, code, expires_at, title="Código de recuperação gerado"):
        super().__init__(parent)
        apply_theme(QApplication.instance())
        self.setWindowTitle(title)
        self.resize(500, 380)
        self.setMinimumSize(380, 300)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(build_dialog_header("FATEC  •  USUÁRIOS", title))

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(20, 14, 20, 16)
        layout.setSpacing(10)
        identity_text = f"{user.display_name} ({user.ra})" if getattr(user, "ra", "") else user.display_name
        layout.addWidget(plain_label(f"Conta: {identity_text}"))
        code_label = plain_label(code)
        code_label.setObjectName("recoveryKeyBox")
        code_label.setAlignment(Qt.AlignCenter)
        code_label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(code_label)
        if expires_at:
            message = (f"Válido até {format_moment(expires_at)} e somente uma vez. Entregue presencialmente ao titular da conta; "
                       "ele usa “Esqueci minha senha” na tela de login. Este código não será exibido novamente e não é registrado no histórico.")
        else:
            message = ("Entregue presencialmente ao titular. No próximo login ele será obrigado a criar uma senha própria antes de usar o catálogo. "
                       "Esta senha não será exibida novamente e não é registrada no histórico.")
        text = plain_label(message)
        text.setWordWrap(True)
        text.setObjectName("noticeBox")
        layout.addWidget(text)
        copy = QPushButton("Copiar código")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(code))
        close = QPushButton("Fechar")
        close.setProperty("variant", "primary")
        close.clicked.connect(self.accept)
        layout.addWidget(copy)
        layout.addStretch(1)
        layout.addWidget(close)
        outer.addWidget(body, 1)
        fit_initial_size(self)


class UsersTab(QWidget):
    """Aba Usuários."""
    def __init__(self, console):
        super().__init__()
        self.console = console
        self.recovery = PasswordRecovery(console.users, console.logger)
        self.pending, self.last_access = {}, {}
        layout = QVBoxLayout(self)
        hint = QLabel("Alunos criam o próprio acesso pelo Primeiro acesso, sem aprovação. Aqui a biblioteca consulta, corrige e recupera contas. "
                      "Senhas e hashes nunca são exibidos.")
        hint.setWordWrap(True); hint.setObjectName("sectionHint"); layout.addWidget(hint)
        self.table = AdminTable([
            Column("Nome", lambda user: user.nome or ("Administrador" if user.role == "ADMIN" else "—"), width=-1),
            Column("RA", lambda user: user.ra or "—", width=110),
            Column("E-mail (não verificado)", lambda user: user.email_institucional, width=210),
            Column("Perfil", lambda user: ROLE_LABELS.get(user.role, user.role), width=100),
            Column("Situação", lambda user: "Ativo" if user.active else "Inativo", width=70),
            Column("Criado em", lambda user: format_day(user.created_at), sort_key=lambda user: user.created_at or "", width=90),
            Column("Último acesso", lambda user: format_moment(self.last_access.get(user.id), "Não disponível"),
                   sort_key=lambda user: self.last_access.get(user.id, ""), width=130),
            Column("Recuperação", self._recovery_label, sort_key=lambda user: self.pending.get(user.id, ""), width=150),
        ], text=lambda user: " ".join((user.nome, user.ra, user.email_institucional)), filters=[
            ChoiceFilter("perfil", "Perfil", lambda user: ROLE_LABELS.get(user.role, user.role)),
            ChoiceFilter("situacao", "Situação", lambda user: "Ativo" if user.active else "Inativo"),
            DateFilter("criacao", "Criado em", lambda user: iso_day(user.created_at)),
            FlagFilter("recuperacao", "Somente com recuperação pendente", lambda user: user.id in self.pending),
            FlagFilter("troca", "Somente com troca de senha exigida", lambda user: user.must_change_password),
        ], empty_text="Nenhum usuário cadastrado.", search_placeholder="Pesquisar nome, RA ou e-mail")
        self.table.activated.connect(lambda _user: self.edit())
        layout.addWidget(self.table, 1)
        actions = QGridLayout()
        buttons = (("Novo usuário", self.create, "primary", "Cadastrar uma conta"), ("Editar", self.edit, "", "Editar dados e perfil"),
                   ("Ativar / Desativar", self.toggle, "", "Desativar preserva o histórico"),
                   ("Gerar código", self.issue_code, "", "Recuperar acesso: gera um código de uso único para entregar pessoalmente"),
                   ("Cancelar código", self.cancel_code, "", "Cancela o código de recuperação pendente"),
                   ("Senha temporária", self.reset_password, "", "Define senha temporária com troca obrigatória no próximo login"),
                   ("Histórico", self.history, "", "Eventos deste usuário no Histórico"), ("Atualizar", self.reload, "", "Recarregar a lista"))
        for index, (label, callback, variant, tip) in enumerate(buttons):
            button = QPushButton(label); button.clicked.connect(callback); button.setToolTip(tip); button.setAccessibleDescription(tip)
            if variant: button.setProperty("variant", variant)
            actions.addWidget(button, index // 4, index % 4)
        layout.addLayout(actions)
        self.reload()

    def _recovery_label(self, user):
        if user.id in self.pending:
            return "Pendente até " + format_moment(self.pending[user.id])
        return "Troca exigida" if user.must_change_password else "—"

    # ----------------------------------------------------------------- data
    def _load(self):
        users = self.console.users.list()
        pending = self.recovery.pending(users)
        last = {}
        try:
            for row in self.console.logger.read(limit=5000):
                if row.get("eventType") == "LOGIN_SUCCESS" and row.get("userId"):
                    stamp = row.get("timestampUtc", "")
                    if stamp > last.get(row["userId"], ""):
                        last[row["userId"]] = stamp
        except Exception:
            last = {}
        return users, pending, last

    def reload(self, *_args):
        def loaded(result):
            users, self.pending, self.last_access = result
            self.table.set_records(users, keep_page=True)
        self.console.task(self._load, loaded)

    def _selected(self):
        user = self.table.selected()
        if user is None:
            QMessageBox.information(self, "Usuários", "Selecione um usuário na lista.")
        return user

    def _done(self, message):
        return lambda _value: (self.reload(), self.console.notify(message))

    # -------------------------------------------------------------- actions
    def create(self):
        dialog = UserDialog(self)
        if not dialog.exec():
            return
        role = dialog.role.currentData()
        values = ("" if role == "ADMIN" else dialog.ra.text(), dialog.name.text(), dialog.password.text(), dialog.email.text(), role)
        temporary = dialog.temporary.isChecked()
        def create():
            user = self.console.users.create(*values)
            if temporary:
                self.console.users.reset_password(user, values[2], temporary=True)
            self.console.logger.event("USER_CREATED", targetUserId=user.id)
            return user
        self.console.task(create, self._done("Usuário criado." + (" A troca de senha será exigida no primeiro acesso." if temporary else "")))

    def edit(self):
        user = self._selected()
        if not user:
            return
        dialog = UserDialog(self, user)
        if not dialog.exec():
            return
        updated = replace(user, ra=(dialog.ra.text().strip() if (dialog.role.currentData() != "ADMIN" or user.ra) else ""),
                          nome=dialog.name.text().strip(), email_institucional=dialog.email.text().strip(),
                          role=dialog.role.currentData(), active=dialog.active.isChecked())
        reduces = (user.active and not updated.active) or (user.role == "ADMIN" and updated.role != "ADMIN")
        if reduces and plain_question(self, "Confirmar alteração", "Esta alteração reduz o acesso do usuário. Deseja continuar?") != QMessageBox.Yes:
            return
        def save():
            self.console.users.update(updated, expected_updated_at=user.updated_at)
            event = "USER_ENABLED" if not user.active and updated.active else "USER_DISABLED" if user.active and not updated.active else "USER_UPDATED"
            self.console.logger.event(event, targetUserId=updated.id)
        self.console.task(save, self._done("Usuário atualizado."))

    def toggle(self):
        user = self._selected()
        if not user:
            return
        active = not user.active
        if not active and plain_question(self, "Desativar conta", f"Desativar a conta de {user.nome}?\nO histórico é preservado e a conta pode ser reativada.") != QMessageBox.Yes:
            return
        def save():
            self.console.users.update(replace(user, active=active), expected_updated_at=user.updated_at)
            self.console.logger.event("USER_ENABLED" if active else "USER_DISABLED", targetUserId=user.id)
        self.console.task(save, self._done("Conta ativada." if active else "Conta desativada. O histórico foi preservado."))

    def issue_code(self):
        user = self._selected()
        if not user:
            return
        if plain_question(self, "Recuperar acesso", f"Gerar um código de recuperação para {user.nome} ({user.ra})?\n"
                          "Confirme a identidade do titular presencialmente. Um código anterior deixa de valer.") != QMessageBox.Yes:
            return
        session = self.console.logger.session
        def shown(result):
            code, expires = result
            self.reload()
            CodeDialog(self, user, code, expires).exec()
        self.console.task(lambda: self.recovery.issue(user.id, session), shown)

    def cancel_code(self):
        user = self._selected()
        if not user:
            return
        session = self.console.logger.session
        self.console.task(lambda: self.recovery.cancel(user.id, session),
                          lambda removed: (self.reload(), self.console.notify("Recuperação cancelada." if removed else "Não havia recuperação pendente.")))

    def reset_password(self):
        user = self._selected()
        if not user:
            return
        from src.services.password_recovery import generate_code
        temporary = "Bib-" + generate_code().replace("-", "")[:8] + "1"
        if plain_question(self, "Senha temporária", f"Definir uma senha temporária para {user.nome}?\n"
                          "A senha atual deixa de funcionar e a troca será exigida no próximo login.") != QMessageBox.Yes:
            return
        def save():
            self.console.users.reset_password(user, temporary, temporary=True)
            self.console.logger.event("PASSWORD_RESET", targetUserId=user.id, details="senha temporária; troca obrigatória")
        def shown(_value):
            self.reload()
            CodeDialog(self, user, temporary, "", title="Senha temporária definida").exec()
        self.console.task(save, shown)

    def history(self):
        user = self._selected()
        if user:
            self.console.show_user_history(user)
