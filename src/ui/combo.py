"""Caixas de seleção: digitação para localizar e proteção contra troca acidental."""

from PySide6.QtCore import QRect, QStringListModel, Qt, Signal
from PySide6.QtWidgets import QComboBox, QCompleter, QLineEdit
from shiboken6 import isValid

from src.services.library_paths import normalize_text


class ComboBox(QComboBox):
    """Lista fixa. A roda do mouse só altera o valor quando o campo tem foco.

    Sem isso, rolar um formulário com o cursor sobre a lista trocava o valor
    (por exemplo, o curso ou o tipo na Central de Revisão).
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()  # a área de rolagem recebe o movimento

    def showPopup(self):
        """A lista aberta mostra o texto inteiro, sem ultrapassar a tela."""
        view = self.view()
        wanted = max(self.width(), view.sizeHintForColumn(0) + view.verticalScrollBar().sizeHint().width() + 24)
        view.setMinimumWidth(min(wanted, self.screen().availableGeometry().width() - 40))
        super().showPopup()


class _SearchEdit(QLineEdit):
    """Campo interno: clicar no texto abre as opções, como numa lista comum."""

    clicked = Signal()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self.isEnabled():
            self.clicked.emit()


class SearchableComboBox(ComboBox):
    """Localiza opções ao digitar (qualquer parte, sem acento ou caixa).

    Digitar apenas sugere: o índice só muda ao confirmar uma opção existente,
    então itemData/currentData e os sinais funcionam como numa lista comum e
    nenhum valor inexistente pode ser gravado.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setLineEdit(_SearchEdit(self))
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.setCompleter(None)  # o padrão só compara o começo do texto
        self._completer = QCompleter(self)
        # A lista pertence ao QCompleter: se fosse do combo, seria destruída antes
        # dele e derrubaria o processo ao fechar a janela.
        self._options = QStringListModel(self._completer)
        self._completer.setModel(self._options)
        self._completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self._completer.setMaxVisibleItems(10)
        self._completer.setWidget(self)
        self._popup = None  # criada ao sugerir; ver _suggesting
        # Associado ao combo (dono do foco), e não ao campo interno: assim a
        # navegação com setas não sobrescreve o que foi digitado.
        self._completer.activated.connect(self._choose)
        self.lineEdit().textEdited.connect(self._suggest)
        self.lineEdit().clicked.connect(self._open_all)

    # Contrato de uma lista não editável: o texto atual é sempre o da opção.
    def currentText(self):
        return self.itemText(self.currentIndex())

    def setCurrentText(self, text):
        index = self.findText(text)
        if index >= 0:
            self.setCurrentIndex(index)

    def _suggesting(self):
        # QCompleter.popup() criaria uma lista nova; perder o foco durante o
        # fechamento da janela não pode fazer isso.
        return self._popup is not None and isValid(self._popup) and self._popup.isVisible()

    def _pending(self):
        return self.lineEdit().text() != self.currentText()

    def _restore(self):
        self.lineEdit().setText(self.currentText())

    def _matches(self, text):
        terms = normalize_text(text).split()
        texts = (self.itemText(index) for index in range(self.count()))
        return [option for option in texts if all(term in normalize_text(option) for term in terms)]

    def _suggest(self, text):
        options = self._matches(text)
        self._options.setStringList(options)
        if not options:
            if self._suggesting():
                self._popup.hide()
            return
        popup = self._popup = self._completer.popup()
        width = popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 24
        limit = self.screen().availableGeometry().width() - 40
        self._completer.complete(QRect(0, 0, min(max(self.width(), width), limit), self.height()))
        # Enter confirma a linha destacada: a opção atual, se listada, ou a primeira.
        row = options.index(self.currentText()) if not text and self.currentText() in options else 0
        popup.setCurrentIndex(self._completer.completionModel().index(row, 0))

    def _choose(self, text):
        index = self.findText(text)
        if index >= 0:
            self.setCurrentIndex(index)
            self._restore()
            self.lineEdit().selectAll()
            self.activated.emit(index)

    def _settle(self):
        """Ao sair do campo: aceita o nome exato de uma opção ou volta ao valor anterior."""
        if self._suggesting() or not self._pending():
            return
        wanted = normalize_text(self.lineEdit().text())
        if not wanted:
            # Campo apagado volta à opção neutra ("Todos", "Selecione…"), quando existe.
            index = 0 if self.count() and self.itemData(0) in ("", None) and self.itemText(0) else -1
        else:
            index = next((i for i in range(self.count()) if normalize_text(self.itemText(i)) == wanted), -1)
        if index >= 0 and index != self.currentIndex():
            self.setCurrentIndex(index)
            self.activated.emit(index)
        self._restore()

    def keyPressEvent(self, event):
        # Com as sugestões abertas, o QCompleter repassa as teclas para cá antes de agir.
        confirm = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if self._suggesting() and (confirm or event.key() == Qt.Key.Key_Escape):
            chosen = self._popup.currentIndex()
            self._popup.hide()
            if confirm and chosen.isValid():
                self._choose(chosen.data())
            event.accept()
        elif self._pending() and event.key() == Qt.Key.Key_Escape:
            self._restore()
            event.accept()
        elif self._pending() and confirm:
            self._settle()  # não envia o formulário com um texto ainda não confirmado
            event.accept()
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason:
            self._settle()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason, Qt.FocusReason.ShortcutFocusReason):
            self.lineEdit().selectAll()

    def _open_all(self):
        if not self._pending():
            self.lineEdit().selectAll()
            self._suggest("")

    def showPopup(self):
        if self._suggesting():
            self._popup.hide()
        self._restore()
        super().showPopup()
