"""O aluno não informa curso e consulta trabalhos de todos os cursos; contas antigas e cursos dos TCCs são preservados."""
import json
import time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from src.services.authentication import LocalAuthenticationProvider
from src.services.log_service import LogService
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.library_paths import LibraryPaths
from src.services.tcc_service import TccService
from src.services.user_repository import UserRepository
from src.storage.local_storage import LocalFolderStorage
from src.ui import admin_users
from src.ui.login_dialog import LoginDialog
from tests import synthetic_docs as sd

PASSWORD = "senha-sintetica-1"


@pytest.fixture
def env(tmp_path):
    app = QApplication.instance() or QApplication([])
    paths = LibraryPaths(tmp_path / "Library")
    paths.ensure_structure()
    users = UserRepository(paths.users_path, paths.courses_path)
    admin = users.bootstrap_admin(email="admin@example.invalid", password=PASSWORD)
    return SimpleNamespace(app=app, paths=paths, users=users, admin=admin, tmp=tmp_path)


def wait(app, predicate):
    limit = time.monotonic() + 20
    while not predicate() and time.monotonic() < limit:
        app.processEvents()
        time.sleep(.01)
    assert predicate()


def test_first_access_without_any_course_registered(env):
    assert not env.paths.courses_path.exists()
    dialog = LoginDialog(LocalAuthenticationProvider(env.users), env.users, lambda session: LogService(env.paths.logs_root, session))
    dialog.show()
    wait(env.app, lambda: not dialog._busy)
    dialog.register_button.click()
    wait(env.app, lambda: not dialog._busy)
    assert not hasattr(dialog, "course") and dialog.error.isHidden()
    assert not any(label.text() == "Curso" for label in dialog.findChildren(QLabel))
    dialog.ra.setText("123")
    dialog.name.setText("Ana Fictícia")
    dialog.email.setText("ana@aluno.cps.sp.gov.br")
    dialog.password.setText(PASSWORD)
    dialog.confirm.setText(PASSWORD)
    dialog.submit_button.click()
    wait(env.app, lambda: dialog.session is not None)
    assert dialog.result() == QDialog.Accepted and dialog.session.role == "STUDENT"
    assert env.users.find("123").curso == "" and not env.paths.courses_path.exists()
    dialog.close()


def test_old_account_keeps_its_course_and_still_logs_in(env):
    env.users.register_student("123", "Ana Fictícia", "ana@aluno.cps.sp.gov.br", "", PASSWORD, PASSWORD)
    rows = json.loads(env.paths.students_path.read_text(encoding="utf-8"))
    rows[0]["curso"] = "Curso Antigo"
    env.paths.students_path.write_text(json.dumps(rows), encoding="utf-8")
    assert LocalAuthenticationProvider(env.users).authenticate_student("123", PASSWORD).role == "STUDENT"
    user = env.users.find("123")
    user.nome = "Ana Fictícia Editada"
    env.users.update(user)
    env.users.reset_password(user, PASSWORD + "2")
    env.users.register_student("456", "Bruno Fictício", "bruno@aluno.cps.sp.gov.br", "", PASSWORD, PASSWORD)
    saved = {row["ra"]: row["curso"] for row in json.loads(env.paths.students_path.read_text(encoding="utf-8"))}
    assert saved == {"123": "Curso Antigo", "456": ""}


def test_admin_creates_and_edits_students_without_course(env, monkeypatch):
    class Filled(admin_users.UserDialog):
        values = {}

        def exec(self):
            assert not hasattr(self, "course")
            for name, value in self.values.items():
                getattr(self, name).setText(value)
            return True

    monkeypatch.setattr(admin_users, "UserDialog", Filled)
    session = SimpleNamespace(role="ADMIN", session_id="s", user_id=env.admin.id, ra="", nome="Equipe", email="", computer_name="PC")
    console = SimpleNamespace(users=env.users, logger=LogService(env.paths.logs_root, session), notify=lambda *_a: None,
                              task=lambda operation, done, failed=None: done(operation()))
    tab = admin_users.UsersTab(console)
    assert "Curso" not in [column.header for column in tab.table.columns]
    assert "curso" not in [item.key for item in tab.table.filter_specs]
    Filled.values = {"ra": "789", "name": "Carla Fictícia", "email": "carla@aluno.cps.sp.gov.br", "password": PASSWORD}
    tab.create()
    created = env.users.find("789")
    assert created.curso == "" and created.role == "STUDENT"
    rows = json.loads(env.paths.students_path.read_text(encoding="utf-8"))
    rows[0]["curso"] = "Curso Antigo"
    env.paths.students_path.write_text(json.dumps(rows), encoding="utf-8")
    tab.reload()
    tab.table.select_key(created.id)
    Filled.values = {"name": "Carla Fictícia Editada"}
    tab.edit()
    edited = env.users.find("789")
    assert edited.nome == "Carla Fictícia Editada" and edited.curso == "Curso Antigo"
    tab.deleteLater()


def test_student_reads_every_course_and_tcc_course_stays_required(env):
    from src.services.batch_import_service import BatchImportService, ImportRequest
    from src.ui.main_window import MainWindow
    storage = LocalFolderStorage(env.paths.tcc_root, env.paths.courses_path, env.paths.trash_root)
    service = TccService(storage, LogService(env.paths.logs_root), MetadataExtractionService())
    admin = LocalAuthenticationProvider(env.users).authenticate_admin("admin@example.invalid", PASSWORD)
    storage.add_course("Curso Um")
    storage.add_course("Curso Dois")
    requests = []
    for number, course in enumerate(("Curso Um", "Curso Dois")):
        requests.append(ImportRequest(sd.cover_tcc(env.tmp / f"{number}.pdf", title=(f"TRABALHO FICTÍCIO {number}",), filler_pages=number), course))
    unknown = sd.cover_tcc(env.tmp / "x.pdf", title=("OUTRO TRABALHO FICTÍCIO",), filler_pages=3)
    outcomes = BatchImportService(service).run(requests + [ImportRequest(unknown, "Inexistente")], admin).outcomes
    assert outcomes[2].status == "ERRO" and "Curso não cadastrado" in outcomes[2].message
    for tcc in service.list():
        service.update(tcc, {"titulo": f"Trabalho {tcc.curso}", "autores": ["Ana Fictícia"], "ano": "2025"}, mark_reviewed=True)
    student = env.users.register_student("123", "Ana Fictícia", "ana@aluno.cps.sp.gov.br", "", PASSWORD, PASSWORD)
    session = LocalAuthenticationProvider(env.users).authenticate_student(student.ra, PASSWORD)
    window = MainWindow(service, LogService(env.paths.logs_root, session), session)
    assert {tcc.curso for tcc in window.rows} == {"Curso Um", "Curso Dois"}
    assert window.combos["curso"].findData("Curso Um") >= 0
    for tcc in window.rows:
        assert service.open_for_viewer(tcc, session)["page_count"] >= 1
    window.close()
    window.deleteLater()
    env.app.processEvents()
