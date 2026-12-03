"""Etapas 07/08 — catálogo responsivo e histórico por período."""
import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from src.models.tcc import Tcc  # noqa: E402
from src.services.log_service import LogService  # noqa: E402
from src.services.search_service import search  # noqa: E402
from src.ui.log_presentation import TECHNICAL_CATEGORY, event_category, event_label  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402


class Service:
    storage = None

    def __init__(self, items): self.items = items
    def list(self): return list(self.items)
    def search(self, **filters): return search(self.items, **filters)
    def courses(self): return sorted({item.curso for item in self.items})
    def active_courses(self): return self.courses()


class Logger:
    session = None
    def event(self, *_args, **_kwargs): return True


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("pixels", [(1366, 768), (1024, 768)])
def test_catalog_shows_whole_results_at_150_percent(app, pixels):
    items = [Tcc(id=str(index), titulo=f"Sistema fictício {index} para gestão de laboratórios e empréstimo de equipamentos",
                 autores=["Autora Fictícia", "Autor Exemplo"], curso="Gestão Empresarial", ano="2024", orientador="Prof. Fictício",
                 palavras_chave=["Gestão", "Inventário"], tipo_documental="TCC") for index in range(12)]
    window = MainWindow(Service(items), Logger(), SimpleNamespace(role="STUDENT", nome="Aluno", ra="1"))
    window.resize(int(pixels[0] / 1.5), int((pixels[1] - 40) / 1.5)); window.show()
    for _ in range(10):
        app.processEvents(); QTest.qWait(20)
    viewport = window.list.viewport().height()
    whole = [item for item, _card in window.card_by_item
             if window.list.visualItemRect(item).top() >= 0 and window.list.visualItemRect(item).bottom() <= viewport]
    assert len(whole) >= 2  # P1-05: antes nenhum resultado cabia inteiro
    for _item, card in window.card_by_item[:2]:
        assert card.rect().contains(card.consult_button.geometry()) and card.height() < 170
    assert not window.filter_toggle.isChecked()  # filtros recolhidos em janelas baixas
    window.close(); app.processEvents()


def test_history_reads_old_periods_beyond_recent_window_and_tolerates_broken_lines(tmp_path):
    root = tmp_path / "Logs"
    old = root / "2024-03-10"; old.mkdir(parents=True)
    lines = [json.dumps({"timestampUtc": "2024-03-10T12:00:00+00:00", "eventType": "TCC_OPEN", "ra": "1"})] * 3
    (old / "PC-01_a.jsonl").write_text("\n".join(lines) + "\n{parcial", encoding="utf-8")
    recent = root / "2026-11-20"; recent.mkdir()
    (recent / "PC-02_b.jsonl").write_text("\n".join(json.dumps({"timestampUtc": "2026-11-20T10:00:00+00:00", "eventType": "LOGIN_SUCCESS"})
                                                    for _ in range(6000)), encoding="utf-8")
    before = {path: path.read_bytes() for path in root.rglob("*.jsonl")}
    service = LogService(root)
    rows, truncated = service.read_period("2024-03-01", "2024-03-31")
    assert len(rows) == 3 and not truncated and all(row["eventType"] == "TCC_OPEN" for row in rows)
    rows, truncated = service.read_period("2026-11-01", "2026-11-30", max_rows=5000)
    assert len(rows) == 5000 and truncated
    assert {path: path.read_bytes() for path in root.rglob("*.jsonl")} == before  # nada é alterado


def test_event_names_are_translated_and_grouped():
    assert event_label("LOGIN_SUCCESS") == "Entrou no sistema"
    assert event_label("TCC_OPEN") == "Iniciou consulta" and event_label("TCC_CLOSE") == "Finalizou consulta"
    assert event_label("TCC_TRASHED") == "Enviou trabalho para Lixeira"
    assert event_category("LOGIN_SUCCESS") == "Acessos" and event_category("TCC_OPEN") == "Consultas de TCCs"
    assert event_category("TCC_TRASHED") == "Operações do acervo" and event_category("USER_CREATED") == "Usuários"
    assert event_category("BLOCKED_ACTION") == "Segurança"
    assert event_category("DOCUMENT_RUNTIME_FAILED") == TECHNICAL_CATEGORY == event_category("EVENTO_ANTIGO_DESCONHECIDO")


def test_history_calendar_does_not_include_the_following_day_and_keeps_latest_bounded(tmp_path):
    root = tmp_path / "Logs"
    for day, count in (("2024-03-10", 30), ("2024-03-11", 2)):
        folder = root / day
        folder.mkdir(parents=True)
        (folder / "synthetic.jsonl").write_text("\n".join(json.dumps({
            "timestampUtc": f"{day}T12:{index:02d}:00+00:00", "eventType": "TCC_OPEN", "id": index,
        }) for index in range(count)), encoding="utf-8")
    rows, truncated = LogService(root).read_period("2024-03-10", "2024-03-10", max_rows=5)
    assert truncated and [row["id"] for row in rows] == [29, 28, 27, 26, 25]
    assert all(row["timestampUtc"].startswith("2024-03-10") for row in rows)
