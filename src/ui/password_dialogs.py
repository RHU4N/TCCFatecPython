"""Senhas: alteração, troca obrigatória, recuperação de aluno e chave administrativa."""
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import (QMessageBox, 
    QApplication, QDialog, QDialogButtonBox, QFormLayout, QFrame, QLabel, QLineEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from src.services.identity import PASSWORD_HINT
from src.ui.layout_utils import build_dialog_header, fit_initial_size
from src.ui.styles import apply_theme
from src.ui.text_safety import plain_label
from src.ui.workers import OperationWorker, connect_worker


class _BusyDialog(QDialog):
    """Executa PBKDF2 e acesso a disco fora da GUI, impedindo fechar no meio."""

    def _run(self, operation, completed):
        self._busy = True
        self.buttons.setEnabled(False)
        self.error.hide()
        worker = OperationWorker(operation)
        connect_worker(worker.signals.completed, self, lambda value: self._finish(completed, value))
        connect_worker(worker.signals.failed, self, lambda detail: self._finish(self._show_error, detail))
        self._worker = worker
        QThreadPool.globalInstance().start(worker)

    def _finish(self, callback, value):
        self._busy = False
        try:
            self.buttons.setEnabled(True)
        except RuntimeError:
            return
        callback(value)

    def _show_error(self, detail):
        self.error.setText(detail)
        self.error.show()

    def reject(self):
        if not getattr(self, "_busy", False):
            super().reject()

    def closeEvent(self, event):
        if getattr(self, "_busy", False):
            event.ignore()
        else:
            super().closeEvent(event)

    def _password(self, placeholder):
        field = QLineEdit()
        field.setEchoMode(QLineEdit.Password)
        field.setPlaceholderText(placeholder)
        field.setToolTip(PASSWORD_HINT)
        return field

    def _base(self, title, text, brand="FATEC  •  ACESSO LOCAL"):
        apply_theme(QApplication.instance())
        self.setWindowTitle(title)
        self.resize(500, 480)
        self.setMinimumSize(380, 340)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(build_dialog_header(brand, title))

        body = QWidget()
        self.layout_ = QVBoxLayout(body)
        self.layout_.setContentsMargins(20, 14, 20, 16)
        self.layout_.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(10)

        self.info = plain_label(text)
        self.info.setWordWrap(True)
        self.info.setObjectName("noticeBox")
        content_layout.addWidget(self.info)

        self.card = QFrame()
        self.card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self.form.setVerticalSpacing(8)
        card_layout.addLayout(self.form)
        content_layout.addWidget(self.card)

        self.error = plain_label()
        self.error.setObjectName("errorMessage")
        self.error.setWordWrap(True)
        self.error.hide()
        content_layout.addWidget(self.error)
        content_layout.addStretch(1)

        scroll.setWidget(content)
        self.layout_.addWidget(scroll, 1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setProperty("variant", "primary")
        self.buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        self.buttons.accepted.connect(self.submit)
        self.buttons.rejected.connect(self.reject)
        self.layout_.addWidget(self.buttons)
        outer.addWidget(body, 1)


class ChangePasswordDialog(_BusyDialog):
    """Alteração autenticada. ``forced=True``: a senha temporária precisa ser trocada
    antes de o catálogo abrir (a senha atual acabou de ser digitada no login).
    """

    def __init__(self, users, session, logger=None, parent=None, forced=False, current_password=None):
        super().__init__(parent)
        self.users, self.session, self.logger, self.forced = users, session, logger, forced
        self._current = current_password
        self._base(
            "Criar nova senha" if forced else "Alterar minha senha",
            ("Sua senha é temporária. Crie uma senha própria para a biblioteca antes de continuar. " if forced else "")
            + "A nova senha precisa ter ao menos 8 caracteres, com letras e números. Não use sua senha institucional.",
        )
        self.current = self._password("Senha atual")
        self.new, self.confirm = self._password("Nova senha"), self._password("Confirmar nova senha")
        for label, field in (("Senha atual", self.current), ("Nova senha", self.new), ("Confirmar", self.confirm)):
            field.setAccessibleName(label)
        if not forced:
            self.form.addRow("Senha atual:", self.current)
        self.form.addRow("Nova senha:", self.new)
        self.form.addRow("Confirmar:", self.confirm)
        self.buttons.button(QDialogButtonBox.Ok).setText("Salvar nova senha")
        fit_initial_size(self)

    def submit(self):
        current = self._current if self.forced else self.current.text()
        new, confirm = self.new.text(), self.confirm.text()

        def change():
            self.users.change_password(self.session.user_id, current, new, confirm)
            if self.logger:
                self.logger.event("PASSWORD_CHANGED", details="troca obrigatória" if self.forced else None)

        self._run(change, lambda _value: self._done())

    def _done(self):
        self.session.must_change_password = False
        self._current = None
        self.accept()


class RecoveryDialog(_BusyDialog):
    """Esqueci minha senha (aluno): RA/e-mail e código entregue pela biblioteca."""

    def __init__(self, recovery, parent=None):
        super().__init__(parent)
        self.recovery = recovery
        self._base(
            "Recuperar acesso",
            "Solicite à administração da biblioteca um código de recuperação de acesso. O código é entregue pessoalmente, "
            "vale por tempo limitado e só pode ser usado uma vez. Depois, crie uma nova senha própria para a biblioteca.",
        )
        self.identifier = QLineEdit()
        self.identifier.setPlaceholderText("RA ou e-mail institucional")
        self.code = QLineEdit()
        self.code.setPlaceholderText("XXXX-XXXX-XXXX")
        self.new, self.confirm = self._password("Nova senha"), self._password("Confirmar nova senha")
        for label, field in (("RA ou e-mail", self.identifier), ("Código", self.code), ("Nova senha", self.new), ("Confirmar", self.confirm)):
            field.setAccessibleName(label)
            self.form.addRow(label + ":", field)
        self.buttons.button(QDialogButtonBox.Ok).setText("Recuperar acesso")
        self.completed = False
        fit_initial_size(self)

    def submit(self):
        values = (self.identifier.text(), self.code.text(), self.new.text(), self.confirm.text())
        self._run(lambda: self.recovery.redeem(*values), lambda _user: self._done())

    def _done(self):
        self.completed = True
        self.code.clear()
        self.new.clear()
        self.confirm.clear()
        self.accept()


class AdminRecoveryKeyDialog(QDialog):
    """Mostra a chave administrativa UMA vez, para ser guardada fora do aplicativo."""

    def __init__(self, recovery_key, title="Chave de recuperação administrativa",
                 message="Guarde esta chave em local seguro e separado da aplicação. "
                         "Ela será exibida uma única vez e é necessária para recuperar a senha administrativa offline.",
                 parent=None):
        super().__init__(parent)
        apply_theme(QApplication.instance())
        self.setWindowTitle(title)
        self.resize(520, 370)
        self.setMinimumSize(400, 300)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(build_dialog_header("FATEC  •  ADMINISTRAÇÃO", title))

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(20, 14, 20, 16)
        layout.setSpacing(12)
        notice = plain_label(message)
        notice.setWordWrap(True)
        notice.setObjectName("noticeBox")
        layout.addWidget(notice)

        self.key_label = plain_label(recovery_key)
        self.key_label.setObjectName("recoveryKeyBox")
        self.key_label.setAlignment(Qt.AlignCenter)
        self.key_label.setWordWrap(True)
        self.key_label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(self.key_label)

        self.copy_button = QPushButton("Copiar chave")
        self.copy_button.clicked.connect(lambda: QApplication.clipboard().setText(recovery_key))
        self.close_button = QPushButton("Fechar")
        self.close_button.setProperty("variant", "primary")
        self.close_button.clicked.connect(self.accept)
        layout.addWidget(self.copy_button)
        layout.addStretch(1)
        layout.addWidget(self.close_button)
        outer.addWidget(body, 1)
        fit_initial_size(self)


class AdminRecoveryDialog(_BusyDialog):
    """Recuperação offline do ADMIN: exige e-mail administrativo e chave."""

    def __init__(self, admin_recovery, parent=None):
        super().__init__(parent)
        self.admin_recovery = admin_recovery
        self.completed = False
        self.new_recovery_key = ""
        self._base(
            "Recuperar acesso administrativo",
            "Informe o e-mail administrativo e a chave de recuperação guardada pela equipe. "
            "Se a chave foi perdida, acione o procedimento local autorizado pela TI no servidor. "
            "Após o uso, a chave atual é invalidada e uma nova chave será exibida uma única vez.",
            brand="FATEC  •  ADMINISTRAÇÃO",
        )
        self.email = QLineEdit()
        self.email.setPlaceholderText("admin@exemplo.com")
        self.recovery_key = QLineEdit()
        self.recovery_key.setPlaceholderText("XXXX-XXXX-XXXX-XXXX-XXXX-XXXX")
        self.new, self.confirm = self._password("Nova senha"), self._password("Confirmar nova senha")
        for label, field in (
            ("E-mail administrativo", self.email),
            ("Chave de recuperação", self.recovery_key),
            ("Nova senha", self.new),
            ("Confirmar", self.confirm),
        ):
            field.setAccessibleName(label)
            self.form.addRow(label + ":", field)
        self.buttons.button(QDialogButtonBox.Ok).setText("Redefinir senha")
        self.resize(520, 520)
        fit_initial_size(self)

    def submit(self):
        values = (self.email.text(), self.recovery_key.text(), self.new.text(), self.confirm.text())
        self._run(lambda: self.admin_recovery.redeem(*values), self._done)

    def _done(self, result):
        _user, new_key = result
        self.completed = True
        self.new_recovery_key = new_key
        self.recovery_key.clear()
        self.new.clear()
        self.confirm.clear()
        if not new_key:
            QMessageBox.warning(self, "Chave de recuperação", "A senha administrativa foi redefinida e a chave anterior foi invalidada, "
                                "mas a nova chave não pôde ser gravada. Entre com a nova senha e gere uma chave em Administração > Configurações.")
            self.accept()
            return
        AdminRecoveryKeyDialog(
            new_key,
            title="Nova chave de recuperação gerada",
            message="A senha administrativa foi redefinida e a chave anterior foi invalidada. "
                    "Guarde esta nova chave em local seguro e separado da aplicação (exibida uma única vez).",
            parent=self,
        ).exec()
        self.accept()
