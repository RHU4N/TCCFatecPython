"""Etapa 13 — histórico: corte de interface informado, eventos anteriores e CSV completo."""
import csv
import json
import os
import time
from datetime import datetime, timedelta, timezone
from functools import partial
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

from src.services.log_service import LogService  # noqa: E402
from src.ui.admin_logs import LogsTab  # noqa: E402

TOTAL, SCREEN = 600, 100


def _write_logs(root):
    """600 eventos em 3 dias e 2 estações, com linhas inválidas e parciais."""
    now = datetime.now(timezone.utc)
    for day in range(3):
        moment = now - timedelta(days=day + 1)
        folder = root / f"{moment:%Y-%m-%d}"; folder.mkdir(parents=True, exist_ok=True)
        lines = []
        for index in range(TOTAL // 3):
            stamp = (moment.replace(hour=12, minute=0, second=0) + timedelta(seconds=index)).isoformat()
            ra = "111" if index % 2 else "222"
            lines.append(json.dumps({"timestampUtc": stamp, "eventType": "TCC_OPEN", "ra": ra, "userName": f"Aluno {ra}",
                                     "computerName": f"PC-{day}", "tccTitle": "Trabalho", "durationSeconds": 5}))
        lines.insert(10, "{json quebrado")
        (folder / f"PC-{day}_s.jsonl").write_text("\n".join(lines) + '\n{"timestampUtc": "parcial', encoding="utf-8")


def test_iter_period_returns_everything_and_read_period_reports_total(tmp_path):
    _write_logs(tmp_path)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*.jsonl")}
    service = LogService(tmp_path)
    today = datetime.now().date()
    assert sum(1 for _ in service.iter_period(today - timedelta(days=10), today)) == TOTAL
    rows, truncated = service.read_period(today - timedelta(days=10), today, max_rows=SCREEN)
    assert truncated and len(rows) == SCREEN and service.last_period_matches == TOTAL
    assert rows[0]["timestampUtc"] >= rows[-1]["timestampUtc"]  # os mais recentes primeiro
    assert {path: path.read_bytes() for path in tmp_path.rglob("*.jsonl")} == before  # nada alterado


def test_truncated_history_offers_older_events_and_exports_every_filtered_row(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    _write_logs(tmp_path / "Logs")
    logger = LogService(tmp_path / "Logs")
    logger.read_period = partial(logger.read_period, max_rows=SCREEN)  # limite de tela pequeno para o teste
    console = SimpleNamespace(logger=logger, task=lambda operation, completed, failed=None: completed(operation()))
    tab = LogsTab(console)
    tab.start_date.setDate(tab.start_date.date().addDays(-30))
    tab.reload()
    assert tab.truncated and tab.older_button.isVisibleTo(tab) and "600" in tab.status.text()
    assert len(tab.table.records) == SCREEN

    tab.table.search.setText("111")  # filtro aplicado: só o RA 111 (metade dos eventos)
    tab.table.apply()
    target = tmp_path / "historico.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(target), "CSV (*.csv)"))
    tab.export()
    with open(target, encoding="utf-8-sig") as stream:
        exported = list(csv.DictReader(stream))
    assert len(exported) == TOTAL // 2 and {row["ra"] for row in exported} == {"111"}  # todo o período, não só a tela

    newest_loaded = tab.all_rows[0]["timestampUtc"]
    tab.show_older()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and tab.all_rows and tab.all_rows[0]["timestampUtc"] == newest_loaded:
        app.processEvents(); QTest.qWait(10)
    assert tab.all_rows and tab.all_rows[0]["timestampUtc"] < newest_loaded  # passou aos eventos anteriores
    tab.close()
