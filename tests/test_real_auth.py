import hashlib
import inspect
import json
import pytest

from src.models.user import User
from src.services.authentication import ITERATIONS, LocalAuthenticationProvider, SessionContext
from src.services.user_repository import BootstrapAlreadyCompleted, BootstrapBlocked, UserRepository


@pytest.fixture
def users(tmp_path):
    courses = tmp_path / "courses.json"
    courses.write_text('["ADS", "DSM"]', encoding="utf-8")
    repo = UserRepository(tmp_path / "users.json", courses)
    repo.bootstrap_admin("admin", "Biblioteca", "senha-segura-1", "admin@aluno.cps.sp.gov.br")
    return repo


def test_existing_students_without_admin_block_bootstrap_and_are_preserved(tmp_path):
    # Etapa 02: students without admins.json means an EXISTING installation that
    # lost its admin store; a new first ADMIN must never be created implicitly.
    repo = UserRepository(tmp_path / "users.json")
    repo.students_path.parent.mkdir(parents=True)
    repo.students_path.write_text(json.dumps([{"id": "1", "ra": "1", "nome": "Aluno Antigo", "role": "STUDENT", "active": True,
                                               "password_hash": "00" * 32, "password_salt": "00" * 16}]), encoding="utf-8")
    before = repo.students_path.read_bytes()
    with pytest.raises(BootstrapBlocked):
        repo.needs_bootstrap()
    with pytest.raises(BootstrapBlocked):
        repo.bootstrap_admin("admin", "Admin", "senha-segura-1")
    assert repo.students_path.read_bytes() == before and not repo.admins_path.exists()


def test_fresh_bootstrap_writes_marker_and_lost_admin_store_blocks_new_bootstrap(tmp_path):
    repo = UserRepository(tmp_path / "users.json")
    assert repo.needs_bootstrap()
    repo.bootstrap_admin("admin", "Admin", "senha-segura-1")
    assert repo.marker_path.exists() and not repo.needs_bootstrap()
    with pytest.raises(BootstrapAlreadyCompleted):
        repo.bootstrap_admin("outro", "Admin", "senha-segura-1")
    repo.admins_path.unlink()  # simulated loss of the protected admin store
    with pytest.raises(BootstrapBlocked):
        repo.needs_bootstrap()
    with pytest.raises(BootstrapBlocked):
        repo.bootstrap_admin("invasor", "Admin", "senha-segura-1")


def test_registration_forces_student_and_uses_current_pbkdf2(users):
    user = users.register_student("123", "Ana Silva", "ana@aluno.cps.sp.gov.br", "ADS", "senha-segura-1", "senha-segura-1")
    assert user.role == "STUDENT" and user.active and user.curso == ""
    assert "role" not in inspect.signature(users.register_student).parameters
    expected = hashlib.pbkdf2_hmac("sha256", b"senha-segura-1", bytes.fromhex(user.password_salt), ITERATIONS).hex()
    assert ITERATIONS == 310_000 and user.password_hash == expected
    auth = LocalAuthenticationProvider(users)
    assert auth.authenticate("123", "senha-segura-1").user_id == user.id
    assert auth.authenticate("ANA@ALUNO.CPS.SP.GOV.BR", "senha-segura-1").user_id == user.id
    assert auth.authenticate("123", "errada") is None
    assert auth.authenticate_admin("123", "senha-segura-1") is None
    assert auth.authenticate_admin("admin", "senha-segura-1").role == "ADMIN"
    user.active = False
    users.update(user)
    assert auth.authenticate("123", "senha-segura-1") is None


@pytest.mark.parametrize("change", [
    {"ra": "admin"}, {"email": "ADMIN@aluno.cps.sp.gov.br"}, {"email": "a@gmail.com"},
    {"email": "a@evilfatec.sp.gov.br"},
    {"password": "curta", "confirmation": "curta"}, {"confirmation": "diferente"},
])
def test_registration_validation(users, change):
    data = dict(ra="123", nome="Ana Silva", email="ana@aluno.cps.sp.gov.br", curso="ADS", password="senha-segura-1", confirmation="senha-segura-1")
    data.update(change)
    with pytest.raises(ValueError):
        users.register_student(**data)
    assert len(users.list()) == 1


def test_old_user_is_compatible():
    assert User.from_dict(dict(id="old", ra="1", nome="Antigo")).curso == ""


def test_client_name_is_independent_from_unc_configuration(monkeypatch, tmp_path):
    from src.services.log_service import LogService
    from src.services.settings_service import SettingsService, AppSettings
    monkeypatch.setattr("platform.node", lambda: "PC-BIB-02")
    settings = SettingsService(tmp_path / "settings.json", tmp_path)
    settings.save(AppSettings(r"\\SERVIDOR\BibliotecaTCC\Library"))
    assert settings.load().library_root.startswith(r"\\SERVIDOR")
    session = SessionContext.for_user(User("u", "1", "Aluno"))
    log = LogService(tmp_path / "Logs", session)
    log.event("LOGIN_SUCCESS")
    assert session.computer_name == "PC-BIB-02"
    assert log.read()[0]["computerName"] == "PC-BIB-02"
    assert log.path.name.startswith("PC-BIB-02_")
