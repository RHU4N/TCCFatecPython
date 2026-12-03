import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton, QApplication, QComboBox, QDialog

from src.models.tcc import Tcc
from src.services.authentication import LocalAuthenticationProvider, SessionContext
from src.services.log_service import LogService
from src.services.settings_service import SettingsService, AppSettings
from src.services.tcc_service import TccService
from src.services.user_repository import UserRepository
from src.storage.local_storage import LocalFolderStorage
from src.ui.admin_console import AdminConsole
from src.ui.login_dialog import LoginDialog
from src.ui.main_window import MainWindow


def wait_for(app, predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.processEvents(); QTest.qWait(10)
    assert predicate(), "A operação assíncrona não terminou no prazo"


def test_settings_load_never_writes_and_is_independent_from_cwd(tmp_path, monkeypatch):
    app_root = tmp_path / "App"; path = app_root / "Data" / "settings.json"
    path.parent.mkdir(parents=True); path.write_text('{"library_root":"../Library"}', encoding="utf-8")
    outside = tmp_path / "shortcut-cwd"; outside.mkdir(); monkeypatch.chdir(outside)
    original_open = Path.open
    def readonly(self, mode="r", *args, **kwargs):
        if self == path and any(flag in mode for flag in "wax+"):
            raise PermissionError("Settings somente leitura")
        return original_open(self, mode, *args, **kwargs)
    monkeypatch.setattr(Path, "open", readonly)
    settings = SettingsService(path, app_root / "Library").load()
    assert Path(settings.library_root).resolve() == tmp_path / "Library"
    assert json.loads(path.read_text(encoding="utf-8"))["library_root"] == "../Library"


def test_windows_utf8_bom_configuration_is_accepted(tmp_path):
    path = tmp_path / "Data" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"library_root": str(tmp_path / "Library")}), encoding="utf-8-sig")
    service = SettingsService(path, tmp_path / "WrongDefault")
    assert service.load().library_root == str(tmp_path / "Library")
    assert not service.last_load_warning


@pytest.fixture
def ui_catalog(tmp_path):
    app = QApplication.instance() or QApplication([])
    root = tmp_path / "Library"
    paths = AppSettings(str(root)).paths; paths.ensure_structure()
    users = UserRepository(paths.users_path, paths.courses_path)
    admin = users.bootstrap_admin(email="admin@biblioteca.local", password="senha-segura-1")
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path)
    storage.add_course("Gestão Empresarial")
    session = SessionContext.for_user(admin)
    logger = LogService(paths.logs_root, session)
    service = TccService(storage, logger)
    service._items = [Tcc(id="1", titulo="Sistema de organização do acervo acadêmico", autores=["Ana Silva"], curso="Gestão Empresarial", ano="2025")]
    return app, service, logger, users, AppSettings(str(root)), SettingsService(tmp_path / "Data" / "settings.json", root)


@pytest.mark.parametrize("pixels", [(1920, 1080), (1366, 768), (1280, 720), (1024, 768)])
@pytest.mark.parametrize("scale", [1, 1.25, 1.5])
def test_catalog_layout_fits_logical_viewport(ui_catalog, pixels, scale):
    app, service, logger, users, settings, settings_service = ui_catalog
    window = MainWindow(service, logger, logger.session)
    width, height = int(pixels[0] / scale), int(pixels[1] / scale)
    window.resize(width, height); window.show(); app.processEvents()
    QTest.qWait(30); app.processEvents()
    assert window.width() <= width and window.height() <= height
    for button in (window.logout_button, window.update_catalog_button):
        bounds = button.rect(); bounds.moveTopLeft(button.mapTo(window, bounds.topLeft()))
        assert window.rect().contains(bounds)
    for combo in window.combos.values():
        assert combo.insertPolicy() == QComboBox.InsertPolicy.NoInsert or not combo.isEditable()
        assert combo.width() > 80
    item, card = window.card_by_item[0]
    assert card.width() <= window.list.viewport().width()
    assert card.rect().contains(card.consult_button.geometry())
    if height < 620:
        assert not window.filter_toggle.isChecked()
        window.filter_toggle.click(); app.processEvents()
        assert window.filter_section.isVisible()
    window.close(); app.processEvents()


def test_login_registration_automatically_creates_session(ui_catalog):
    app, service, logger, users, settings, settings_service = ui_catalog
    dialog = LoginDialog(LocalAuthenticationProvider(users), users, lambda session: LogService(settings.paths.logs_root, session))
    dialog.show(); wait_for(app, lambda: not dialog._busy)
    assert dialog.mode == "student"
    dialog.register_button.click(); wait_for(app, lambda: not dialog._busy)
    dialog.ra.setText("123"); dialog.name.setText("Ana Silva"); dialog.email.setText("ana@aluno.cps.sp.gov.br")
    assert not hasattr(dialog, "course")
    dialog.password.setText("senha-local-1"); dialog.confirm.setText("senha-local-1")
    dialog.submit_button.click(); wait_for(app, lambda: dialog.session is not None)
    assert dialog.result() == QDialog.Accepted and dialog.session.role == "STUDENT"
    assert dialog.session.ra == "123"
    dialog.close(); app.processEvents()


def test_admin_console_has_functional_sections_and_readonly_tables(ui_catalog):
    app, service, logger, users, settings, settings_service = ui_catalog
    dialog = AdminConsole(service, logger, users, settings, settings_service)
    dialog.resize(680, 500); dialog.show()
    wait_for(app, lambda: not dialog._tasks)
    assert dialog.tabs.count() == 7 and dialog.tabs.tabText(5) == "Lixeira" and dialog.tabs.tabText(6) == "Cursos"
    assert not any("Excluir" in button.text() for button in dialog.findChildren(QPushButton))
    wait_for(app, lambda: not dialog._tasks)
    assert dialog.catalog_tab.table.model.rowCount() == 1
    assert dialog.users_tab.table.model.rowCount() == 1
    assert dialog.logs_tab.table.model.columnCount() == 7
    dialog.close(); app.processEvents()
    student_log = LogService(settings.paths.logs_root, SimpleNamespace(role="STUDENT"))
    with pytest.raises(PermissionError):
        AdminConsole(service, student_log, users, settings, settings_service)


def test_logout_keeps_event_loop_alive_for_replacement_window(ui_catalog, monkeypatch):
    import src.ui.main_window as module
    app, service, logger, users, settings, settings_service = ui_catalog
    app.setQuitOnLastWindowClosed(True)
    class AcceptedLogin(QDialog):
        def __init__(self, *_args):
            super().__init__()
            self.session = logger.session
            QTimer.singleShot(10, self.accept)
    monkeypatch.setattr(module, "LoginDialog", AcceptedLogin)
    window = MainWindow(service, logger, logger.session, settings, settings_service, users)
    window.show(); app.processEvents()
    state = []
    timer = QTimer(); timer.setSingleShot(True)
    timer.timeout.connect(lambda: (state.append("alive"), app.quit()))
    timer.start(250)
    QTimer.singleShot(0, window.logout)
    app.exec()
    timer.stop()
    replacement = getattr(app, "_biblioteca_current_window", None)
    # P2-13: the old window no longer keeps a chain reference to its successor.
    assert not hasattr(window, "_replacement_window")
    if replacement: replacement.close()
    app._biblioteca_current_window = None
    app.processEvents()
    assert state == ["alive"] and replacement is not None and replacement is not window


def test_details_metadata_save_runs_outside_ui_thread(ui_catalog, monkeypatch):
    import threading
    import src.ui.main_window as module
    from PySide6.QtWidgets import QMessageBox
    app, service, logger, users, settings, settings_service = ui_catalog
    threads = []
    def update(tcc):
        threads.append(threading.current_thread())
        return tcc
    monkeypatch.setattr(service.storage, "update_tcc", update)
    class Editor:
        def __init__(self, *_args, **_kwargs): pass
        def exec(self): return True
        def values(self): return {"titulo": "Título revisado"}
        def mark_reviewed(self): return False
    monkeypatch.setattr(module, "MetadataDialog", Editor)
    monkeypatch.setattr(QMessageBox, "information", lambda *_args: None)
    window = MainWindow(service, logger, logger.session)
    window.edit(service.list()[0], None)
    wait_for(app, lambda: not window._metadata_update_running)
    assert threads and threads[0] is not threading.main_thread()
    assert service.list()[0].titulo == "Título revisado"
    window.close(); app.processEvents()


def test_initial_admin_through_login_dialog(tmp_path):
    app = QApplication.instance() or QApplication([])
    users = UserRepository(tmp_path / "Contas" / "users.json")
    dialog = LoginDialog(LocalAuthenticationProvider(users), users, lambda session: LogService(tmp_path / "Logs", session))
    dialog.show(); wait_for(app, lambda: not dialog._busy)
    assert dialog.mode == "bootstrap"
    dialog.email.setText("admin@biblioteca.local"); dialog.password.setText("senha-admin-1")
    dialog.submit_button.click(); wait_for(app, lambda: not dialog._busy and dialog.mode == "bootstrap_key")
    assert dialog.recovery_key_value
    dialog.submit_button.click(); wait_for(app, lambda: dialog.session is not None)
    assert dialog.session.role == "ADMIN" and users.admins_path.is_file()
    assert not users.path.exists()
    dialog.close(); app.processEvents()


@pytest.mark.parametrize("administrative", [False, True])
def test_administrative_login_ui_enforces_store_origin(ui_catalog, administrative):
    app, service, logger, users, settings, settings_service = ui_catalog
    user = users.register_student("123.456.789", "Ana Silva", "ana@aluno.cps.sp.gov.br", "Gestão Empresarial", "senha-aluno-1", "senha-aluno-1")
    dialog = LoginDialog(LocalAuthenticationProvider(users), users, lambda session: LogService(settings.paths.logs_root, session))
    dialog.show(); wait_for(app, lambda: not dialog._busy)
    dialog.set_mode("admin")
    dialog.email.setText("admin@biblioteca.local" if administrative else user.email_institucional)
    dialog.password.setText("senha-segura-1" if administrative else "senha-aluno-1")
    dialog.submit_button.click(); wait_for(app, lambda: not dialog._busy)
    if administrative:
        assert dialog.session.role == "ADMIN" and dialog.result() == QDialog.Accepted
    else:
        assert dialog.session is None and "não autorizado" in dialog.error.text()
    dialog.close(); app.processEvents()
