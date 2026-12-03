import json
from src.services.log_service import LogService
from src.ui.log_presentation import event_label, log_cells, local_day


def test_translation_keeps_jsonl_raw_and_utc(tmp_path):
    logger = LogService(tmp_path / "Logs")
    logger.event("TCC_CLOSE", durationSeconds=0)
    before = logger.path.read_bytes()
    row = logger.read()[0]
    cells = log_cells(row)
    assert cells[2] == "Finalizou consulta" and cells[5] == "0 s"
    assert row["eventType"] == "TCC_CLOSE" and row["timestampUtc"].endswith("+00:00")
    assert logger.path.read_bytes() == before
    assert event_label("TCC_DELETED") == "Excluiu um TCC"
    assert local_day(row)


def test_old_and_partial_log_lines_are_readable(tmp_path):
    path = tmp_path / "history.jsonl"
    path.write_text(json.dumps({"timestamp": "2025-01-01T12:00:00Z", "event_type": "TCC_OPEN", "tcc_title": "Antigo"}) + '\n{incomplete\n', encoding="utf-8")
    rows = LogService(path).read()
    assert len(rows) == 1 and log_cells(rows[0])[3] == "Antigo"
