import json
from pathlib import Path
import stat
import sys
from types import SimpleNamespace

from src.models.user import User
from src.services.authentication import SessionContext
from src.services.log_service import LogService
from src.services.settings_service import application_root, SettingsService
from src.ui.log_presentation import matches_log_identity


def test_unc_app_and_configuration_never_replace_client_name(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"\\SERVIDOR\BibliotecaTCC\App\BibliotecaTcc.exe")
    monkeypatch.setattr("platform.node", lambda: "PC-BIB-01")
    app_root = application_root()
    assert app_root == Path(r"\\SERVIDOR\BibliotecaTCC\App")
    config = app_root / "Data" / "settings.json"
    original_exists, original_read, original_open = Path.exists, Path.read_text, Path.open
    original_lstat = Path.lstat
    def exists(self):
        return True if self == config else original_exists(self)
    def read(self, *args, **kwargs):
        if self == config: return json.dumps({"library_root": r"\\SERVIDOR\BibliotecaTCC\Library"})
        return original_read(self, *args, **kwargs)
    def opened(self, mode="r", *args, **kwargs):
        if self.is_relative_to(app_root) and any(flag in mode for flag in "wax+"):
            raise AssertionError("STUDENT não deve gravar na pasta App")
        return original_open(self, mode, *args, **kwargs)
    def lstat(self):
        # Mesmo share simulado das leituras abaixo, com metadados de ACL/caminho
        # preservados para que o guard de links possa atravessar a árvore.
        if self == config or self in config.parents:
            return SimpleNamespace(st_mode=stat.S_IFREG if self == config else stat.S_IFDIR, st_file_attributes=0)
        return original_lstat(self)
    monkeypatch.setattr(Path, "exists", exists)
    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr("src.services.settings_service.strict_exists", lambda path: Path(path) == config or original_exists(Path(path)))
    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(Path, "open", opened)
    settings = SettingsService(config, app_root / "Library").load()
    assert settings.library_root == r"\\SERVIDOR\BibliotecaTCC\Library"
    session = SessionContext.for_user(User("u", "123.456.789", "Ana Silva"))
    remote_logger = LogService(settings.paths.logs_root, session)
    assert remote_logger.path.name.startswith("PC-BIB-01_")
    # Physical writes remain local in this test; no SMB server is presumed to exist.
    logger = LogService(tmp_path / "Logs", session)
    assert logger.event("LOGIN_SUCCESS")
    row = logger.read()[0]
    assert row["computerName"] == "PC-BIB-01" and row["computerName"] != "SERVIDOR"
    assert row["ra"] == "123456789" and session.computer_name == "PC-BIB-01"
    assert matches_log_identity(row, "123.456.789")


def test_log_query_normalizes_legacy_ra_without_rewriting_it():
    row = {"ra": "123.456.789", "userName": "Ana Silva"}
    assert matches_log_identity(row, "123456789")
    assert row["ra"] == "123.456.789"


def test_relative_constructor_paths_stay_anchored_after_cwd_changes(tmp_path, monkeypatch):
    from src.services.settings_service import AppSettings
    from src.services.user_repository import UserRepository
    from src.storage.local_storage import LocalFolderStorage
    from src.services.entry_sync_service import EntrySyncService
    from src.services.tcc_service import TccService
    monkeypatch.chdir(tmp_path)
    users = UserRepository("Library/Contas/users.json", "Library/Dados/courses.json")
    storage = LocalFolderStorage("Library/TCCs", "Library/Dados/courses.json")
    settings = SettingsService("App/Data/settings.json", tmp_path / "Library")
    logs = LogService("Library/Logs")
    sync = EntrySyncService(TccService(storage, logs), "Library/Entrada", "Library/Dados/import")
    outside = tmp_path / "other-cwd"; outside.mkdir(); monkeypatch.chdir(outside)
    users.bootstrap_admin("admin", "Biblioteca", "senha-admin-1")
    storage.add_course("ADS")
    assert storage.list_courses() == ["ADS"]
    settings.save(AppSettings(str(tmp_path / "Library")))
    assert settings.load().library_root == str(tmp_path / "Library")
    assert logs.event("TEST") and len(logs.read()) == 1
    assert sync.entry_root == tmp_path / "Library" / "Entrada"
    assert users.admins_path.is_file() and not (outside / "Library").exists()


def test_mapped_library_configuration_is_preserved_with_different_cwd(tmp_path, monkeypatch):
    app = tmp_path / "App"
    config = app / "Data" / "settings.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"library_root": r"R:\BibliotecaTCC\Library"}), encoding="utf-8")
    outside = tmp_path / "shortcut-cwd"
    outside.mkdir()
    monkeypatch.chdir(outside)
    monkeypatch.delenv("TCC_LIBRARY_ROOT", raising=False)
    monkeypatch.delenv("TCC_STORAGE_PATH", raising=False)
    assert SettingsService(config, app / "Library").load().library_root == r"R:\BibliotecaTCC\Library"
    assert not (outside / "Library").exists()
