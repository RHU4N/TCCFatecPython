from src.services.authentication import LocalAuthenticationProvider
from src.services.user_repository import BootstrapAlreadyCompleted, UserRepository
from src.storage.shared_file import shared_file_lock
from concurrent.futures import ThreadPoolExecutor
import os
import time


def test_local_authentication_uses_salted_hash_and_creates_session(tmp_path):
    users = UserRepository(tmp_path / "users.json")
    user = users.create("123", "Aluno", "senha-segura-1", role="STUDENT")
    assert user.password_hash != "senha-segura-1"
    assert user.password_salt
    session = LocalAuthenticationProvider(users).authenticate("123", "senha-segura-1")
    assert session and session.ra == "123" and session.role == "STUDENT"
    assert LocalAuthenticationProvider(users).authenticate("123", "errada") is None


def test_last_active_admin_cannot_be_disabled(tmp_path):
    users = UserRepository(tmp_path / "users.json")
    admin = users.bootstrap_admin("1", "Admin", "senha-segura-1")
    admin.active = False
    try:
        users.update(admin)
    except ValueError:
        pass
    else:
        assert False, "last active administrator must be preserved"


def test_update_rejects_duplicate_identity_and_invalid_role(tmp_path):
    users = UserRepository(tmp_path / "users.json")
    first = users.create("1", "Um", "senha-segura-1", "um@aluno.cps.sp.gov.br")
    second = users.create("2", "Dois", "senha-segura-1", "dois@aluno.cps.sp.gov.br")
    second.ra = first.ra
    try: users.update(second)
    except ValueError: pass
    else: assert False
    second.ra, second.email_institucional = "2", first.email_institucional
    try: users.update(second)
    except ValueError: pass
    else: assert False
    second.email_institucional, second.role = "dois@aluno.cps.sp.gov.br", "ROOT"
    try: users.update(second)
    except ValueError: pass
    else: assert False


def test_concurrent_user_create_and_update_do_not_lose_data(tmp_path):
    users = UserRepository(tmp_path / "users.json")
    with ThreadPoolExecutor(max_workers=4) as pool:
        created = list(pool.map(lambda index: users.create(str(index), f"Aluno {index}", "senha-segura-1", f"a{index}@aluno.cps.sp.gov.br"), range(4)))
    assert len(users.list()) == 4
    created[0].nome, created[1].nome = "Primeiro atualizado", "Segundo atualizado"
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(users.update, created[:2]))
    names = {user.nome for user in users.list()}
    assert {"Primeiro atualizado", "Segundo atualizado"} <= names


def test_bootstrap_and_duplicate_identity_are_safe_under_race(tmp_path):
    users = UserRepository(tmp_path / "users.json")
    def bootstrap(index):
        try: return users.bootstrap_admin(str(index), f"Admin {index}", "senha-segura-1")
        except BootstrapAlreadyCompleted: return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(bootstrap, range(2)))
    assert sum(result is not None for result in results) == 1 and len(users.list()) == 1

    other = UserRepository(tmp_path / "other-users.json")
    def duplicate(index):
        try: return other.create("123.456.789" if index else "123456789", f"Aluno {index}", "senha-segura-1")
        except ValueError: return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(duplicate, range(2)))
    assert sum(result is not None for result in results) == 1 and len(other.list()) == 1


def test_last_admin_and_stale_lock_recovery_are_concurrency_safe(tmp_path):
    users = UserRepository(tmp_path / "users.json")
    first = users.bootstrap_admin("1", "Admin 1", "senha-segura-1")
    second = users.create("2", "Admin 2", "senha-segura-1", role="ADMIN")
    first.active = second.active = False
    def disable(user):
        try: users.update(user); return True
        except ValueError: return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(disable, (first, second)))
    assert sorted(results) == [False, True]
    assert sum(user.active and user.role == "ADMIN" for user in users.list()) == 1

    target = tmp_path / "shared.json"; lock = tmp_path / "shared.json.lock"
    lock.write_text("abandoned", encoding="utf-8"); old = time.time() - 60; os.utime(lock, (old, old))
    with shared_file_lock(target, retries=1, retry_delay=0, stale_after=1):
        assert lock.exists()
    assert not lock.exists()
