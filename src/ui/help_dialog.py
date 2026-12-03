"""Consulta os manuais locais sem depender de navegador, internet ou servidor."""

from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QMessageBox, QTextBrowser, QVBoxLayout

from src.services.settings_service import application_root
from src.version import build_summary


class HelpDialog(QDialog):
    """Exibe os manuais em Markdown que acompanham o pacote."""
    GUIDES = (
        ("Manual de utilização", "MANUAL_USUARIO.md"),
        ("Instalação e manutenção", "DEPLOY_FATEC.md"),
        ("Roteiro de homologação", "RUNBOOK_FATEC.md"),
        ("Guia rápido de solução de problemas", "manuais/SOLUCAO_DE_PROBLEMAS.md"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ajuda • Biblioteca Fatec")
        self.resize(700, 510)
        layout = QVBoxLayout(self)
        self.guide = QComboBox()
        self.guide.setAccessibleName("Manual a consultar")
        for label, filename in self.GUIDES:
            self.guide.addItem(label, filename)
        layout.addWidget(self.guide)
        self.content = QTextBrowser()
        self.content.setAccessibleName("Conteúdo do manual")
        self.content.setOpenLinks(False)
        self.content.setOpenExternalLinks(False)
        layout.addWidget(self.content, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.guide.currentIndexChanged.connect(self._load)
        self._load()

    def _load(self):
        path = application_root() / "docs" / self.guide.currentData()
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            text = "Manual indisponível. Confira a pasta docs junto ao aplicativo."
        self.content.setMarkdown(text)


def show_about(parent):
    QMessageBox.about(parent, "Sobre a Biblioteca Fatec", build_summary())
