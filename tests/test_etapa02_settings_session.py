"""Etapa 02: deployment vs shared settings, environment overrides, diagnostics and session regressions."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import Mock

import pytest

from src.services import diagnostics
from src.services.settings_service import (AppSettings, DeploymentConfigReadOnly, SettingsService,
                                           SharedSettingsService)

ADMIN = SimpleNamespace(role="ADMIN")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("TCC_LIBRARY_ROOT", raising=False)
    monkeypatch.delenv("TCC_STORAGE_PATH", raising=False)


def app_config(tmp_path, content=None):
    config = tmp_path / "App" / "Data" / "settings.json"
    config.parent.mkdir(parents=True)
    if content is not None:
        config.write_text(json.dumps(content) if not isinstance(content, str) else content, encoding="utf-8")
    return SettingsService(config, tmp_path / "App" / "Library"), config


def test_read_only_app_refuses_to_pretend_root_was_saved(tmp_path):
    service, config = app_config(tmp_path, {"library_root": r"\\SERVIDOR\BibliotecaTCC\Library", "viewer_cache_size": 4})
    before = config.read_bytes()
    with mock.patch.object(SettingsService, "can_write", return_value=False):
        with pytest.raises(DeploymentConfigReadOnly, match="NÃO foi alterado"):
            service.save_library_root(str(tmp_path / "Outra"))
    assert config.read_bytes() == before and not list(config.parent.glob("*.lock"))


def test_saving_root_preserves_legacy_keys(tmp_path):
    service, config = app_config(tmp_path, {"library_root": "Library", "viewer_cache_size": 4, "capture_protection_enabled": False, "extra": 1})
    service.save_library_root(r"\\SERVIDOR\BibliotecaTCC\Library")
    raw = json.loads(config.read_text(encoding="utf-8"))
    assert raw == {"library_root": r"\\SERVIDOR\BibliotecaTCC\Library", "viewer_cache_size": 4, "capture_protection_enabled": False, "extra": 1}


def test_relative_root_ignores_current_directory(tmp_path, monkeypatch):
    service, _config = app_config(tmp_path, {"library_root": "..\\Compartilhado\\Library"})
    elsewhere = tmp_path / "atalho"; elsewhere.mkdir(); monkeypatch.chdir(elsewhere)
    loaded = service.load()
    assert Path(loaded.library_root).is_absolute() and str(tmp_path / "App") in loaded.library_root
    assert loaded.library_root_source == "App/Data/settings.json"


def test_environment_override_is_reported(tmp_path, monkeypatch):
    service, _config = app_config(tmp_path, {"library_root": "Library"})
    monkeypatch.setenv("TCC_LIBRARY_ROOT", str(tmp_path / "Env"))
    loaded = service.load()
    assert loaded.library_root == str(tmp_path / "Env") and loaded.environment_override == "TCC_LIBRARY_ROOT"
    monkeypatch.delenv("TCC_LIBRARY_ROOT"); monkeypatch.setenv("TCC_STORAGE_PATH", str(tmp_path / "Old" / "TCCs"))
    loaded = service.load()
    assert loaded.library_root == str(tmp_path / "Old") and loaded.library_root_source == "TCC_STORAGE_PATH"


def test_invalid_values_never_disable_capture_or_move_the_root(tmp_path):
    service, _config = app_config(tmp_path, {"library_root": r"\\SERVIDOR\BibliotecaTCC\Library", "viewer_cache_size": "abc", "capture_protection_enabled": "false"})
    loaded = service.load()
    assert loaded.library_root == r"\\SERVIDOR\BibliotecaTCC\Library"
    assert loaded.viewer_cache_size == 3 and loaded.capture_protection_enabled is True and service.last_load_warning


def test_unreachable_deployment_config_is_an_error_not_a_default(tmp_path):
    service, _config = app_config(tmp_path)
    with mock.patch("src.services.settings_service.strict_exists", side_effect=OSError(53, "rede")):
        with pytest.raises(RuntimeError, match="configuração de implantação"):
            service.load()


def test_shared_preferences_override_legacy_and_require_admin(tmp_path):
    data = tmp_path / "Library" / "Dados"; data.mkdir(parents=True)
    settings = AppSettings(str(tmp_path / "Library"), 5, True)
    shared, logger = SharedSettingsService(data, Mock()), None
    with pytest.raises(PermissionError): shared.save(AppSettings("", 2, False), SimpleNamespace(role="STUDENT"))
    assert not shared.path.exists()
    shared.save(AppSettings("", 2, False), ADMIN)
    shared.apply(settings)
    assert (settings.viewer_cache_size, settings.capture_protection_enabled, settings.preferences_source) == (2, False, "Dados/app_settings.json")
    shared.logger.event.assert_called_once()


def test_invalid_shared_preferences_keep_local_values(tmp_path):
    data = tmp_path / "Dados"; data.mkdir()
    (data / SharedSettingsService.FILE_NAME).write_text("{x", encoding="utf-8")
    settings = AppSettings("x", 4, True)
    shared = SharedSettingsService(data); shared.apply(settings)
    assert settings.viewer_cache_size == 4 and settings.capture_protection_enabled and shared.last_warning
    (data / SharedSettingsService.FILE_NAME).write_text(json.dumps({"capture_protection_enabled": 0}), encoding="utf-8")
    shared.apply(settings)
    assert settings.capture_protection_enabled is True and shared.last_warning


def test_shared_save_without_permission_reports_clearly(tmp_path):
    data = tmp_path / "Dados"; data.mkdir()
    shared = SharedSettingsService(data)
    import src.storage.shared_file as module
    with mock.patch.object(module.os, "open", side_effect=PermissionError("negado")):
        with pytest.raises((PermissionError, TimeoutError)):
            shared.save(AppSettings("", 3, True), ADMIN)
    assert not shared.path.exists()


def test_diagnostics_are_local_sanitized_and_size_limited(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(diagnostics, "_configured", {"path": None})
    import logging
    logging.getLogger(diagnostics._LOGGER_NAME).handlers.clear()
    try:
        raise PermissionError(f"acesso negado em {Path.home()}\\segredo senha=abc123 token=xyz")
    except PermissionError as error:
        report = diagnostics.record("pasta_raiz", error)
    log = Path(diagnostics.log_path())
    assert log.is_relative_to(tmp_path / "local") and log.exists()
    text = log.read_text(encoding="utf-8")
    for secret in ("abc123", "xyz", str(Path.home())):
        assert secret not in text and secret not in report
    assert "pasta_raiz" in text and "%USERPROFILE%" in text and "Registro técnico local" in report
    handler = logging.getLogger(diagnostics._LOGGER_NAME).handlers[0]
    assert handler.maxBytes == 256 * 1024 and handler.backupCount == 3
    logging.getLogger(diagnostics._LOGGER_NAME).handlers.clear()


# ----------------------------------------------------------- session regressions
@pytest.fixture
def window(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    import src.ui.main_window as module
    from src.models.tcc import Tcc
    from src.services.authentication import SessionContext
    from src.models.user import User
    from src.services.log_service import LogService
    from src.services.tcc_service import TccService
    from src.services.user_repository import UserRepository
    app = QApplication.instance() or QApplication([])
    session = SessionContext.for_user(User("a", "admin", "Equipe", "", "ADMIN"))
    created = []
    class NoLogin:
        def __init__(self, *_args, **_kwargs): created.append(True)
    monkeypatch.setattr(module, "LoginDialog", NoLogin)
    rows = [Tcc(id="1", titulo="Trabalho", autores=["Ana"], curso="ADS", ano="2025")]
    storage = Mock(); storage.list_tccs.return_value = rows; storage.refresh.return_value = rows; storage.last_scan_incomplete = False
    logger = LogService(tmp_path / "Logs", session)
    service = TccService(storage, logger)
    settings = AppSettings(str(tmp_path / "Library"))
    users = UserRepository(tmp_path / "Library" / "Contas" / "users.json")
    win = module.MainWindow(service, logger, session, settings, SettingsService(tmp_path / "s.json", tmp_path), users)
    yield app, module, win, created
    win.close(); app.processEvents()


def test_navigation_and_admin_screens_never_ask_for_login_again(window, monkeypatch):
    app, module, win, created = window
    monkeypatch.setattr(module.AdminConsole, "exec", lambda self: 0)
    monkeypatch.setattr(module.DetailsDialog, "exec", lambda self: 0)
    win.show(); app.processEvents()
    win.query.setText("trab"); win.refresh(); win.clear()
    win.admin(); win.show_logs(); win.details(win.service.list()[0])
    win.refresh_catalog()
    from PySide6.QtTest import QTest
    for _ in range(100):
        if not win._catalog_refresh_running: break
        app.processEvents(); QTest.qWait(10)
    assert created == []
