import json
from pathlib import Path

from src.models.user import User
from src.services.authentication import SessionContext
from src.services.log_service import LogService
from src.services.settings_service import AppSettings, SettingsService


def test_settings_roundtrip_and_unc_path(tmp_path):
    service = SettingsService(tmp_path / "settings.json", tmp_path / "Library")
    settings = AppSettings(r"\\server\biblioteca\SistemaTCC", 5, False)
    service.save(settings)
    loaded = service.load()
    assert loaded.library_root == settings.library_root
    assert loaded.viewer_cache_size == 5


def test_log_files_are_separated_by_session_and_reader_consolidates(tmp_path):
    user = User("u", "123", "Aluno")
    first, second = SessionContext.for_user(user), SessionContext.for_user(user)
    LogService(tmp_path / "logs", first).event("LOGIN_SUCCESS")
    LogService(tmp_path / "logs", second).event("LOGIN_SUCCESS")
    files = list((tmp_path / "logs").rglob("*.jsonl"))
    assert len(files) == 2
    rows = LogService(tmp_path / "logs", first).read()
    assert len(rows) == 2 and {row["sessionId"] for row in rows} == {first.session_id, second.session_id}
    assert all("password" not in json.dumps(row).lower() for row in rows)


def test_new_log_format_uses_only_canonical_names_and_duration(tmp_path):
    user = User("u", "123", "Aluno")
    session = SessionContext.for_user(user)
    tcc = type("Tcc", (), {"id": "abc", "titulo": "Trabalho"})()
    logger = LogService(tmp_path / "logs", session)
    logger.event("TCC_CLOSE", tcc, durationSeconds=12)
    row = logger.read()[0]
    assert row["eventType"] == "TCC_CLOSE"
    assert row["tccId"] == "abc" and row["tccTitle"] == "Trabalho"
    assert row["durationSeconds"] == 12
    assert "timestamp" not in row and "event_type" not in row and "tcc_id" not in row
    assert set(row) == {"timestampUtc", "eventType", "sessionId", "userId", "userName", "ra", "role", "computerName", "tccId", "tccTitle", "details", "durationSeconds"}


def test_storage_read_test_does_not_require_write_and_shared_test_is_separate(tmp_path):
    storage = tmp_path / "tccs"; storage.mkdir(); (storage / "one.pdf").write_bytes(b"%PDF")
    read_only = SettingsService.test_storage(storage, require_write=False)
    assert read_only == {"exists": True, "readable": True, "writable": None, "pdf_count": 1}
    shared = SettingsService.test_shared_data(tmp_path / "shared")
    assert all(shared.values())


def test_invalid_settings_are_preserved_and_reported(tmp_path):
    path = tmp_path / "settings.json"; path.write_text("{invalid", encoding="utf-8")
    service = SettingsService(path, tmp_path / "Library")
    loaded = service.load()
    assert loaded.library_root == str(tmp_path / "Library")
    assert service.last_load_warning
    assert path.read_text(encoding="utf-8") == "{invalid"


def test_storage_scan_stops_after_limit_without_creating_thousands_of_files():
    consumed = []
    def values():
        for index in range(100):
            consumed.append(index)
            yield index
    assert SettingsService._count_limited(values(), 3) == "mais de 3"
    assert consumed == [0, 1, 2, 3]


def test_storage_write_probe_is_independent_from_scan_failure(tmp_path, monkeypatch):
    storage = tmp_path / "storage"; storage.mkdir()
    def unavailable_scan(_self, _pattern): raise OSError("rede indisponível para listagem")
    monkeypatch.setattr(Path, "rglob", unavailable_scan)
    result = SettingsService.test_storage(storage, require_write=True)
    assert result["readable"] is False
    assert result["writable"] is True
    assert not (storage / ".tcc-write-test.tmp").exists()
