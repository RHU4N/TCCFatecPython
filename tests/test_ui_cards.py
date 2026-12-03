import os
import inspect
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QMessageBox
from PySide6.QtCore import Qt

from src.models.tcc import Tcc
from src.ui.main_window import BackgroundWorker, MainWindow, sort_filter_values
from src.ui.details_dialog import DetailsDialog
from src.ui.widgets.tcc_card import TccCardWidget


class Service:
    def __init__(self, items): self.items = items
    def list(self): return self.items
    def search(self, **_filters): return self.items
    def refresh(self): return self.items
    def update(self, *_args): raise AssertionError("STUDENT must not update")
    def reextract(self, *_args): raise AssertionError("STUDENT must not reprocess")


class Logger:
    def __init__(self): self.rows = []
    def event(self, *args, **kwargs): self.rows.append((args, kwargs))
    def read(self): return []


def sample_tcc():
    return Tcc(
        id="1", titulo="Sistema acadêmico institucional",
        autores=["Ana Silva", "Bruno Souza"], curso="ADS",
        palavras_chave=["IA", "Educação", "Software", "Biblioteca"], orientador="José Lima",
        ano="2025", tipo_documental="TCC",
        resumo="Uma solução acadêmica para organizar documentos e facilitar consultas na biblioteca.",
    )


def test_card_exposes_document_and_both_actions():
    app = QApplication.instance() or QApplication([])
    tcc = sample_tcc(); card = TccCardWidget(tcc)
    details, consult = [], []
    card.details_requested.connect(details.append)
    card.consult_requested.connect(consult.append)
    card.details_button.click(); card.consult_button.click()
    assert details == [tcc] and consult == [tcc]
    rendered = " ".join(label.text() for label in card.findChildren(QLabel))
    assert "Palavras-chave: IA • Educação • Software • +1" in rendered
    card.set_selected(True)
    assert card.property("selected") is True
    card.close(); app.processEvents()


def test_main_window_renders_catalog_as_cards():
    app = QApplication.instance() or QApplication([])
    window = MainWindow(Service([sample_tcc()]), Logger())
    assert window.list.count() == 1
    item = window.list.item(0)
    assert isinstance(window.list.itemWidget(item), TccCardWidget)
    assert item.data(0x0100).id == "1"
    assert window.result_count.text() == "1 de 1 exibidos"
    keyword_options = [window.combos["palavra_chave"].itemText(index) for index in range(window.combos["palavra_chave"].count())]
    assert keyword_options == ["Todos", "Biblioteca", "Educação", "IA", "Software"]
    window.close(); app.processEvents()


def test_filter_is_a_selection_and_catalog_is_incremental():
    app = QApplication.instance() or QApplication([])
    items = [Tcc(id=str(index), titulo=f"TCC {index}", curso="Segurança da Informação") for index in range(135)]
    window = MainWindow(Service(items), Logger())
    course = window.combos["curso"]
    for combo in window.combos.values():  # digitar localiza, mas só existe seleção de opções
        combo.setCurrentText("opção inexistente")
        assert combo.currentText() == "Todos" and combo.count() >= 1
    assert course.currentText() == "Todos"
    assert window.list.count() == window.PAGE_SIZE
    assert window.result_count.text() == f"{window.PAGE_SIZE} de 135 exibidos"
    for _ in range(4): window.load_more()
    assert window.list.count() == 135
    window.close(); app.processEvents()


def test_student_cannot_see_or_execute_metadata_admin_actions(monkeypatch):
    app = QApplication.instance() or QApplication([]); tcc = sample_tcc()
    student = SimpleNamespace(role="STUDENT", nome="Aluno", ra="1")
    details = DetailsDialog(tcc, can_admin=False)
    assert details.edit_button.isHidden() and details.reextract_button.isHidden()
    logger = Logger(); window = MainWindow(Service([tcc]), logger, student)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: None)
    window.edit(tcc, None); window.reextract(tcc, None)
    assert [kwargs["action"] for _args, kwargs in logger.rows] == ["TCC_EDIT", "TCC_REPROCESS"]
    details.close(); window.close(); app.processEvents()


def test_review_badge_admin_status_filter_and_filesystem_workers_are_separate():
    app = QApplication.instance() or QApplication([])
    review = sample_tcc(); review.status = "REVISAO"
    admin = SimpleNamespace(role="ADMIN", nome="Admin", ra="1")
    window = MainWindow(Service([review]), Logger(), admin)
    assert "status" in window.combos
    rendered = " ".join(label.text() for label in window.list.findChildren(QLabel))
    assert "Revisão pendente" in rendered
    assert "BackgroundWorker(self.service.refresh)" in inspect.getsource(MainWindow.refresh_catalog)
    assert "count_pending_entry_files" in inspect.getsource(MainWindow.start_entry_count)
    assert "QWidget" not in inspect.getsource(BackgroundWorker.run)
    window.close(); app.processEvents()


def test_year_filter_options_are_numeric_descending_and_searchable():
    values = sort_filter_values("ano", ["2019", "2026", "2024", "2021"])
    assert ["Todos", *values] == ["Todos", "2026", "2024", "2021", "2019"]
    assert [value for value in values if "202" in value] == ["2026", "2024", "2021"]
