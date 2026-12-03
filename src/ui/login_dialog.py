"""Entrada do sistema: aluno, administração, primeiro acesso e configuração inicial."""

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import (
    QApplication, QDialog, QFormLayout, QFrame, QLabel, QLineEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)
from src.services.authentication import SessionContext
from src.services.identity import PASSWORD_HINT, mask_identifier, require_valid_email, validate_new_password
from src.services.login_throttle import LoginThrottled
from src.ui.styles import apply_theme
from src.ui.workers import OperationWorker, connect_worker
from src.ui.text_safety import plain_label, plain_tooltip
from src.ui.layout_utils import fit_initial_size
from src.version import APP_VERSION


class LoginDialog(QDialog):
    """Um único diálogo com modos (student, admin, register, bootstrap, bootstrap_key).

    O modo bootstrap só aparece depois de comprovada uma instalação nova. Toda
    conferência de senha ocorre fora da GUI: PBKDF2 leva centenas de milissegundos.
    """
    def __init__(self, auth, users, logger_factory, parent=None):
        super().__init__(parent)
        apply_theme(QApplication.instance())
        self.auth, self.users, self.logger_factory, self.session = auth, users, logger_factory, None
        self.first = False
        self._busy = False
        self._pending_session = None
        self.recovery_key_value = ""
        self.setWindowTitle("Biblioteca Fatec • acesso local")
        self.resize(520, 620)
        self.setMinimumSize(380, 360)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QFrame()
        header.setObjectName("loginHeader")
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(24, 16, 24, 14)
        header_layout.setSpacing(2)
        brand = QLabel("FATEC  •  BIBLIOTECA")
        brand.setObjectName("loginBrand")
        header_layout.addWidget(brand)
        title = QLabel("Biblioteca de Trabalhos Acadêmicos")
        title.setWordWrap(True)
        title.setObjectName("loginTitle")
        header_layout.addWidget(title)
        outer.addWidget(header)

        root = QVBoxLayout()
        root.setContentsMargins(20, 14, 20, 16)
        root.setSpacing(8)
        outer.addLayout(root, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.instructions = QLabel()
        self.instructions.setWordWrap(True)
        self.instructions.setObjectName("sectionTitle")
        layout.addWidget(self.instructions)

        self.local_notice = QLabel()
        self.local_notice.setWordWrap(True)
        self.local_notice.setObjectName("noticeBox")
        layout.addWidget(self.local_notice)

        self.recovery_key_box = plain_label("")
        self.recovery_key_box.setObjectName("recoveryKeyBox")
        self.recovery_key_box.setAlignment(Qt.AlignCenter)
        self.recovery_key_box.setWordWrap(True)
        self.recovery_key_box.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.recovery_key_box.hide()
        layout.addWidget(self.recovery_key_box)

        self.copy_key_button = QPushButton("Copiar chave de recuperação")
        self.copy_key_button.clicked.connect(lambda: QApplication.clipboard().setText(self.recovery_key_value))
        self.copy_key_button.hide()
        layout.addWidget(self.copy_key_button)

        self.form_card = QFrame()
        self.form_card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(self.form_card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        self.form = QFormLayout()
        self.form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        self.form.setVerticalSpacing(8)
        self.name, self.ra, self.email, self.password, self.confirm = (QLineEdit() for _ in range(5))
        for field in (self.password, self.confirm):
            field.setEchoMode(QLineEdit.Password)
            field.setPlaceholderText("Ao menos 8 caracteres, com letras e números")
            field.setToolTip(PASSWORD_HINT)
        for label, field in (
            ("RA ou e-mail institucional", self.ra),
            ("Nome completo", self.name),
            ("E-mail institucional", self.email),
            ("Senha", self.password),
            ("Confirmar senha", self.confirm),
        ):
            field.setAccessibleName(label)
            self.form.addRow(label, field)
        card_layout.addLayout(self.form)
        layout.addWidget(self.form_card)

        self.error = plain_label()
        self.error.setObjectName("errorMessage")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)

        self.submit_button = QPushButton()
        self.submit_button.setProperty("variant", "primary")
        self.submit_button.setDefault(True)
        self.submit_button.clicked.connect(self.submit)
        layout.addWidget(self.submit_button)

        self.register_button = QPushButton("Primeiro acesso?")
        self.register_button.clicked.connect(lambda: self.set_mode("register"))
        self.forgot_button = QPushButton("Esqueci minha senha")
        self.forgot_button.clicked.connect(self.forgot_password)
        self.admin_button = QPushButton("Área administrativa")
        self.admin_button.clicked.connect(lambda: self.set_mode("admin"))
        self.back_button = QPushButton("Voltar ao login do aluno")
        self.back_button.clicked.connect(lambda: self.set_mode("student"))
        for button in (self.register_button, self.forgot_button, self.admin_button, self.back_button):
            button.setProperty("variant", "quiet")
            layout.addWidget(button)
        layout.addStretch()

        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        version = QLabel(APP_VERSION + " • Acesso local, sem integração SIGA/CPS")
        version.setWordWrap(True)
        version.setObjectName("sectionHint")
        root.addWidget(version)

        self.set_mode("student")
        fit_initial_size(self)
        self._run(users.needs_bootstrap, self._bootstrap_checked)

    def _bootstrap_checked(self, first):
        self.first = first
        self.set_mode("bootstrap" if first else "student")

    def set_mode(self, mode):
        if self._busy:
            return
        self.mode = mode
        is_bootstrap = mode == "bootstrap"
        is_bootstrap_key = mode == "bootstrap_key"
        is_admin = mode == "admin"
        is_student = mode == "student"
        is_register = mode == "register"
        creating = is_bootstrap or is_register

        titles = {
            "bootstrap": "CONFIGURAÇÃO INICIAL • Criar primeiro administrador",
            "bootstrap_key": "CHAVE DE RECUPERAÇÃO • Guarde em local seguro",
            "register": "Primeiro acesso",
            "admin": "Área administrativa",
            "student": "Login do aluno • Consulte o acervo da Fatec",
        }
        self.instructions.setText(titles[mode])

        self.form_card.setVisible(not is_bootstrap_key)
        self.recovery_key_box.setVisible(is_bootstrap_key)
        self.copy_key_button.setVisible(is_bootstrap_key)

        self.form.setRowVisible(self.ra, is_student or is_register)
        self.form.setRowVisible(self.name, is_register)
        self.form.setRowVisible(self.email, is_bootstrap or is_admin or is_register)
        self.form.setRowVisible(self.password, not is_bootstrap_key)
        self.form.setRowVisible(self.confirm, is_register)

        if is_bootstrap:
            self.local_notice.setText(
                "Conta administrativa local para controle da biblioteca (offline, sem aprovação externa).\n"
                "Aceita qualquer e-mail válido. Após a criação, uma chave de recuperação será exibida uma única vez."
            )
            self.local_notice.setVisible(True)
            self.form.labelForField(self.email).setText("E-mail")
            self.email.setPlaceholderText("biblioteca@exemplo.com")
            self.email.setToolTip("Informe um endereço de e-mail válido (qualquer domínio).")
            self.email.setAccessibleName("E-mail")
        elif is_bootstrap_key:
            self.local_notice.setText(
                "Administrador criado com sucesso. Anote ou copie esta chave de recuperação e guarde-a em local "
                "seguro e separado da aplicação.\n"
                "Ela é exibida uma única vez e é necessária para redefinir a senha administrativa sem internet."
            )
            self.local_notice.setVisible(True)
            self.recovery_key_box.setText(self.recovery_key_value)
        elif is_admin:
            self.local_notice.setVisible(False)
            self.form.labelForField(self.email).setText("E-mail")
            self.email.setPlaceholderText("E-mail administrativo")
            self.email.setToolTip("Informe o e-mail da conta administrativa da biblioteca.")
            self.email.setAccessibleName("E-mail")
        elif is_register:
            self.local_notice.setText(
                "Este cadastro cria um acesso local à Biblioteca de TCCs, sem aprovação prévia.\n"
                "Crie uma senha própria para a biblioteca. Não informe sua senha institucional.\n"
                "O e-mail é conferido apenas pelo domínio autorizado; o cadastro não comprova que ele existe."
            )
            self.local_notice.setVisible(True)
            self.form.labelForField(self.ra).setText("RA")
            self.ra.setToolTip("RA: dígitos, pontos, hífens ou espaços. Validar o formato não comprova matrícula na Fatec.")
            self.form.labelForField(self.email).setText("E-mail institucional")
            self.email.setPlaceholderText("nome@aluno.cps.sp.gov.br")
            self.email.setAccessibleName("E-mail institucional")
        else:  # student
            self.local_notice.setVisible(False)
            self.form.labelForField(self.ra).setText("RA ou e-mail institucional")
            self.ra.setToolTip("RA: dígitos, pontos, hífens ou espaços. Validar o formato não comprova matrícula na Fatec.")

        self.submit_button.setText({
            "bootstrap": "Criar administrador",
            "bootstrap_key": "Guardei a chave • Continuar",
            "register": "Criar acesso",
            "admin": "Entrar",
            "student": "Entrar",
        }[mode])
        self.register_button.setVisible(is_student)
        self.admin_button.setVisible(is_student)
        self.forgot_button.setVisible(is_student or is_admin)
        self.back_button.setVisible(is_admin or is_register)

        self.password.setPlaceholderText("Ao menos 8 caracteres, com letras e números" if creating else "Senha da biblioteca")
        self.password.clear()
        self.confirm.clear()
        self.error.hide()
        if is_bootstrap or is_admin:
            self.email.setFocus()
        elif is_bootstrap_key:
            self.copy_key_button.setFocus()
        else:
            self.ra.setFocus()
        if is_register:
            self._run(self._registration_options, self._options_loaded)

    def _registration_options(self):
        try:
            domains = self.users.registration_domains()
        except ValueError as error:
            domains, problem = [], str(error)
        else:
            problem = "" if domains else "Nenhum domínio de e-mail está autorizado. Procure a biblioteca."
        return domains, problem

    def _options_loaded(self, options):
        domains, problem = options
        if domains and self.mode == "register":
            self.email.setPlaceholderText("nome@" + domains[0])
            self.email.setToolTip(plain_tooltip("Domínios aceitos: " + ", ".join("@" + value for value in domains)))
        if problem:
            self._show_error(problem)

    def forgot_password(self):
        from src.services.login_throttle import PROCESS_LOGIN_THROTTLE
        if self.mode == "admin":
            from src.services.admin_recovery import AdminRecoveryService
            from src.ui.password_dialogs import AdminRecoveryDialog
            recovery = AdminRecoveryService(
                self.users,
                self.logger_factory(None),
                throttle=getattr(self.auth, "throttle", None) or PROCESS_LOGIN_THROTTLE,
            )
            dialog = AdminRecoveryDialog(recovery, self)
            if dialog.exec() and dialog.completed:
                self.set_mode("admin")
                self.show_notice("Senha administrativa redefinida. Entre com o e-mail e a nova senha.")
            return

        from src.services.password_recovery import PasswordRecovery
        from src.ui.password_dialogs import RecoveryDialog
        recovery = PasswordRecovery(
            self.users,
            self.logger_factory(None),
            throttle=getattr(self.auth, "throttle", None) or PROCESS_LOGIN_THROTTLE,
        )
        dialog = RecoveryDialog(recovery, self)
        if dialog.exec() and dialog.completed:
            self.set_mode("student")
            self.show_notice("Acesso recuperado. Entre com o RA/e-mail e a nova senha.")

    def show_notice(self, text):
        """Mensagem neutra na tela de login (sessão expirada, recuperação)."""
        self.error.setText(text)
        self.error.show()

    def submit(self):
        """Executa a ação do modo atual. Mensagens não revelam se a conta existe."""
        if self._busy:
            return
        if self.mode == "bootstrap_key":
            self.session = self._pending_session
            self._pending_session = None
            self.accept()
            return

        mode = self.mode
        ra, nome, email = self.ra.text(), self.name.text(), self.email.text()
        password, confirm = self.password.text(), self.confirm.text()
        self._typed_password = password if mode in {"student", "admin"} else None

        def authenticate():
            if mode == "bootstrap":
                clean_email = require_valid_email(email)
                validate_new_password(password)
                user = self.users.bootstrap_admin(email=clean_email, password=password)
                session = SessionContext.for_user(user)
                from src.services.admin_recovery import AdminRecoveryService
                self.logger_factory(session).event("LOGIN_SUCCESS")
                try:
                    recovery_key = AdminRecoveryService(self.users, self.logger_factory(session)).initialize_on_bootstrap(user)
                except (OSError, ValueError):
                    # O administrador já existe (o bootstrap não reabre); sem a chave,
                    # ele entra e a gera em Configurações.
                    self.logger_factory(session).event("ADMIN_RECOVERY_KEY_FAILED", details="motivo=bootstrap")
                    return ("bootstrap_no_key", session, None)
                return ("bootstrap_key", session, recovery_key)
            if mode == "register":
                validate_new_password(password, confirm)
                user = self.users.register_student(ra, nome, email, "", password, confirm)
                session = SessionContext.for_user(user)
                self.logger_factory(session).event("USER_SELF_REGISTERED")
                self.logger_factory(session).event("LOGIN_SUCCESS")
                return session

            scope = "ADMIN" if mode == "admin" else "STUDENT"
            identifier = email if mode == "admin" else ra
            try:
                session = (self.auth.authenticate_admin(identifier, password) if mode == "admin"
                           else self.auth.authenticate_student(identifier, password))
            except LoginThrottled as error:
                self.logger_factory(None).event("LOGIN_THROTTLED", details=f"scope={scope}; id={mask_identifier(identifier)}; wait={error.seconds}s")
                raise
            if not session:
                delay = getattr(self.auth, "last_failure_delay", 0)
                self.logger_factory(None).event("LOGIN_FAILED", details=f"scope={scope}; id={mask_identifier(identifier)}")
                message = "Acesso administrativo não autorizado. Verifique o e-mail e a senha de administrador." if mode == "admin" else "RA/e-mail ou senha inválidos."
                if delay:
                    self.logger_factory(None).event("LOGIN_THROTTLED", details=f"scope={scope}; id={mask_identifier(identifier)}; wait={delay}s")
                    message += f" Muitas tentativas sem sucesso: aguarde {delay} segundos."
                raise ValueError(message)
            self.logger_factory(session).event("LOGIN_SUCCESS")
            return session

        self._run(authenticate, self._authenticated)

    def _authenticated(self, result):
        """Conclui o login; senha temporária obriga a troca antes do catálogo."""
        if isinstance(result, tuple) and result[0] == "bootstrap_no_key":
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Chave de recuperação", "O administrador foi criado, mas a chave de recuperação não pôde ser gravada em Contas/. "
                                "Gere a chave em Administração > Configurações assim que possível.")
            self.session = result[1]
            self.accept()
            return
        if isinstance(result, tuple) and result[0] == "bootstrap_key":
            _, session, recovery_key = result
            self._pending_session = session
            self.recovery_key_value = recovery_key
            self.set_mode("bootstrap_key")
            return

        session = result
        typed, self._typed_password = getattr(self, "_typed_password", None), None
        if getattr(session, "must_change_password", False):
            # Senha temporária: o catálogo só abre depois de uma senha nova.
            from src.ui.password_dialogs import ChangePasswordDialog
            dialog = ChangePasswordDialog(self.users, session, self.logger_factory(session), self, forced=True, current_password=typed)
            if not dialog.exec():
                self.logger_factory(session).event("LOGOUT", details="troca obrigatória de senha não concluída")
                self.password.clear()
                self.show_notice("A troca da senha temporária é obrigatória antes de usar o catálogo.")
                return
        self.session = session
        self.accept()

    def _run(self, operation, completed):
        self._busy = True
        self.submit_button.setEnabled(False)
        self.error.hide()
        worker = OperationWorker(operation)
        connect_worker(worker.signals.completed, self, lambda value: self._finish(completed, value))
        connect_worker(worker.signals.failed, self, lambda detail: self._finish(self._show_error, detail))
        self._worker = worker
        QThreadPool.globalInstance().start(worker)

    def _finish(self, callback, value):
        self._busy = False
        self.submit_button.setEnabled(True)
        callback(value)

    def _show_error(self, detail):
        self.error.setText(detail)
        self.error.show()
        if self.mode == "bootstrap" and "configuração inicial já foi concluída" in detail:
            self.first = False
            self.set_mode("student")
            self.error.setText(detail)
            self.error.show()

    def reject(self):
        if not self._busy:
            super().reject()

    def closeEvent(self, event):
        if self._busy:
            event.ignore()
        else:
            super().closeEvent(event)
