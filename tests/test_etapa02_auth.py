"""Etapa 02: local login, password policy, login throttling and bootstrap hardening."""
import json
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from src.models.user import User
from src.services.authentication import LocalAuthenticationProvider
from src.services.identity import mask_identifier, normalize_full_name, validate_new_password
from src.services.login_throttle import LoginThrottle, LoginThrottled
from src.services.user_repository import AccountStoreUnavailable, BootstrapBlocked, UserRepository


class Clock:
    def __init__(self): self.now = 1000.0
    def __call__(self): return self.now


@pytest.fixture
def users(tmp_path):
    repo = UserRepository(tmp_path / "Contas" / "users.json", tmp_path / "Dados" / "courses.json")
    repo.courses_path.parent.mkdir(parents=True)
    repo.courses_path.write_text(json.dumps(["ADS"]), encoding="utf-8")
    repo.bootstrap_admin("biblioteca", "Equipe da biblioteca", "senha-admin-1", "biblioteca@cps.sp.gov.br")
    return repo


def register(repo, ra="1234", email="ana@aluno.cps.sp.gov.br", password="senha-aluno-1"):
    return repo.register_student(ra, "Ana Maria Silva", email, "ADS", password, password)


# ---------------------------------------------------------------- password
@pytest.mark.parametrize("password", ["12345678", "abcdefgh", "abc123", "        ", "!!!!@@@@"])
def test_new_password_requires_length_letter_and_digit(password):
    with pytest.raises(ValueError):
        validate_new_password(password)


@pytest.mark.parametrize("password", ["senha123", "Biblioteca 2026!", "çãõ4você€", "a1" + "x" * 200])
def test_new_password_accepts_special_unicode_and_long(password):
    assert validate_new_password(password, password) == password


def test_password_confirmation_and_maximum_length():
    with pytest.raises(ValueError, match="não conferem"): validate_new_password("senha123", "senha124")
    with pytest.raises(ValueError): validate_new_password("a1" * 200)


def test_policy_applies_to_registration_admin_creation_bootstrap_and_reset(users, tmp_path):
    with pytest.raises(ValueError): register(users, password="12345678")
    with pytest.raises(ValueError): users.create("5555", "Aluno Criado", "somenteletras")
    user = register(users)
    with pytest.raises(ValueError): users.reset_password(user, "12345678")
    users.reset_password(user, "nova-senha-2")
    fresh = UserRepository(tmp_path / "Outra" / "users.json")
    with pytest.raises(ValueError): fresh.bootstrap_admin("admin", "Admin", "12345678")


def test_existing_weak_passwords_keep_working(users):
    digest, salt = LocalAuthenticationProvider.hash_password("12345678")
    legacy = User("legado", "777", "Conta Antiga", "antiga@fatec.sp.gov.br", password_hash=digest, password_salt=salt)
    rows = json.loads(users.students_path.read_text(encoding="utf-8")) if users.students_path.exists() else []
    users.students_path.parent.mkdir(parents=True, exist_ok=True)
    users.students_path.write_text(json.dumps(rows + [legacy.to_dict()]), encoding="utf-8")
    assert LocalAuthenticationProvider(users).authenticate("777", "12345678").user_id == "legado"


def test_full_name_rule_for_self_registration():
    for value in ("", "Ana", "Jo X"[:3]):
        with pytest.raises(ValueError): normalize_full_name(value)
    assert normalize_full_name("  Ana   Maria  ") == "Ana Maria"


# ------------------------------------------------------------ registration
def test_registration_works_offline_without_approval_and_logs_in(users):
    def no_network(*_args, **_kwargs):
        raise AssertionError("o cadastro local não deve acessar a rede")
    with mock.patch.object(socket.socket, "connect", no_network), mock.patch("socket.create_connection", no_network):
        user = register(users, ra="12.345-6")
        session = LocalAuthenticationProvider(users).authenticate("123456", "senha-aluno-1")
    assert user.role == "STUDENT" and user.active and session.role == "STUDENT"
    assert LocalAuthenticationProvider(users).authenticate("ANA@aluno.cps.sp.gov.br", "senha-aluno-1").user_id == user.id


def test_duplicates_are_detected_by_canonical_form(users):
    register(users, ra="000123")
    with pytest.raises(ValueError, match="já cadastrado"): register(users, ra="000.123", email="outra@aluno.cps.sp.gov.br")
    with pytest.raises(ValueError, match="já cadastrado"): register(users, ra="999", email=" ANA@Aluno.CPS.sp.gov.br ")


def test_student_never_becomes_admin_through_registration_or_tampering(users):
    user = register(users)
    rows = json.loads(users.students_path.read_text(encoding="utf-8"))
    rows[0].update(role="ADMIN", account_store="admin")
    users.students_path.write_text(json.dumps(rows), encoding="utf-8")
    auth = LocalAuthenticationProvider(users)
    assert auth.authenticate(user.ra, "senha-aluno-1").role == "STUDENT"
    assert auth.authenticate_admin(user.ra, "senha-aluno-1") is None


# ----------------------------------------------------------------- throttle
def test_throttle_waits_after_five_failures_and_grows_up_to_limit():
    clock = Clock(); throttle = LoginThrottle(clock=clock)
    for _ in range(4):
        assert throttle.failure("STUDENT", "123") == 0
    assert throttle.failure("STUDENT", "123") == 30
    with pytest.raises(LoginThrottled) as waiting:
        throttle.check("STUDENT", "1.2.3")  # same canonical RA
    assert 29 <= waiting.value.seconds <= 30
    clock.now += 31
    throttle.check("STUDENT", "123")
    assert throttle.failure("STUDENT", "123") == 60
    clock.now += 61
    assert throttle.failure("STUDENT", "123") == 120
    clock.now += 121
    assert throttle.failure("STUDENT", "123") == 240
    clock.now += 241
    assert throttle.failure("STUDENT", "123") == 300  # capped, never permanent
    clock.now += 301
    throttle.check("STUDENT", "123")


def test_throttle_scopes_are_separate_and_success_resets():
    clock = Clock(); throttle = LoginThrottle(clock=clock)
    for _ in range(5): throttle.failure("ADMIN", "biblioteca")
    with pytest.raises(LoginThrottled): throttle.check("ADMIN", "biblioteca")
    throttle.check("STUDENT", "biblioteca")
    clock.now += 31
    throttle.success("ADMIN", "biblioteca")
    assert throttle.failure("ADMIN", "biblioteca") == 0


def test_throttle_forgets_old_failures():
    clock = Clock(); throttle = LoginThrottle(clock=clock)
    for _ in range(4): throttle.failure("STUDENT", "a@b.com")
    clock.now += 901
    assert throttle.failure("STUDENT", "A@B.COM") == 0


def test_provider_throttles_unknown_and_known_accounts_alike(users):
    register(users)
    clock = Clock(); auth = LocalAuthenticationProvider(users, LoginThrottle(clock=clock))
    for identifier in ("1234", "999999"):
        for _ in range(5):
            assert auth.authenticate(identifier, "errada-1") is None
        with pytest.raises(LoginThrottled):
            auth.authenticate(identifier, "senha-aluno-1")
    clock.now += 31
    assert auth.authenticate("1234", "senha-aluno-1") is not None
    assert auth.authenticate("1234", "errada-1") is None and auth.last_failure_delay == 0  # counter was reset


def test_unknown_identifier_still_pays_pbkdf2(users):
    auth = LocalAuthenticationProvider(users)
    with mock.patch.object(LocalAuthenticationProvider, "verify_password", wraps=LocalAuthenticationProvider.verify_password) as spy:
        assert auth.authenticate("424242", "senha-1") is None
    assert spy.call_count == 1


def test_masked_identifier_does_not_expose_full_value():
    assert mask_identifier("123456789") == "***89"
    assert mask_identifier("ana.maria@aluno.cps.sp.gov.br") == "a***@aluno.cps.sp.gov.br"
    assert mask_identifier("") == "vazio"


def test_login_dialog_logs_masked_failure_and_throttle(users, tmp_path):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from src.ui.login_dialog import LoginDialog
    app = QApplication.instance() or QApplication([])
    events = []
    logger = SimpleNamespace(event=lambda event, *args, **kwargs: events.append((event, kwargs.get("details"))))
    auth = LocalAuthenticationProvider(users, LoginThrottle(threshold=2, clock=Clock()))
    dialog = LoginDialog(auth, users, lambda _session: logger)
    from PySide6.QtTest import QTest
    deadline = 200
    while dialog._busy and deadline: app.processEvents(); QTest.qWait(10); deadline -= 1
    for _ in range(3):
        dialog.ra.setText("123456789"); dialog.password.setText("errada-1"); dialog.submit()
        deadline = 300
        while dialog._busy and deadline: app.processEvents(); QTest.qWait(10); deadline -= 1
    types = [event for event, _ in events]
    assert "LOGIN_FAILED" in types and "LOGIN_THROTTLED" in types
    assert all("123456789" not in str(details) for _event, details in events)
    assert "aguarde" in dialog.error.text().casefold()
    dialog.close(); app.processEvents()


# ---------------------------------------------------------------- bootstrap
def test_corrupted_admin_store_never_offers_bootstrap(users):
    users.admins_path.write_text("{corrompido", encoding="utf-8")
    with pytest.raises(ValueError, match="inválido"):
        users.needs_bootstrap()
    with pytest.raises(ValueError):
        users.bootstrap_admin("invasor", "Admin", "senha-segura-1")


def test_unreadable_admin_store_is_infrastructure_failure_not_absence(users):
    original = Path.read_text
    def denied(self, *args, **kwargs):
        if self == users.admins_path:
            raise PermissionError("acesso negado")
        return original(self, *args, **kwargs)
    with mock.patch.object(Path, "read_text", denied):
        with pytest.raises(AccountStoreUnavailable):
            users.needs_bootstrap()
        with pytest.raises(AccountStoreUnavailable):
            LocalAuthenticationProvider(users).authenticate_admin("biblioteca", "senha-admin-1")


def test_network_error_on_stat_is_not_read_as_missing_file(users):
    import src.storage.shared_file as shared
    original = shared.os.stat
    def offline(path, *args, **kwargs):
        if Path(path) == users.admins_path:
            raise OSError(53, "network path not found")
        return original(path, *args, **kwargs)
    with mock.patch.object(shared.os, "stat", offline):
        with pytest.raises(AccountStoreUnavailable):
            users.needs_bootstrap()


def test_marker_without_admins_blocks_bootstrap_even_without_students(tmp_path):
    repo = UserRepository(tmp_path / "Contas" / "users.json")
    repo.bootstrap_admin("admin", "Admin", "senha-segura-1")
    repo.admins_path.unlink()
    with pytest.raises(BootstrapBlocked, match="restaurar"):
        repo.needs_bootstrap()


def test_last_active_admin_is_protected(users):
    admin = users.find_admin("biblioteca")
    admin.active = False
    with pytest.raises(ValueError, match="último ADMIN"):
        users.update(admin)
