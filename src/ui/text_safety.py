"""Mostra textos de contas e documentos literalmente, sem o HTML automático do Qt.

O AutoText do QLabel pode carregar imagens de caminhos locais ou UNC embutidos
em nomes não confiáveis. Defina PlainText ANTES de atribuir o conteúdo,
inclusive em diálogos de confirmação.
https://doc.qt.io/qtforpython-6/PySide6/QtWidgets/QLabel.html
"""
from html import escape
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QInputDialog, QLabel, QMessageBox


def plain_label(text="", **kwargs):
    label = QLabel(**kwargs)
    label.setTextFormat(Qt.PlainText)
    label.setText(text)
    return label


def plain_tooltip(text):
    # Dicas de contexto não têm PlainText: escapa o conteúdo num invólucro conhecido.
    return "<qt>" + escape(str(text)).replace("\n", "<br>") + "</qt>"


def plain_question(parent, title, text):
    dialog = QMessageBox(QMessageBox.Question, title, "", QMessageBox.Yes | QMessageBox.No, parent)
    dialog.setTextFormat(Qt.PlainText)
    dialog.setText(text)
    dialog.setDefaultButton(QMessageBox.No)
    return dialog.exec()


def plain_notice(parent, title, text, icon=QMessageBox.Warning):
    dialog = QMessageBox(icon, title, "", QMessageBox.Ok, parent)
    dialog.setTextFormat(Qt.PlainText)
    dialog.setText(text)
    return dialog.exec()


def plain_text_prompt(parent, title, text):
    dialog = QInputDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setLabelText("")  # cria o rótulo interno do Qt sem texto não confiável.
    for label in dialog.findChildren(QLabel):
        label.setTextFormat(Qt.PlainText)
    dialog.setLabelText(text)
    accepted = dialog.exec() == QDialog.Accepted
    return dialog.textValue(), accepted
