"""Configuração inicial: escolha da pasta da biblioteca na primeira execução.

Aparece só quando a instalação não tem endereço configurado e a conta Windows
pode gravar na pasta do aplicativo. Nada é criado antes de Confirmar.
"""
import os

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from src.services.library_setup import (EXISTING, SetupAlreadyCompleted, SetupError, check_access, complete_setup,
                                        location_advice, normalize_root, structure_preview)
from src.ui.layout_utils import build_dialog_header, fit_initial_size
from src.ui.styles import apply_theme
from src.ui.text_safety import plain_label, plain_notice, plain_question
from src.ui.workers import OperationWorker, connect_worker


class LibrarySetupDialog(QDialog):
    """Escolhe, testa e confirma a pasta. ``require_existing`` só aceita a biblioteca da instalação."""

    def __init__(self, settings_service, suggested_root="", notice="", require_existing=False, parent=None):
        super().__init__(parent)
        apply_theme(QApplication.instance())
        self.service, self.require_existing = settings_service, require_existing
        self._busy = False
        self._checked = None  # (texto digitado, situação) da última conferência
        self.setWindowTitle("Biblioteca Fatec • configuração inicial")
        self.resize(640, 600)
        self.setMinimumSize(380, 360)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(build_dialog_header("FATEC  •  BIBLIOTECA", "Configuração inicial da biblioteca"))
        root = QVBoxLayout()
        root.setContentsMargins(20, 14, 20, 16)
        root.setSpacing(8)
        outer.addLayout(root, 1)

        self.scroll = scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        explanation = plain_label(notice or (
            "Escolha onde ficarão os trabalhos, as contas e os registros da biblioteca. "
            "O endereço vale para todas as estações que abrem este programa e é definido uma única vez."))
        explanation.setObjectName("noticeBox")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        label = QLabel("&Pasta raiz da biblioteca")
        label.setObjectName("sectionTitle")
        layout.addWidget(label)
        self.root_input = QLineEdit(os.path.normpath(suggested_root) if suggested_root else "")
        self.root_input.setAccessibleName("Pasta raiz da biblioteca")
        self.root_input.setPlaceholderText("\\\\SERVIDOR\\BibliotecaTCC\\Library")
        label.setBuddy(self.root_input)
        self.pick_button = QPushButton("&Selecionar pasta")
        self.pick_button.clicked.connect(self.select_folder)
        row = QHBoxLayout()
        row.addWidget(self.root_input, 1)
        row.addWidget(self.pick_button)
        layout.addLayout(row)
        hint = plain_label("Em instalações compartilhadas, prefira o caminho de rede completo. Exemplo:\n\\\\SERVIDOR\\BibliotecaTCC\\Library")
        hint.setObjectName("sectionHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        preview_title = QLabel("Estrutura que será gerenciada")
        preview_title.setObjectName("sectionTitle")
        layout.addWidget(preview_title)
        self.preview = plain_label()
        self.preview.setWordWrap(True)
        self.preview.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(self.preview)
        self.result = plain_label()
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        layout.addStretch()
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        self.test_button = QPushButton("&Testar acesso")
        self.test_button.clicked.connect(self.test_access)
        self.confirm_button = QPushButton("&Confirmar e continuar")
        self.confirm_button.setProperty("variant", "primary")
        self.confirm_button.setDefault(True)
        self.confirm_button.clicked.connect(self.confirm)
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addWidget(self.test_button)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.confirm_button)
        root.addLayout(buttons)
        self.root_input.textChanged.connect(self.refresh_preview)
        self.refresh_preview()
        fit_initial_size(self)
        self.root_input.setFocus()

    # ---------------------------------------------------------------- tela
    def refresh_preview(self):
        self._checked = None
        self._show_result("")
        try:
            self.preview.setText(structure_preview(normalize_root(self.root_input.text(), self.service.app_root)))
        except ValueError as error:
            self.preview.setText(str(error))

    def select_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Selecionar pasta", self.root_input.text())
        if path:
            self.root_input.setText(os.path.normpath(path))

    def _show_result(self, text, problem=False):
        self.result.setObjectName("errorMessage" if problem else "sectionHint")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.result.setText(text)
        if text:
            QTimer.singleShot(0, self._reveal_result)  # depois do novo leiaute, em telas baixas

    def _reveal_result(self):
        self.scroll.ensureWidgetVisible(self.result)

    def _set_busy(self, busy, text=""):
        self._busy = busy
        for widget in (self.root_input, self.pick_button, self.test_button, self.confirm_button, self.cancel_button):
            widget.setEnabled(not busy)
        if busy:
            self._show_result(text)

    def _run(self, operation, completed, text):
        self._set_busy(True, text)

        def guarded():
            try:
                return operation(), None
            except Exception as error:
                return None, error

        def finished(value):
            self._set_busy(False)
            result, error = value
            if error is None:
                completed(result)
            elif isinstance(error, SetupAlreadyCompleted):
                plain_notice(self, "Configuração inicial", str(error), QMessageBox.Information)
                self.accept()
            else:
                message = str(error) if isinstance(error, SetupError) else "Não foi possível concluir. Verifique a rede e as permissões e tente novamente."
                self._show_result(message, problem=True)

        worker = OperationWorker(guarded)
        connect_worker(worker.signals.completed, self, finished)
        self._worker = worker
        QThreadPool.globalInstance().start(worker)

    # -------------------------------------------------------------- ações
    def _inspect(self, after=None):
        """Confere o destino fora da GUI; ``after(situação)`` continua se ele servir."""
        text = self.root_input.text()

        def operation():
            root = normalize_root(text, self.service.app_root)
            status, detail = check_access(root)
            return root, status, detail, location_advice(root, self.service.app_root)

        def completed(value):
            root, status, detail, advice = value
            self._checked = (text, status)
            self._show_result(detail + (f"\n{advice}" if advice else ""), problem=not status.usable)
            if after is not None and status.usable:
                after(root, status, advice)

        self._run(operation, completed, "Testando o acesso…")

    def test_access(self):
        if not self._busy:
            self._inspect()

    def confirm(self):
        if not self._busy:
            self._inspect(self._confirm_checked)

    def _confirm_checked(self, root, status, advice):
        lines = [f"Pasta: {root}", "", status.message]
        if advice:
            lines += ["", advice]
        lines += ["", "Usar esta biblioteca existente?" if status.state == EXISTING else "Preparar a biblioteca nesta pasta?"]
        if plain_question(self, "Confirmar a pasta da biblioteca", "\n".join(lines)) != QMessageBox.Yes:
            return
        self._run(lambda: complete_setup(self.service, root, status.state, self.require_existing),
                  lambda _status: self.accept(), "Preparando a biblioteca…")

    def reject(self):
        if not self._busy:
            super().reject()

    def closeEvent(self, event):
        if self._busy:
            event.ignore()
        else:
            super().closeEvent(event)
