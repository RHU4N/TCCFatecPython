"""Etapas 03/04 — sessions, recovery/password dialogs and administrative screens (offscreen)."""
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QWidget  # noqa: E402

from src.models.tcc import Tcc  # noqa: E402
from src.models.user import User  # noqa: E402
from src.services.authentication import LocalAuthenticationProvider, SessionContext  # noqa: E402
from src.services.hash_service import compute_sha256  # noqa: E402
from src.services.log_service import LogService  # noqa: E402
from src.services.login_throttle import LoginThrottle  # noqa: E402
from src.services.password_recovery import PasswordRecovery  # noqa: E402
from src.services.settings_service import AppSettings, SettingsService  # noqa: E402
from src.services.tcc_service import TccService  # noqa: E402
from src.services.user_repository import UserRepository  # noqa: E402
from src.storage.local_storage import LocalFolderStorage  # noqa: E402
from src.ui.admin_table import AdminTable, ChoiceFilter, Column  # noqa: E402
from src.ui.inactivity import InactivityMonitor  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait(app, predicate, seconds=15):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        app.processEvents(); QTest.qWait(10)
    assert predicate()


class Clock:
    def __init__(self): self.now = 100.0
    def __call__(self): return self.now


@pytest.fixture
def library(tmp_path, app):
    settings = AppSettings(str(tmp_path / "Library"), 3, True, 20)
    paths = settings.paths; paths.ensure_structure()
    users = UserRepository(paths.users_path, paths.courses_path)
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    storage.add_course("Análise e Desenvolvimento de Sistemas"); storage.add_course("Gestão Empresarial")
    admin = users.bootstrap_admin("biblioteca", "Equipe da biblioteca", "senha-admin-1", "equipe@cps.sp.gov.br")
    session = SessionContext.for_user(admin)
    logger = LogService(paths.logs_root, session)
    service = TccService(storage, logger)
    for index in range(3):
        pdf = tmp_path / f"s{index}.pdf"; document = pymupdf.open(); document.new_page().insert_text((72, 72), f"Doc {index}"); document.save(pdf); document.close()
        service.add(pdf, selected_course="Gestão Empresarial", titulo=f"Trabalho {index}", autores=["Ana Silva"], ano="2024")
    return SimpleNamespace(settings=settings, paths=paths, users=users, storage=storage, service=service, session=session, logger=logger,
                           settings_service=SettingsService(tmp_path / "App" / "Data" / "settings.json", paths.library_root))


# ------------------------------------------------------------------- table
def test_admin_table_paginates_sorts_and_keeps_identity(app):
    records = [SimpleNamespace(id=str(index), nome=f"Pessoa {index:04d}", curso="ADS" if index % 2 else "GE") for index in range(1234)]
    table = AdminTable([Column("Nome", lambda r: r.nome, width=-1), Column("Curso", lambda r: r.curso)], text=lambda r: r.nome,
                       filters=[ChoiceFilter("curso", "Curso", lambda r: r.curso)])
    table.resize(800, 600); table.show(); table.set_records(records)
    assert table.model.rowCount() == 50 and table.count_label.text() == "Exibindo 1–50 de 1.234 registros"
    table.next_button.click()
    assert table.count_label.text() == "Exibindo 51–100 de 1.234 registros"
    table.view.selectRow(3)
    chosen = table.selected()
    table._sort_by(0); table._sort_by(0)  # descending: the visual row now holds another record
    assert table.selected() is None or table.selected().id == chosen.id
    table.select_key(chosen.id) or table.set_choice("curso", chosen.curso)
    table.search.setText(chosen.nome); table.apply()
    assert [r.id for r in table.visible_records()] == [chosen.id]
    table.view.selectRow(0); assert table.selected().id == chosen.id
    table.clear_filters(); assert len(table.filtered) == 1234
    table.set_choice("curso", "ADS"); assert len(table.filtered) == 617
    table.search.setText("nada que exista"); table.apply()
    assert table.model.rowCount() == 0 and not table.empty.isHidden()
    table.page_size_box.setCurrentIndex(table.page_size_box.findData(100)); table.clear_filters()
    assert table.model.rowCount() == 100


def test_admin_table_handles_ten_thousand_records_quickly(app):
    records = [SimpleNamespace(id=str(index), titulo=f"Trabalho acadêmico {index}", curso=("ADS", "GE", "DSM")[index % 3]) for index in range(10_000)]
    table = AdminTable([Column("Título", lambda r: r.titulo, width=-1), Column("Curso", lambda r: r.curso)], text=lambda r: r.titulo,
                       filters=[ChoiceFilter("curso", "Curso", lambda r: r.curso)])
    started = time.perf_counter(); table.set_records(records); load = time.perf_counter() - started
    table.search.setText("9999"); started = time.perf_counter(); table.apply(); search = time.perf_counter() - started
    assert table.model.rowCount() == 1 and load < 1.5 and search < .5


# --------------------------------------------------------------- sessions
def test_inactivity_monitor_warns_resumes_and_expires(app):
    clock = Clock(); monitor = InactivityMonitor(1, clock=clock)
    events = []
    monitor.warning.connect(lambda seconds: events.append(("warning", seconds)))
    monitor.resumed.connect(lambda: events.append("resumed")); monitor.expired.connect(lambda: events.append("expired"))
    clock.now += 20; monitor.check(); assert events == []
    clock.now += 15; monitor.check(); assert events == [("warning", 25)]
    monitor.touch(); assert events[-1] == "resumed"
    clock.now += 59; monitor.check(); clock.now += 2; monitor.check()
    assert events[-1] == "expired" and monitor.finished
    disabled = InactivityMonitor(0, clock=clock); clock.now += 10_000; disabled.check()
    assert not disabled.enabled and not disabled.finished


def make_window(library, monkeypatch, logins):
    import src.ui.main_window as module
    class FakeLogin(QDialog):
        def __init__(self, *_args, **_kwargs):
            super().__init__(); logins.append(self); self.session, self.notice = None, ""
        def show_notice(self, text): self.notice = text
        def exec(self): return 0
    monkeypatch.setattr(module, "LoginDialog", FakeLogin)
    window = module.MainWindow(library.service, library.logger, library.session, library.settings, library.settings_service, library.users)
    window.show()
    return module, window


def events(library):
    return [row["eventType"] for row in library.logger.read()]


def test_logout_closes_nested_dialogs_and_logs_once(library, monkeypatch, app):
    logins = []
    module, window = make_window(library, monkeypatch, logins)
    from src.ui.admin_console import AdminConsole
    console = AdminConsole(library.service, library.logger, library.users, library.settings, library.settings_service, window)
    console.show(); wait(app, lambda: not console._tasks)
    nested = QDialog(console.catalog_tab); nested.show()
    window.logout()
    app.processEvents()
    assert not console.isVisible() and not nested.isVisible() and window.session is None and window.list.count() == 0
    assert events(library).count("LOGOUT") == 1 and "APP_CLOSED" not in events(library) and len(logins) == 1


def test_closing_the_window_logs_app_closed_once(library, monkeypatch, app):
    module, window = make_window(library, monkeypatch, [])
    window.close(); window.close(); app.processEvents()
    assert events(library).count("APP_CLOSED") == 1
    row = [row for row in library.logger.read() if row["eventType"] == "APP_CLOSED"][0]
    assert row["computerName"] and row["durationSeconds"] is not None


def test_unreachable_log_share_does_not_block_closing(library, monkeypatch, app):
    module, window = make_window(library, monkeypatch, [])
    slow = Mock(); slow.event.side_effect = lambda *args, **kwargs: time.sleep(10)
    window.logger = slow
    started = time.monotonic(); window.close(); elapsed = time.monotonic() - started
    assert elapsed < 4 and not window.isVisible()


def test_inactivity_expiry_hides_documents_and_requires_new_login(library, monkeypatch, app):
    logins = []
    module, window = make_window(library, monkeypatch, logins)
    viewer_like = QDialog(window); viewer_like.show()
    closed = []
    viewer_like.finished.connect(lambda _code: closed.append(True))
    window._inactivity_warning(30)
    assert window._inactivity_box is not None and window._inactivity_box.isVisible()
    window.inactivity.expired.emit()
    assert closed == [True]  # the document is hidden immediately, before the login appears
    app.processEvents(); QTest.qWait(30); app.processEvents()
    assert "SESSION_EXPIRED" in events(library) and "LOGOUT" not in events(library)
    assert logins and "inatividade" in logins[0].notice


def test_navigation_keeps_the_same_session(library, monkeypatch, app):
    logins = []
    module, window = make_window(library, monkeypatch, logins)
    monkeypatch.setattr(module.AdminConsole, "exec", lambda self: 0)
    monkeypatch.setattr(module.DetailsDialog, "exec", lambda self: 0)
    session_id = window.session.session_id
    window.query.setText("Trabalho"); window.refresh(); window.details(library.service.list()[0]); window.admin(); window.show_logs()
    assert logins == [] and window.session.session_id == session_id


# ------------------------------------------------------- password dialogs
def test_forced_change_blocks_catalog_until_new_password(library, app, monkeypatch):
    student = library.users.register_student("1001", "Ana Maria Silva", "ana@aluno.cps.sp.gov.br", "Gestão Empresarial", "senha-aluno-1", "senha-aluno-1")
    library.users.reset_password(student, "temporaria-1", temporary=True)
    from src.ui.login_dialog import LoginDialog
    import src.ui.password_dialogs as dialogs
    dialog = LoginDialog(LocalAuthenticationProvider(library.users, LoginThrottle()), library.users, lambda s: LogService(library.paths.logs_root, s))
    wait(app, lambda: not dialog._busy)
    monkeypatch.setattr(dialogs.ChangePasswordDialog, "exec", lambda self: 0)  # user cancels the change
    dialog.ra.setText("1001"); dialog.password.setText("temporaria-1"); dialog.submit(); wait(app, lambda: not dialog._busy)
    assert dialog.session is None and "obrigatória" in dialog.error.text()
    def accept_change(self):
        self.new.setText("definitiva-2"); self.confirm.setText("definitiva-2"); self.submit()
        wait(app, lambda: not self._busy)
        return self.result()
    monkeypatch.setattr(dialogs.ChangePasswordDialog, "exec", accept_change)
    dialog.ra.setText("1001"); dialog.password.setText("temporaria-1"); dialog.submit(); wait(app, lambda: not dialog._busy)
    assert dialog.session is not None and not dialog.session.must_change_password
    assert LocalAuthenticationProvider(library.users).authenticate("1001", "definitiva-2")
    dialog.close()


def test_recovery_dialog_redeems_code_once(library, app):
    student = library.users.register_student("1002", "Bruno Costa Lima", "bruno@aluno.cps.sp.gov.br", "Gestão Empresarial", "senha-aluno-1", "senha-aluno-1")
    recovery = PasswordRecovery(library.users, library.logger)
    code, _ = recovery.issue(student.id, library.session)
    from src.ui.password_dialogs import RecoveryDialog
    dialog = RecoveryDialog(recovery)
    dialog.identifier.setText("1002"); dialog.code.setText(code); dialog.new.setText("nova-senha-2"); dialog.confirm.setText("nova-senha-2")
    dialog.submit(); wait(app, lambda: not dialog._busy)
    assert dialog.completed and dialog.code.text() == ""
    second = RecoveryDialog(recovery)
    second.identifier.setText("1002"); second.code.setText(code); second.new.setText("outra-senha-3"); second.confirm.setText("outra-senha-3")
    second.submit(); wait(app, lambda: not second._busy)
    assert not second.completed and "Não foi possível recuperar" in second.error.text()
    assert all(code not in json.dumps(row) and code.replace("-", "") not in json.dumps(row) for row in library.logger.read())


def test_change_my_password_from_catalog(library, monkeypatch, app):
    module, window = make_window(library, monkeypatch, [])
    import src.ui.password_dialogs as dialogs
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: None)
    def fill(self):
        self.current.setText("senha-admin-1"); self.new.setText("nova-admin-2"); self.confirm.setText("nova-admin-2"); self.submit()
        wait(app, lambda: not self._busy); return self.result()
    monkeypatch.setattr(dialogs.ChangePasswordDialog, "exec", fill)
    window.change_password()
    assert LocalAuthenticationProvider(library.users).authenticate_admin("biblioteca", "nova-admin-2")
    assert "PASSWORD_CHANGED" in events(library)


# --------------------------------------------------------- admin screens
def console_for(library, app):
    from src.ui.admin_console import AdminConsole
    console = AdminConsole(library.service, library.logger, library.users, library.settings, library.settings_service)
    console.resize(1100, 700); console.show(); wait(app, lambda: not console._tasks)
    return console


def test_metadata_editor_uses_registered_courses_and_keeps_historical(library, app):
    from src.ui.metadata_dialog import MetadataDialog
    historical = Tcc(id="h", titulo="Antigo", curso="Curso Extinto 1998")
    dialog = MetadataDialog(historical, courses=library.service.courses())
    dialog.course.setCurrentText("curso inexistente"); assert dialog.course.findText("curso inexistente") < 0 and dialog.course.currentText() != "curso inexistente"
    assert dialog.course.currentText() == "Curso Extinto 1998 (não cadastrado)" and dialog.values()["curso"] == "Curso Extinto 1998"
    names = [dialog.course.itemText(index) for index in range(dialog.course.count())]
    assert "Gestão Empresarial" in names and "Análise e Desenvolvimento de Sistemas" in names
    catalog = library.storage.course_catalog
    course = catalog.resolve("Gestão Empresarial")
    catalog.update(course["id"], library.session, name="Gestão Empresarial e Negócios")
    library.service.relabel_courses()
    tcc = library.service.list()[0]
    editor = MetadataDialog(tcc, courses=library.service.courses())
    assert editor.course.currentText() == "Gestão Empresarial e Negócios" and editor.values()["curso"] == "Gestão Empresarial"


def test_console_edit_trash_restore_and_reprocess_preserve_bytes(library, app, monkeypatch):
    console = console_for(library, app)
    tab = console.catalog_tab
    tcc = library.service.list()[0]
    source = library.storage.get_document_source(tcc); digest = compute_sha256(source)
    import src.ui.admin_catalog as module
    from PySide6.QtWidgets import QMessageBox
    class Editor:
        def __init__(self, *_args, **_kwargs): pass
        def exec(self): return True
        def values(self): return {"titulo": "Título revisado", "curso": tcc.curso}
        def mark_reviewed(self): return False
    monkeypatch.setattr(module, "MetadataDialog", Editor)
    tab.table.set_records(library.service.list()); tab.table.select_key(tcc.id)
    tab.edit(); wait(app, lambda: not console._tasks)
    assert tcc.titulo == "Título revisado" and compute_sha256(library.storage.get_document_source(tcc)) == digest
    monkeypatch.setattr(module, "plain_text_prompt", lambda *args: ("motivo sintético", True))
    tab.table.select_key(tcc.id); tab.trash(); wait(app, lambda: not console._tasks)
    assert not any(item.id == tcc.id for item in library.service.list())
    wait(app, lambda: console.trash_tab.table.model.rowCount() == 1)
    import src.ui.admin_trash as trash_module
    monkeypatch.setattr(trash_module, "plain_question", lambda *args: QMessageBox.Yes)
    console.trash_tab.table.view.selectRow(0); console.trash_tab.restore(); wait(app, lambda: not console._tasks)
    restored = next(item for item in library.service.list() if item.id == tcc.id)
    assert compute_sha256(library.storage.get_document_source(restored)) == digest
    console.force_close()


def test_review_queue_lists_every_pending_record_and_navigates(library, app):
    for tcc in library.service.list():
        library.service.update(tcc, {"ano": ""})
    console = console_for(library, app)
    from src.ui.admin_catalog import ReviewQueueDialog
    queue = ReviewQueueDialog(console.catalog_tab)
    assert len(queue.table.filtered) == 3 and "Trabalho 1 de 3" in queue.position.text()
    assert "Ano" in queue.details.text() and "Origem dos campos" in queue.details.text()
    queue.move(1); assert "Trabalho 2 de 3" in queue.position.text()
    queue.move(1); queue.move(1); assert "Trabalho 3 de 3" in queue.position.text()
    queue.table.set_choice("faltando", "Ano"); assert len(queue.table.filtered) == 3
    queue.close(); console.force_close()


def test_users_tab_shows_labels_recovery_and_selects_by_id(library, app, monkeypatch):
    for index in range(30):
        library.users.register_student(str(2000 + index), f"Aluno Sintético {index:02d}", f"a{index}@aluno.cps.sp.gov.br",
                                       "Gestão Empresarial", "senha-aluno-1", "senha-aluno-1")
    target = library.users.find("2007")
    PasswordRecovery(library.users).issue(target.id, library.session)
    console = console_for(library, app)
    table = console.users_tab.table
    assert table.model.rowCount() == 31
    labels = {table.model.data(table.model.index(row, 3)) for row in range(table.model.rowCount())}
    assert labels == {"Aluno", "Administrador"}
    table.filter_widgets["recuperacao"].setChecked(True); table.apply()
    assert [user.id for user in table.filtered] == [target.id]
    table.clear_filters(); table._sort_by(0); table._sort_by(0)
    table.select_key(target.id)
    assert table.selected().id == target.id
    text = " ".join(str(table.model.data(table.model.index(row, column))) for row in range(table.model.rowCount()) for column in range(8))
    assert "senha" not in text.casefold() and target.password_hash not in text
    console.force_close()


def test_courses_tab_counts_links_and_blocks_removal(library, app, monkeypatch):
    console = console_for(library, app)
    wait(app, lambda: console.courses_tab.table.model.rowCount() == 2)
    rows = {row["nome"]: row for row in console.courses_tab.table.records}
    assert rows["Gestão Empresarial"]["tccs"] == 3 and rows["Análise e Desenvolvimento de Sistemas"]["tccs"] == 0
    import src.ui.admin_courses as module
    from PySide6.QtWidgets import QMessageBox
    warned = []
    monkeypatch.setattr(module.QMessageBox, "warning", lambda *args: warned.append(args[2]))
    console.courses_tab.table.select_key(rows["Gestão Empresarial"]["id"]); console.courses_tab.remove()
    assert warned and "vínculos" in warned[0] and library.storage.course_catalog.resolve("Gestão Empresarial")
    monkeypatch.setattr(module, "plain_question", lambda *args: QMessageBox.Yes)
    console.courses_tab.table.select_key(rows["Análise e Desenvolvimento de Sistemas"]["id"]); console.courses_tab.remove()
    wait(app, lambda: not console._tasks)
    assert library.storage.course_catalog.resolve("Análise e Desenvolvimento de Sistemas") is None
    console.force_close()


@pytest.mark.parametrize("scale_width,scale_height", [(1366, 728), (1024, 728), (910, 485), (683, 485)])
def test_admin_console_fits_small_logical_screens(library, app, scale_width, scale_height):
    console = console_for(library, app)
    console.resize(max(console.minimumWidth(), scale_width), max(console.minimumHeight(), scale_height)); app.processEvents()
    for index in (0, 2, 5, 6):
        console.tabs.setCurrentIndex(index); app.processEvents()
        tab = console.tabs.currentWidget()
        table = next(widget for widget in tab.findChildren(QWidget) if widget.__class__.__name__ == "AdminTable")
        assert table.view.height() >= 90, (index, table.view.height())
    assert console.minimumWidth() <= 700 and console.minimumHeight() <= 480
    console.force_close()
