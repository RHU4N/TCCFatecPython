import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from types import SimpleNamespace
from unittest.mock import Mock
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QLabel, QMessageBox
from src.models.tcc import Tcc
from src.ui.styles import apply_theme
from src.ui.text_safety import plain_label, plain_notice, plain_question, plain_text_prompt, plain_tooltip
from src.ui.widgets.tcc_card import TccCardWidget
from src.ui.details_dialog import DetailsDialog
from src.ui.main_window import MainWindow


def test_untrusted_text_cannot_load_local_image(tmp_path):
    app = QApplication.instance() or QApplication([]); apply_theme(app)
    path = tmp_path / "marker.png"
    marker = QPixmap(100, 60); marker.fill(QColor("#fa0101")); marker.save(str(path))
    text = 'EDITANDO: <img src="' + path.as_uri() + '">'
    label = plain_label(text); label.show(); app.processEvents()
    assert label.textFormat() == Qt.PlainText and label.text() == text
    image = label.grab().toImage()
    assert not any(image.pixelColor(x, y) == QColor("#fa0101") for x in range(image.width()) for y in range(image.height()))
    label.close(); app.processEvents()


def test_account_and_document_labels_are_plain():
    app = QApplication.instance() or QApplication([]); apply_theme(app)
    payload = '<img src="file:///untrusted.png">'
    assert "<img" not in plain_tooltip(payload)
    assert "&lt;img" in plain_tooltip(payload)
    item = Tcc(id="1", titulo=payload, autores=[payload], curso=payload, orientador=payload, tipo_documental=payload, palavras_chave=[payload], resumo=payload)
    card = TccCardWidget(item); details = DetailsDialog(item)
    title = card.findChild(QLabel, "cardTitle")
    assert "<img" not in title.toolTip() and "&lt;img" in title.toolTip()
    service = Mock(); service.list.return_value = [item]; service.search.return_value = [item]
    window = MainWindow(service, Mock(), SimpleNamespace(role="STUDENT", nome=payload, ra="123"))
    for widget in (card, details, window):
        labels = [label for label in widget.findChildren(QLabel) if "<img" in label.text()]
        assert labels and all(label.textFormat() == Qt.PlainText for label in labels)
        widget.close()
    app.processEvents()


def test_confirmations_keep_untrusted_document_title_literal(monkeypatch):
    app = QApplication.instance() or QApplication([])
    text = 'Trabalho: <img src="file:///untrusted.png">'
    def question(self):
        assert self.textFormat() == Qt.PlainText and self.text() == text
        return QMessageBox.No
    def prompt(self):
        assert self.labelText() == text
        assert all(label.textFormat() == Qt.PlainText for label in self.findChildren(QLabel))
        return QDialog.Rejected
    monkeypatch.setattr(QMessageBox, "exec", question)
    monkeypatch.setattr(QInputDialog, "exec", prompt)
    assert plain_question(None, "Arquivar", text) == QMessageBox.No
    assert plain_notice(None, "Erro", text) == QMessageBox.No
    assert plain_text_prompt(None, "Excluir", text)[1] is False
