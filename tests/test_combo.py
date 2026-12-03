"""Caixas de seleção pesquisáveis: teclado, mouse, dados internos e proteção contra troca acidental."""

import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton, QVBoxLayout

from src.ui.combo import ComboBox, SearchableComboBox

COURSES = ["Análise e Desenvolvimento de Sistemas", "Eletrônica Industrial", "Gestão da Produção Industrial", "Gestão Empresarial"]


@pytest.fixture
def form():
    app = QApplication.instance() or QApplication([])
    dialog = QDialog()
    layout = QVBoxLayout(dialog)
    combo = SearchableComboBox()
    combo.addItem("Todos", "")
    for number, name in enumerate(COURSES):
        combo.addItem(name, f"id-{number}")
    other, submit = QLineEdit(), QPushButton("Salvar")
    submit.setDefault(True)
    for widget in (combo, other, submit):
        layout.addWidget(widget)
    events = SimpleNamespace(index=[], activated=[], submitted=[])
    combo.currentIndexChanged.connect(events.index.append)
    combo.activated.connect(events.activated.append)
    submit.clicked.connect(lambda: events.submitted.append(True))
    dialog.resize(420, 200)
    dialog.show()
    dialog.activateWindow()
    combo.setFocus()
    app.processEvents()
    yield SimpleNamespace(app=app, dialog=dialog, combo=combo, other=other, events=events)
    combo._completer.popup().hide()
    dialog.close()
    dialog.deleteLater()
    app.processEvents()


def type_text(form, text):
    form.combo.lineEdit().selectAll()
    for character in text:  # keyClicks não digita letras acentuadas
        QApplication.sendEvent(form.combo, QKeyEvent(QEvent.KeyPress, Qt.Key_unknown, Qt.NoModifier, character))
        form.app.processEvents()


def suggestions(form):
    popup = form.combo._completer.popup()
    model = popup.model()
    return [model.index(row, 0).data() for row in range(model.rowCount())] if popup.isVisible() else []


def press(form, key):
    popup = form.combo._completer.popup()
    QTest.keyClick(popup if popup.isVisible() else form.combo, key)
    form.app.processEvents()


@pytest.mark.parametrize("typed, expected", [
    ("gestao", [COURSES[2], COURSES[3]]),       # sem acento
    ("INDUSTRIAL", [COURSES[1], COURSES[2]]),   # caixa e meio do texto
    ("sistemas analise", [COURSES[0]]),         # termos fora de ordem
    ("Eletrô", [COURSES[1]]),                   # com acento
    ("inexistente", []),
])
def test_typing_suggests_any_part_without_accent_or_case(form, typed, expected):
    type_text(form, typed)
    assert suggestions(form) == expected
    assert form.events.index == [] and form.combo.currentData() == ""  # digitar não altera nada


def test_suggestions_follow_the_text_and_enter_confirms_the_highlighted_option(form):
    type_text(form, "gest")
    assert len(suggestions(form)) == 2
    QTest.keyClicks(form.combo, "ao emp")
    form.app.processEvents()
    assert suggestions(form) == [COURSES[3]]
    press(form, Qt.Key_Return)
    assert form.combo.currentData() == "id-3" and form.combo.currentText() == COURSES[3]
    assert form.events.index == [4] and form.events.activated == [4]  # um único disparo
    assert not form.events.submitted


def test_arrows_choose_another_suggestion(form):
    type_text(form, "gestao")
    press(form, Qt.Key_Down)
    assert form.combo.lineEdit().text() == "gestao"  # navegar não sobrescreve o texto
    press(form, Qt.Key_Return)
    assert form.combo.currentData() == "id-3"


def test_mouse_selects_a_suggestion(form):
    type_text(form, "industrial")
    popup = form.combo._completer.popup()
    QTest.mouseClick(popup.viewport(), Qt.LeftButton, pos=popup.visualRect(popup.model().index(1, 0)).center())
    form.app.processEvents()
    assert form.combo.currentData() == "id-2"


def test_escape_closes_suggestions_then_restores_without_closing_the_dialog(form):
    form.combo.setCurrentIndex(4)
    type_text(form, "eletr")
    press(form, Qt.Key_Escape)
    assert not form.combo._completer.popup().isVisible() and form.dialog.isVisible()
    press(form, Qt.Key_Escape)
    assert form.dialog.isVisible() and form.combo.lineEdit().text() == COURSES[3]
    assert form.combo.currentData() == "id-3"


@pytest.mark.parametrize("text, data", [("curso inventado", "id-3"), ("gestao", "id-3"), ("eletronica industrial", "id-1"), ("", "")])
def test_leaving_the_field_never_keeps_an_unknown_option(form, text, data):
    form.combo.setCurrentIndex(4)
    type_text(form, text) if text else (form.combo.lineEdit().selectAll(), QTest.keyClick(form.combo, Qt.Key_Delete))
    form.combo._completer.popup().hide()
    form.other.setFocus()
    form.app.processEvents()
    assert form.combo.currentData() == data
    assert form.combo.lineEdit().text() == form.combo.currentText() and form.combo.count() == 5


def test_enter_with_unconfirmed_text_does_not_submit_the_form(form):
    form.combo.setCurrentIndex(4)
    type_text(form, "xyz")
    press(form, Qt.Key_Return)
    assert not form.events.submitted and form.combo.currentData() == "id-3"


def test_same_contract_as_a_plain_list(form):
    combo = form.combo
    combo.setCurrentText(COURSES[0])
    assert combo.currentData() == "id-0"
    combo.setCurrentText("não existe")
    assert combo.currentData() == "id-0" and combo.currentText() == COURSES[0]
    combo.blockSignals(True)
    combo.clear()
    combo.addItem("Todos", "")
    combo.addItem(COURSES[0], "id-0")
    combo.setCurrentIndex(max(0, combo.findData("id-0")))
    combo.blockSignals(False)
    assert combo.currentText() == combo.lineEdit().text() == COURSES[0]
    combo.setCurrentIndex(-1)
    assert combo.currentText() == ""


def test_arrow_opens_the_complete_list_wide_enough(form):
    type_text(form, "gest")
    form.combo._completer.popup().hide()
    form.combo.resize(120, form.combo.height())
    form.combo.showPopup()
    form.app.processEvents()
    assert form.combo.view().model().rowCount() == 5
    assert form.combo.view().minimumWidth() >= form.combo.view().sizeHintForColumn(0)
    assert form.combo.lineEdit().text() == "Todos"
    form.combo.hidePopup()


def test_clicking_the_text_opens_all_options(form):
    QTest.mouseClick(form.combo.lineEdit(), Qt.LeftButton)
    form.app.processEvents()
    assert suggestions(form) == ["Todos", *COURSES]
    press(form, Qt.Key_Escape)
    assert form.combo.currentData() == ""


@pytest.mark.parametrize("kind", [ComboBox, SearchableComboBox])
def test_mouse_wheel_over_an_unfocused_list_does_not_change_it(form, kind):
    combo = kind()
    combo.addItems(COURSES)
    form.dialog.layout().addWidget(combo)
    form.other.setFocus()
    form.app.processEvents()
    event = QWheelEvent(QPointF(5, 5), QPointF(combo.mapToGlobal(QPoint(5, 5))), QPoint(), QPoint(0, -120),
                        Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(combo, event)
    assert combo.currentIndex() == 0 and not event.isAccepted()


def test_catalog_filter_runs_once_per_confirmed_choice(tmp_path):
    from src.models.tcc import Tcc
    from src.services.tcc_service import TccService
    from src.storage.local_storage import LocalFolderStorage
    from src.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    service = TccService(LocalFolderStorage(tmp_path / "TCCs"), SimpleNamespace(event=lambda *a, **k: True))
    service._items = [Tcc(id=str(i), titulo=f"Trabalho fictício {i}", autores=["Ana Fictícia"], curso=COURSES[i], ano="2024") for i in range(4)]
    window = MainWindow(service, SimpleNamespace(event=lambda *a, **k: True), SimpleNamespace(role="STUDENT", nome="x", ra="1"))
    window.show()
    window.activateWindow()
    combo = window.combos["curso"]
    combo.setFocus()
    app.processEvents()
    calls = []
    original = window.refresh
    window.refresh = lambda *a, **k: (calls.append(1), original())
    combo.lineEdit().selectAll()
    QTest.keyClicks(combo, "eletro")
    end = time.monotonic() + .4
    while time.monotonic() < end:
        app.processEvents()
    assert calls == [] and len(window.rows) == 4
    QTest.keyClick(combo._completer.popup(), Qt.Key_Return)
    app.processEvents()
    assert calls == [1] and [row.curso for row in window.rows] == [COURSES[1]]
    assert window.list.item(0).data(Qt.AccessibleTextRole).startswith("Trabalho fictício 1. Ana Fictícia")
    window.clear()
    assert combo.currentText() == combo.lineEdit().text() == "Todos" and len(window.rows) == 4
    window.close()
    window.deleteLater()
    app.processEvents()
