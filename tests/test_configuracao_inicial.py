"""Configuração inicial da pasta: decisão, segurança do primeiro administrador, interrupção, concorrência e interface."""
import json
import multiprocessing
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import src.main as main_module
from src.main import prepare_library
from src.services import library_setup as setup
from src.services.authentication import LocalAuthenticationProvider
from src.services.library_paths import LibraryPaths
from src.services.log_service import LogService
from src.services.settings_service import RECORD_NAME, AppSettings, SettingsService, SetupAlreadyCompleted, SetupError, SharedSettingsService
from src.services.user_repository import BootstrapBlocked, LegacyAccountsMigrationRequired, UserRepository
from src.storage.shared_file import strict_exists
from src.ui.login_dialog import LoginDialog
from src.ui.setup_dialog import LibrarySetupDialog

PASSWORD = "senha-sintetica-1"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("TCC_LIBRARY_ROOT", raising=False)
    monkeypatch.delenv("TCC_STORAGE_PATH", raising=False)


@pytest.fixture
def app(tmp_path):
    folder = tmp_path / "Aplicação central" / "App"
    folder.mkdir(parents=True)
    return SettingsService(folder / "Data" / "settings.json", folder / "Library")


def decide(service):
    return setup.startup_decision(service, service.load())


def record(service):
    return json.loads((service.path.parent / RECORD_NAME).read_text(encoding="utf-8"))


def users_of(root):
    paths = LibraryPaths(root)
    return paths, UserRepository(paths.users_path, paths.courses_path)


def create_library(root, admin=True):
    paths, users = users_of(root)
    paths.ensure_structure()
    if admin:
        users.bootstrap_admin(email="admin@example.invalid", password=PASSWORD)
    return paths, users


def prepare(service):
    settings = service.load()
    paths, users = users_of(settings.library_root)
    prepare_library(paths, users, SharedSettingsService(paths.data_root), settings, service)
    return paths, users


def tree(root):
    return sorted(path.relative_to(root).as_posix() for path in Path(root).rglob("*"))


# ---------------------------------------------------------------- decisão
def test_first_run_without_configuration_suggests_app_library_and_creates_nothing(app):
    before = tree(app.app_root)
    decision = decide(app)
    assert decision.kind == setup.SETUP and Path(decision.root) == app.app_root / "Library"
    assert tree(app.app_root) == before


def test_configuration_defined_by_ti_and_environment_are_never_asked_again(app, tmp_path, monkeypatch):
    app.path.parent.mkdir()
    app.path.write_text(json.dumps({"library_root": r"\\SERVIDOR\BibliotecaTCC\Library"}), encoding="utf-8")
    assert decide(app).kind == setup.NORMAL and app.load().library_root == r"\\SERVIDOR\BibliotecaTCC\Library"
    app.path.unlink()
    monkeypatch.setenv("TCC_LIBRARY_ROOT", str(tmp_path / "ambiente"))
    assert decide(app).kind == setup.NORMAL


def test_previous_installation_using_default_folder_keeps_opening(app):
    create_library(app.default_library_root)
    assert decide(app).kind == setup.NORMAL and not app.path.exists()
    _paths, users = prepare(app)
    assert not users.needs_bootstrap()


@pytest.mark.parametrize("content", ["{corrompido", "[]", "", "\x00\x00"])
def test_corrupted_configuration_blocks_and_is_preserved(app, content):
    app.path.parent.mkdir()
    app.path.write_text(content, encoding="utf-8")
    create_library(app.default_library_root)
    decision = decide(app)
    assert decision.kind == setup.BLOCKED and "corrompido" in decision.message
    assert app.path.read_text(encoding="utf-8") == content
    with pytest.raises(SetupError):
        setup.complete_setup(app, app.default_library_root, setup.EXISTING)
    assert app.path.read_text(encoding="utf-8") == content


def test_unreadable_configuration_or_application_folder_is_never_a_new_installation(app):
    with mock.patch("src.services.settings_service.strict_exists", side_effect=ConnectionError("rede")):
        with pytest.raises(RuntimeError):
            app.load()
    settings = app.load()
    with mock.patch("src.services.settings_service.os.scandir", side_effect=OSError(53, "rede")):
        with pytest.raises(RuntimeError, match="pasta do aplicativo"):
            setup.startup_decision(app, settings)


def test_lost_settings_after_configuration_requires_the_existing_library(app, tmp_path):
    root = tmp_path / "Dados da Biblioteca"
    setup.complete_setup(app, root, setup.NEW)
    users_of(root)[1].bootstrap_admin(email="admin@example.invalid", password=PASSWORD)
    app.mark_initialized(root)
    app.path.unlink()
    decision = decide(app)
    assert decision.kind == setup.RECOVER and Path(decision.root) == root
    with pytest.raises(SetupError, match="biblioteca existente"):
        setup.complete_setup(app, tmp_path / "Outra", setup.NEW, require_existing=True)
    assert not app.path.exists() and not (tmp_path / "Outra").exists()
    setup.complete_setup(app, root, setup.EXISTING, require_existing=True)
    assert app.load().library_root == str(root) and decide(app).kind == setup.NORMAL


def test_unreadable_installation_record_counts_as_already_configured(app):
    app.path.parent.mkdir()
    (app.path.parent / RECORD_NAME).write_text("{x", encoding="utf-8")
    assert decide(app).kind == setup.RECOVER
    with pytest.raises(SetupError):
        setup.complete_setup(app, app.default_library_root, setup.NEW, require_existing=True)


# -------------------------------------------------- classificação do destino
def test_destination_classification(tmp_path):
    state = lambda path: setup.inspect_library(path).state
    assert state(tmp_path / "nova") == setup.NEW
    (tmp_path / "vazia").mkdir()
    assert state(tmp_path / "vazia") == setup.NEW
    create_library(tmp_path / "preparada", admin=False)
    (tmp_path / "preparada" / "Entrada" / "a.txt").write_text("x")
    assert state(tmp_path / "preparada") == setup.PARTIAL
    create_library(tmp_path / "existente")
    assert state(tmp_path / "existente") == setup.EXISTING
    (tmp_path / "ocupada").mkdir()
    (tmp_path / "ocupada" / "planilha.xlsx").write_text("x")
    assert state(tmp_path / "ocupada") == setup.OCCUPIED
    (tmp_path / "arquivo").write_text("x")
    assert state(tmp_path / "arquivo") == setup.INVALID
    legacy, _users = create_library(tmp_path / "legada", admin=False)
    legacy.users_path.write_text(json.dumps([{"id": "1", "ra": "admin", "nome": "A", "role": "ADMIN"}]), encoding="utf-8")
    assert state(tmp_path / "legada") == setup.LEGACY


@pytest.mark.parametrize("evidence", ["TCCs/ADS/x/metadata.json", "TCCs/solto.pdf", "Lixeira/x/metadata.json", "Logs/2026-01-01/PC_x.jsonl",
                                      "Dados/operacoes/op.json", "Dados/lotes/l/lote.json", "Contas/installation.json",
                                      "Contas/admin_recovery.json", "Contas/recovery.json"])
def test_library_remains_never_allow_another_first_admin(app, tmp_path, evidence):
    root = tmp_path / "Library"
    create_library(root, admin=False)
    (root / evidence).parent.mkdir(parents=True, exist_ok=True)
    (root / evidence).write_text("{}", encoding="utf-8")
    assert setup.inspect_library(root).state == setup.INCONSISTENT
    with pytest.raises(SetupError):
        setup.complete_setup(app, root, setup.PARTIAL)
    assert not app.path.exists()
    # O mesmo vale para um endereço definido pela TI.
    app.path.parent.mkdir(exist_ok=True)
    app.path.write_text(json.dumps({"library_root": str(root)}), encoding="utf-8")
    with pytest.raises(BootstrapBlocked):
        prepare(app)
    assert not (root / "Contas" / "admins.json").exists()


def test_student_accounts_without_admins_and_corrupted_admins_are_inconsistent(tmp_path):
    paths, users = create_library(tmp_path / "a")
    paths.admins_path.write_text("{x", encoding="utf-8")
    assert setup.inspect_library(tmp_path / "a").state == setup.INCONSISTENT
    paths, users = create_library(tmp_path / "b", admin=False)
    paths.students_path.parent.mkdir()
    paths.students_path.write_text(json.dumps([{"id": "1", "ra": "123", "nome": "Aluno Exemplo"}]), encoding="utf-8")
    assert setup.inspect_library(tmp_path / "b").state == setup.INCONSISTENT


def test_unreachable_network_and_permission_are_not_absence(tmp_path):
    with mock.patch("src.services.library_setup.strict_exists", side_effect=ConnectionError("rede")):
        assert setup.inspect_library(tmp_path / "x").state == setup.UNAVAILABLE
    with mock.patch("src.services.library_setup.strict_exists", side_effect=PermissionError("negado")):
        assert setup.inspect_library(tmp_path / "x").state == setup.UNAVAILABLE
    create_library(tmp_path / "lib")
    with mock.patch("src.services.user_repository.read_shared_text", side_effect=PermissionError("negado")):
        assert setup.inspect_library(tmp_path / "lib").state == setup.INCONSISTENT
    with mock.patch("src.services.library_setup.os.scandir", side_effect=OSError(59, "rede")):
        assert setup.inspect_library(tmp_path / "lib").state == setup.UNAVAILABLE


@pytest.mark.skipif(os.name != "nt", reason="UNC do Windows")
def test_real_unreachable_unc_and_missing_drive(app):
    share = Path(r"\\127.0.0.1\compartilhamento-inexistente-fatec\Library")
    assert setup.inspect_library(share).state == setup.UNAVAILABLE
    with pytest.raises(OSError):
        strict_exists(share)
    letter = next(drive for drive in "ZYXWVUTSRQ" if not os.path.exists(f"{drive}:\\"))
    assert setup.inspect_library(Path(f"{letter}:\\Biblioteca\\Library")).state == setup.UNAVAILABLE


def test_typed_path_rules(app):
    for value in ("", "   ", "Library", r"C:Library", app.app_root, app.app_root / "_internal" / "x", app.app_root / "Data", Path(app.app_root.anchor)):
        with pytest.raises(SetupError):
            setup.normalize_root(str(value), app.app_root)
    assert setup.normalize_root(f'"{app.app_root / "Library"}"', app.app_root) == app.app_root / "Library"
    assert setup.normalize_root(r"\\SERVIDOR\Biblioteca TCC\Coleção", app.app_root) == Path(r"\\SERVIDOR\Biblioteca TCC\Coleção")
    with mock.patch("src.services.library_setup.is_remote", side_effect=lambda path: str(path).startswith(("Z:", "\\\\"))):
        assert "unidade de rede" in setup.location_advice(r"Z:\Library", r"\\SERVIDOR\App")
        assert "ATENÇÃO" in setup.location_advice(r"C:\Library", r"\\SERVIDOR\App")
        assert setup.location_advice(r"\\SERVIDOR\Library", r"\\SERVIDOR\App") == ""


# --------------------------------------------------------------- conclusão
def test_default_folder_is_stored_relative_and_survives_restart(app):
    setup.complete_setup(app, app.default_library_root, setup.NEW)
    assert json.loads(app.path.read_text(encoding="utf-8")) == {"library_root": "Library"}
    paths, users = prepare(app)
    expected = {"Entrada", "TCCs", "Lixeira", "Logs", "Contas", "Dados"}
    assert {path.name for path in paths.library_root.iterdir()} == expected and paths.students_path.parent.is_dir()
    assert users.needs_bootstrap() and decide(app).kind == setup.NORMAL
    users.bootstrap_admin(email="admin@example.invalid", password=PASSWORD)
    app.mark_initialized(app.load().library_root)
    again = SettingsService(app.path, app.default_library_root)
    assert decide(again).kind == setup.NORMAL and not prepare(again)[1].needs_bootstrap()


def test_path_with_spaces_and_accents(app, tmp_path):
    root = tmp_path / "Biblioteca São Cotia" / "Acervo acadêmico"
    setup.complete_setup(app, root, setup.NEW)
    assert app.load().library_root == str(root) and record(app)["estado"] == "configurada"


@pytest.mark.skipif(os.name != "nt", reason="UNC do Windows")
def test_unc_loopback_configuration_and_client_name_in_logs(app, tmp_path):
    unc = Path("\\\\localhost\\" + str(tmp_path / "Compartilhada com acentuação").replace(":", "$", 1))
    if not os.path.exists("\\\\localhost\\" + str(tmp_path).replace(":", "$", 1)):
        pytest.skip("compartilhamento administrativo indisponível")
    setup.complete_setup(app, unc / "Library", setup.NEW)
    paths, users = prepare(app)
    users.bootstrap_admin(email="admin@example.invalid", password=PASSWORD)
    assert str(paths.library_root).startswith("\\\\localhost")
    with mock.patch("platform.node", return_value="PC-BIB-01"):
        session = LocalAuthenticationProvider(users).authenticate_admin("admin@example.invalid", PASSWORD)
        logger = LogService(paths.logs_root, session)
        assert logger.event("LOGIN_SUCCESS")
    row = logger.read()[0]
    assert row["computerName"] == "PC-BIB-01" and logger.path.name.startswith("PC-BIB-01_")


def test_existing_library_is_used_without_touching_it(app, tmp_path):
    root = tmp_path / "Library"
    create_library(root)
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    setup.complete_setup(app, root, setup.EXISTING)
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == before
    assert record(app)["estado"] == "inicializada" and not prepare(app)[1].needs_bootstrap()


def test_legacy_library_is_refused_and_not_saved(app, tmp_path):
    paths, _users = create_library(tmp_path / "Library", admin=False)
    paths.users_path.write_text(json.dumps([{"id": "1", "ra": "admin", "nome": "A", "role": "ADMIN"}]), encoding="utf-8")
    with pytest.raises(SetupError, match="migração"):
        setup.complete_setup(app, paths.library_root, setup.LEGACY)
    assert not app.path.exists()
    create_library(app.default_library_root, admin=False)
    LibraryPaths(app.default_library_root).users_path.write_text(paths.users_path.read_text(encoding="utf-8"), encoding="utf-8")
    assert decide(app).kind == setup.NORMAL
    with pytest.raises(LegacyAccountsMigrationRequired):
        prepare(app)


def test_changed_destination_is_not_saved(app, tmp_path):
    root = tmp_path / "Library"
    assert setup.inspect_library(root).state == setup.NEW
    create_library(root)
    with pytest.raises(SetupError, match="mudou"):
        setup.complete_setup(app, root, setup.NEW)
    assert not app.path.exists()


def test_library_that_disappears_after_initialization_does_not_bootstrap(app, tmp_path):
    root = tmp_path / "Library"
    setup.complete_setup(app, root, setup.NEW)
    users_of(root)[1].bootstrap_admin(email="admin@example.invalid", password=PASSWORD)
    app.mark_initialized(root)
    root.rename(tmp_path / "desmontada")
    with pytest.raises(BootstrapBlocked, match="já foi inicializada"):
        prepare(app)
    assert not root.exists()


@pytest.mark.parametrize("stage", ["record", "structure", "probe", "settings", "final"])
def test_interruption_resumes_with_the_same_folder_and_no_parallel_library(app, tmp_path, monkeypatch, stage):
    root = tmp_path / "Escolhida"
    class Crash(BaseException):
        pass
    calls = {"record": 0}
    original = {"write_record": SettingsService.write_record, "write_root": SettingsService.write_root,
                "ensure": LibraryPaths.ensure_structure, "test": SettingsService.test_library_root}
    def write_record(self, state, folder):
        calls["record"] += 1
        if stage == "record" or (stage == "final" and calls["record"] == 2):
            raise Crash
        return original["write_record"](self, state, folder)
    def ensure(self):
        if stage == "structure":
            self.entry_root.mkdir(parents=True)
            raise Crash
        return original["ensure"](self)
    monkeypatch.setattr(SettingsService, "write_record", write_record)
    monkeypatch.setattr(LibraryPaths, "ensure_structure", ensure)
    if stage == "probe":
        monkeypatch.setattr(SettingsService, "test_library_root", staticmethod(lambda folder: (_ for _ in ()).throw(Crash())))
    if stage == "settings":
        monkeypatch.setattr(SettingsService, "write_root", lambda self, value: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):
        setup.complete_setup(app, root, setup.NEW)
    monkeypatch.undo()
    again = SettingsService(app.path, app.default_library_root)
    decision = decide(again)
    if stage == "final":
        assert decision.kind == setup.NORMAL and again.load().library_root == str(root)
    else:
        assert decision.kind == setup.SETUP
        if stage != "record":
            assert Path(decision.root) == root
        setup.complete_setup(again, root, setup.inspect_library(root).state)
    assert not again.default_library_root.exists()
    paths, users = prepare(again)
    assert paths.library_root == root and users.needs_bootstrap()
    users.bootstrap_admin(email="admin@example.invalid", password=PASSWORD)
    assert not prepare(SettingsService(app.path, app.default_library_root))[1].needs_bootstrap()


def _concurrent_setup(app_folder, root, start, results):
    service = SettingsService(Path(app_folder) / "Data" / "settings.json", Path(app_folder) / "Library")
    start.wait(20)
    try:
        setup.complete_setup(service, root, setup.NEW)
        results.put(("ok", root))
    except SetupAlreadyCompleted:
        results.put(("concluida", root))
    except Exception as error:
        results.put((type(error).__name__, str(error)))


def test_two_processes_configure_only_once(app, tmp_path):
    context = multiprocessing.get_context("spawn")
    start, results = context.Event(), context.Queue()
    roots = [str(tmp_path / "Estação A"), str(tmp_path / "Estação B")]
    workers = [context.Process(target=_concurrent_setup, args=(str(app.app_root), root, start, results)) for root in roots]
    for worker in workers:
        worker.start()
    time.sleep(1)
    start.set()
    outcomes = [results.get(timeout=60) for _ in workers]
    for worker in workers:
        worker.join(30)
    assert sorted(kind for kind, _root in outcomes) == ["concluida", "ok"], outcomes
    winner = next(root for kind, root in outcomes if kind == "ok")
    loser = next(root for root in roots if root != winner)
    assert app.load().library_root == winner and not Path(loser).exists()


def test_only_one_first_admin_across_stations(app, tmp_path):
    setup.complete_setup(app, tmp_path / "Library", setup.NEW)
    _paths, first = prepare(app)
    _paths, second = prepare(SettingsService(app.path, app.default_library_root))
    first.bootstrap_admin(email="um@example.invalid", password=PASSWORD)
    with pytest.raises(ValueError):
        second.bootstrap_admin(email="dois@example.invalid", password=PASSWORD)
    assert len(first.list()) == 1


@pytest.fixture
def deny(tmp_path):
    if os.name != "nt":
        pytest.skip("ACL NTFS")
    import getpass
    denied = []
    def apply(path, rights="(OI)(CI)(WD,AD,WEA,WA,DC)"):
        result = subprocess.run(["icacls", str(path), "/deny", f"{getpass.getuser()}:{rights}"], capture_output=True)
        if result.returncode:
            pytest.skip("icacls indisponível")
        denied.append(path)
    yield apply
    for path in denied:
        subprocess.run(["icacls", str(path), "/remove:d", getpass.getuser()], capture_output=True)


def test_read_only_app_cannot_configure(app, tmp_path, deny, monkeypatch):
    app.path.parent.mkdir()
    deny(app.app_root)
    with pytest.raises(SetupError, match="pasta do aplicativo"):
        setup.complete_setup(app, tmp_path / "Library", setup.NEW)
    assert not (tmp_path / "Library").exists() and not app.path.exists()
    shown = []
    monkeypatch.setattr(main_module, "show_failure", lambda *args, **_kw: shown.append(args))
    monkeypatch.setattr(main_module, "load_with_status", lambda operation, *_args: operation())
    monkeypatch.setattr(main_module, "LibrarySetupDialog", lambda *_a, **_k: pytest.fail("a tela não deve abrir"))
    assert main_module.choose_library(app, decide(app)) is False
    assert "conta autorizada" in shown[0][1]


def test_destination_without_write_permission_is_refused(app, tmp_path, deny):
    (tmp_path / "negada").mkdir()
    deny(tmp_path / "negada")
    status, text = setup.check_access(tmp_path / "negada" / "Library")
    assert not status.usable and "não pode gravar" in text
    with pytest.raises((SetupError, OSError)):
        setup.complete_setup(app, tmp_path / "negada" / "Library", setup.NEW)
    assert not app.path.exists()


# --------------------------------------------------------------- interface
def wait(predicate, seconds=15):
    application = QApplication.instance()
    limit = time.monotonic() + seconds
    while not predicate() and time.monotonic() < limit:
        application.processEvents()
        time.sleep(.01)
    assert predicate()


@pytest.fixture
def dialog(app, monkeypatch):
    QApplication.instance() or QApplication([])
    asked = []
    monkeypatch.setattr("src.ui.setup_dialog.plain_question", lambda _p, _t, text: asked.append(text) or QMessageBox.Yes)
    window = LibrarySetupDialog(app, str(app.default_library_root))
    window.asked = asked
    window.show()
    yield window
    window._busy = False
    window.reject()
    window.deleteLater()


def test_dialog_tests_previews_and_confirms(dialog, app, tmp_path):
    assert dialog.root_input.text() == str(app.default_library_root) and "Lixeira:" in dialog.preview.text()
    root = tmp_path / "Pasta digitada ção"
    dialog.root_input.setText(str(root))
    QTest.mouseClick(dialog.test_button, Qt.LeftButton)
    wait(lambda: not dialog._busy)
    assert "Pasta nova" in dialog.result.text() and not root.exists() and not app.path.exists()
    assert not dialog.result.accessibleName()  # leitores de tela precisam ouvir o resultado, e não um nome fixo
    QTest.mouseClick(dialog.confirm_button, Qt.LeftButton)
    wait(lambda: not dialog.isVisible())
    assert dialog.asked and str(root) in dialog.asked[0] and app.load().library_root == str(root)
    paths, users = prepare(app)
    login = LoginDialog(LocalAuthenticationProvider(users), users, lambda session: LogService(paths.logs_root, session))
    login.show()
    wait(lambda: not login._busy)
    assert login.mode == "bootstrap"
    login.email.setText("biblioteca@example.invalid")
    login.password.setText(PASSWORD)
    QTest.mouseClick(login.submit_button, Qt.LeftButton)
    wait(lambda: not login._busy and login.mode == "bootstrap_key")
    assert login.recovery_key_value and login.first
    QTest.mouseClick(login.submit_button, Qt.LeftButton)
    assert login.result() == QDialog.Accepted and login.session.role == "ADMIN"
    login.deleteLater()


def test_dialog_cancel_and_refusal_change_nothing(dialog, app, tmp_path, monkeypatch):
    (tmp_path / "ocupada").mkdir()
    (tmp_path / "ocupada" / "x.txt").write_text("x")
    dialog.root_input.setText(str(tmp_path / "ocupada"))
    QTest.keyClick(dialog.root_input, Qt.Key_Return)
    wait(lambda: not dialog._busy)
    assert "outros arquivos" in dialog.result.text() and dialog.isVisible() and not dialog.asked
    monkeypatch.setattr("src.ui.setup_dialog.plain_question", lambda *_a: QMessageBox.No)
    dialog.root_input.setText(str(tmp_path / "nova"))
    QTest.mouseClick(dialog.confirm_button, Qt.LeftButton)
    wait(lambda: not dialog._busy)
    assert dialog.isVisible() and not (tmp_path / "nova").exists()
    QTest.mouseClick(dialog.cancel_button, Qt.LeftButton)
    assert not dialog.isVisible() and not app.path.exists() and not (app.path.parent / RECORD_NAME).exists()


def test_dialog_uses_configuration_completed_by_another_station(dialog, app, tmp_path, monkeypatch):
    notices = []
    monkeypatch.setattr("src.ui.setup_dialog.plain_notice", lambda _p, _t, text, *_a: notices.append(text))
    other = tmp_path / "Outra estação"
    monkeypatch.setattr("src.ui.setup_dialog.plain_question", lambda *_a: setup.complete_setup(SettingsService(app.path, app.default_library_root), other, setup.NEW) and QMessageBox.Yes)
    dialog.root_input.setText(str(tmp_path / "Minha"))
    QTest.mouseClick(dialog.confirm_button, Qt.LeftButton)
    wait(lambda: not dialog.isVisible())
    assert "Outra estação" in notices[0] and app.load().library_root == str(other) and not (tmp_path / "Minha").exists()


@pytest.mark.parametrize("size", [(1366, 700), (683, 460), (400, 380)])
def test_dialog_is_usable_on_small_screens_and_by_keyboard(dialog, size):
    dialog.resize(*size)
    QApplication.instance().processEvents()
    for button in (dialog.test_button, dialog.cancel_button, dialog.confirm_button):
        assert button.isVisible() and dialog.rect().contains(button.geometry())
    assert dialog.confirm_button.isDefault() and dialog.root_input.accessibleName()


# ------------------------------------------------- alteração pelo administrador
@pytest.fixture
def tab(app, tmp_path, monkeypatch):
    from src.ui.admin_settings import SettingsTab
    QApplication.instance() or QApplication([])
    setup.complete_setup(app, tmp_path / "Atual", setup.NEW)
    paths, users = prepare(app)
    admin = users.bootstrap_admin(email="admin@example.invalid", password=PASSWORD)
    app.mark_initialized(paths.library_root)
    session = SimpleNamespace(role="ADMIN", session_id="s", user_id=admin.id, ra="", nome="Admin", email="", computer_name="PC-BIB-01")
    asked = []
    monkeypatch.setattr("src.ui.admin_settings.plain_question", lambda _p, _t, text: asked.append(text) or QMessageBox.Yes)
    def task(operation, completed, failed=None):
        try:
            value = operation()
        except Exception as error:
            return console.notify(str(error))
        completed(value)
    console = SimpleNamespace(settings=app.load(), settings_service=app, users=users, logger=LogService(paths.logs_root, session), task=task,
                              notices=[], integrity_tab=SimpleNamespace(report=None), import_running=False)
    console.notify = console.notices.append
    widget = SettingsTab(console)
    widget.asked, widget.paths = asked, paths
    yield widget
    widget.deleteLater()


def test_admin_change_explains_and_preserves_previous_library(tab, app, tmp_path):
    before = {path: path.read_bytes() for path in tab.paths.library_root.rglob("*") if path.is_file() and path.suffix != ".jsonl"}
    tab.library_root.setText(str(tmp_path / "Nova"))
    tab.save_library_root()
    text = tab.asked[0]
    assert all(term in text for term in ("DESTINO SEM BIBLIOTECA", "todas as estações", "reiniciá-lo", "Nada será movido", "backup"))
    assert app.load().library_root == str(tmp_path / "Nova") and not (tmp_path / "Nova").exists()
    assert all(path.read_bytes() == data for path, data in before.items())
    create_library(tmp_path / "Outra")
    tab.library_root.setText(str(tmp_path / "Outra"))
    tab.save_library_root()
    assert "OUTRA BIBLIOTECA EXISTENTE" in tab.asked[1] and record(app)["estado"] == "inicializada"


def test_admin_change_refuses_bad_destinations_and_same_address(tab, app, tmp_path):
    current = app.load().library_root
    tab.save_library_root()
    assert "endereço em uso" in tab.test_result.text()
    (tmp_path / "ocupada").mkdir()
    (tmp_path / "ocupada" / "x.txt").write_text("x")
    for value in (str(tmp_path / "ocupada"), "Library", "", r"\\127.0.0.1\compartilhamento-inexistente-fatec\Library"):
        tab.library_root.setText(value)
        tab.save_library_root()
        assert app.load().library_root == current
    assert not tab.asked


def test_admin_profile_does_not_replace_windows_permission(tab, app, tmp_path, deny):
    current = app.load().library_root
    deny(app.path.parent)
    tab.library_root.setText(str(tmp_path / "Nova"))
    tab.save_library_root()
    assert tab.console.notices and "somente leitura" in tab.console.notices[0] and app.load().library_root == current


def test_startup_decision_reads_only(app):
    create_library(app.default_library_root)
    before = tree(app.app_root)
    settings = AppSettings(**{**app.load().__dict__})
    assert setup.startup_decision(app, settings).kind == setup.NORMAL
    assert tree(app.app_root) == before
