from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from threading import Barrier
import pytest

from src.models.user import User
from src.services.authentication import LocalAuthenticationProvider
from src.services.identity import normalize_ra, matches_user_query
from src.services.user_repository import UserRepository, LegacyAccountsMigrationRequired
from src.services.account_migration import legacy_account_plan, migrate_legacy_accounts


@pytest.fixture
def repository(tmp_path):
    courses = tmp_path / "courses.json"; courses.write_text('["ADS"]', encoding="utf-8")
    repo = UserRepository(tmp_path / "Contas" / "users.json", courses)
    repo.bootstrap_admin("biblioteca", "Equipe da biblioteca", "senha-admin-1", "admin@aluno.cps.sp.gov.br")
    return repo


def register(repo, ra="123456789", email="ana@aluno.cps.sp.gov.br"):
    return repo.register_student(ra, "Ana Silva", email, "ADS", "senha-aluno-1", "senha-aluno-1")


@pytest.mark.parametrize("value", ["123456789", "123.456.789", " 123 456 789 ", "123-456-789"])
def test_ra_has_one_canonical_identity(repository, value):
    user = register(repository, value, " ANA@ALUNO.CPS.SP.GOV.BR ")
    assert user.ra == "123456789" and user.email_institucional == "ana@aluno.cps.sp.gov.br"
    auth = LocalAuthenticationProvider(repository)
    assert auth.authenticate("123.456.789", "senha-aluno-1").ra == "123456789"
    assert auth.authenticate(" ANA@aluno.cps.sp.gov.br ", "senha-aluno-1").user_id == user.id
    assert matches_user_query(user, "123.456.789")
    with pytest.raises(ValueError, match="cadastrado"):
        register(repository, "123-456-789", "outra@aluno.cps.sp.gov.br")


@pytest.mark.parametrize("value", ["", "abc", "123a456", "123/456", "123_456", "１２３４５６", "123@456", "1" * 21, "../123", "123:456"])
def test_arbitrary_ra_is_rejected(value):
    with pytest.raises(ValueError): normalize_ra(value)


def test_ra_preserves_zeroes_and_configurable_bounds(tmp_path):
    assert normalize_ra("000.123") == "000123"
    repo = UserRepository(tmp_path / "users.json", ra_min_length=9, ra_max_length=13)
    with pytest.raises(ValueError): repo.create("123", "Ana", "senha-aluno-1")
    assert repo.create("000.123.456", "Ana", "senha-aluno-1").ra == "000123456"


def test_student_json_role_and_provenance_are_never_trusted(repository):
    student = register(repository)
    before = repository.admins_path.read_bytes()
    rows = json.loads(repository.students_path.read_text(encoding="utf-8"))
    rows[0].update(role="ADMIN", account_store="admin")
    repository.students_path.write_text(json.dumps(rows), encoding="utf-8")
    auth = LocalAuthenticationProvider(repository)
    assert repository.find(student.ra).role == "STUDENT"
    assert auth.authenticate(student.ra, "senha-aluno-1").role == "STUDENT"
    assert auth.authenticate_admin(student.ra, "senha-aluno-1") is None
    assert repository.admins_path.read_bytes() == before
    assert "account_store" not in repository.find(student.ra).to_dict()


def test_fake_student_cannot_shadow_admin_or_reset_admin_password(repository):
    student = register(repository)
    admin = repository.find_admin("biblioteca")
    rows = json.loads(repository.students_path.read_text(encoding="utf-8"))
    rows[0].update(id=admin.id, ra=admin.ra, email_institucional=admin.email_institucional, role="ADMIN", account_store="admin")
    repository.students_path.write_text(json.dumps(rows), encoding="utf-8")
    auth = LocalAuthenticationProvider(repository)
    assert auth.authenticate("biblioteca", "senha-aluno-1") is None
    assert auth.authenticate_admin("biblioteca", "senha-admin-1").role == "ADMIN"
    student.id = admin.id
    with pytest.raises(ValueError): repository.reset_password(student, "senha-invasor-1")
    assert auth.authenticate_admin("biblioteca", "senha-invasor-1") is None


def test_student_flows_do_not_write_or_lock_admin_store(repository, monkeypatch):
    import src.services.user_repository as module
    targets = []
    original_lock = module.shared_file_lock
    def lock(path):
        targets.append(path)
        assert path != repository.admins_path
        return original_lock(path)
    monkeypatch.setattr(module, "shared_file_lock", lock)
    original_write = repository._write
    def write(path, rows):
        if path == repository.admins_path: raise PermissionError("Admin somente leitura")
        return original_write(path, rows)
    monkeypatch.setattr(repository, "_write", write)
    user = register(repository)
    user.nome = "Ana revisada"; repository.update(user)
    repository.reset_password(user, "outra-senha-1")
    assert targets and set(targets) == {repository.students_path}
    assert LocalAuthenticationProvider(repository).authenticate(user.ra, "outra-senha-1")


def test_corrupt_student_file_does_not_grant_or_block_administrative_identity(repository):
    repository.students_path.write_text('{broken', encoding="utf-8")
    assert not repository.needs_bootstrap()
    assert LocalAuthenticationProvider(repository).authenticate_admin("biblioteca", "senha-admin-1")


def test_admin_only_role_transitions_preserve_password_and_last_admin(repository):
    user = register(repository)
    user.role = "ADMIN"; repository.update(user)
    assert LocalAuthenticationProvider(repository).authenticate_admin(user.ra, "senha-aluno-1")
    assert user.account_store == "admin"
    user.role = "STUDENT"; repository.update(user)
    assert user.account_store == "student"
    assert LocalAuthenticationProvider(repository).authenticate_admin(user.ra, "senha-aluno-1") is None
    admin = repository.find_admin("biblioteca")
    admin.active = False
    with pytest.raises(ValueError, match="último ADMIN"): repository.update(admin)


def test_concurrent_registration_normalization_and_email_collision(repository):
    barrier = Barrier(2)
    def create(index):
        barrier.wait()
        try: return register(repository, "123.456.789" if index else "123456789", f"ana{index}@aluno.cps.sp.gov.br")
        except ValueError: return None
    with ThreadPoolExecutor(max_workers=2) as pool: rows = list(pool.map(create, range(2)))
    assert sum(row is not None for row in rows) == 1
    barrier = Barrier(2)
    def email(index):
        barrier.wait()
        try: return register(repository, f"999{index}", "IGUAL@aluno.cps.sp.gov.br" if index else " igual@aluno.cps.sp.gov.br ")
        except ValueError: return None
    with ThreadPoolExecutor(max_workers=2) as pool: rows = list(pool.map(email, range(2)))
    assert sum(row is not None for row in rows) == 1


def test_password_reset_and_profile_update_keep_both_changes(repository):
    user = register(repository)
    profile, credential = replace(user, nome="Nome atualizado"), replace(user)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(repository.update, profile), pool.submit(repository.reset_password, credential, "nova-senha-1")]
        for future in futures: future.result()
    assert repository.find(user.ra).nome == "Nome atualizado"
    assert LocalAuthenticationProvider(repository).authenticate(user.ra, "nova-senha-1")


def legacy(tmp_path):
    repo = UserRepository(tmp_path / "users.json")
    digest, salt = LocalAuthenticationProvider.hash_password("senha-legada")
    rows = [User("a", "admin", "Admin antigo", role="ADMIN", password_hash=digest, password_salt=salt).to_dict(),
            User("s", "123.456.789", "Ana Silva", "ANA@aluno.cps.sp.gov.br", password_hash=digest, password_salt=salt).to_dict(),
            User("evil", "evil", "ADMIN não aprovado", role="ADMIN", password_hash=digest, password_salt=salt).to_dict()]
    repo.path.write_text(json.dumps(rows), encoding="utf-8")
    return repo


def test_legacy_admin_requires_review_and_source_is_preserved(tmp_path):
    repo = legacy(tmp_path); original = repo.path.read_bytes()
    auth = LocalAuthenticationProvider(repo)
    assert auth.authenticate_admin("admin", "senha-legada") is None
    with pytest.raises(LegacyAccountsMigrationRequired): repo.needs_bootstrap()
    with pytest.raises(LegacyAccountsMigrationRequired): repo.bootstrap_admin("novo", "Novo", "senha-nova-1")
    plan = legacy_account_plan(repo)
    assert "password_hash" not in json.dumps(plan) and "password_salt" not in json.dumps(plan)
    result = migrate_legacy_accounts(repo, ["a"], plan["source_sha256"], "MIGRAR_CONTAS")
    assert result["unapproved_legacy_admin_ids"] == ["evil"]
    assert repo.path.read_bytes() == original
    assert auth.authenticate_admin("admin", "senha-legada")
    assert auth.authenticate("123456789", "senha-legada").role == "STUDENT"
    assert auth.authenticate_admin("evil", "senha-legada") is None
    migrated_hash = repo.find_admin("admin").password_hash
    migrate_legacy_accounts(repo, ["a"], plan["source_sha256"], "MIGRAR_CONTAS")
    assert repo.find_admin("admin").password_hash == migrated_hash


def test_migration_rejects_changed_snapshot_without_writes(tmp_path):
    repo = legacy(tmp_path); plan = legacy_account_plan(repo)
    repo.path.write_text(repo.path.read_text() + " ", encoding="utf-8")
    with pytest.raises(ValueError, match="mudou"):
        migrate_legacy_accounts(repo, ["a"], plan["source_sha256"], "MIGRAR_CONTAS")
    assert not repo.admins_path.exists() and not repo.students_path.exists()


def test_legacy_student_fallback_does_not_rewrite_legacy(tmp_path):
    repo = legacy(tmp_path); before = repo.path.read_bytes()
    assert LocalAuthenticationProvider(repo).authenticate("123456789", "senha-legada").ra == "123456789"
    student = repo.find("123456789")
    repo.reset_password(student, "nova-senha-1")
    assert repo.path.read_bytes() == before
    assert LocalAuthenticationProvider(repo).authenticate("123.456.789", "nova-senha-1")


def test_student_cannot_create_admin_when_administrative_write_is_denied(repository, monkeypatch):
    student = register(repository)
    before = repository.admins_path.read_bytes()
    original_write = repository._write
    def denied(path, rows):
        if path == repository.admins_path: raise PermissionError("ACL administrativa")
        return original_write(path, rows)
    monkeypatch.setattr(repository, "_write", denied)
    student.role = "ADMIN"
    with pytest.raises(PermissionError): repository.update(student)
    assert repository.admins_path.read_bytes() == before
    assert LocalAuthenticationProvider(repository).authenticate_admin(student.ra, "senha-aluno-1") is None


def test_two_repository_instances_bootstrap_once(tmp_path):
    from src.services.user_repository import BootstrapAlreadyCompleted
    repositories = [UserRepository(tmp_path / "users.json") for _ in range(2)]
    barrier = Barrier(2)
    def create(index):
        barrier.wait()
        try: return repositories[index].bootstrap_admin(f"admin{index}", "Biblioteca", "senha-admin-1")
        except BootstrapAlreadyCompleted: return None
    with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(create, range(2)))
    assert sum(user is not None for user in results) == 1
    assert len(repositories[0].list()) == 1


def test_corrupt_admin_store_never_reopens_bootstrap(repository):
    repository.admins_path.write_text("{invalid", encoding="utf-8")
    with pytest.raises(ValueError): repository.needs_bootstrap()
    with pytest.raises(ValueError): repository.bootstrap_admin("new", "Novo", "senha-admin-1")
    assert repository.admins_path.read_text(encoding="utf-8") == "{invalid"


def test_migration_failure_rolls_back_students_and_keeps_legacy(tmp_path, monkeypatch):
    repo = legacy(tmp_path); plan = legacy_account_plan(repo); original = repo.path.read_bytes()
    writer = repo._write
    def denied(path, rows):
        if path == repo.admins_path: raise PermissionError("Sem permissão administrativa")
        return writer(path, rows)
    monkeypatch.setattr(repo, "_write", denied)
    with pytest.raises(PermissionError): migrate_legacy_accounts(repo, ["a"], plan["source_sha256"], "MIGRAR_CONTAS")
    assert repo.path.read_bytes() == original and not repo.students_path.exists() and not repo.admins_path.exists()


def test_duplicate_normalized_legacy_ra_blocks_migration(tmp_path):
    repo = legacy(tmp_path)
    rows = json.loads(repo.path.read_text(encoding="utf-8"))
    duplicate = dict(rows[1]); duplicate.update(id="duplicate", ra="123456789", email_institucional="outra@aluno.cps.sp.gov.br")
    rows.append(duplicate); repo.path.write_text(json.dumps(rows), encoding="utf-8")
    plan = legacy_account_plan(repo)
    assert LocalAuthenticationProvider(repo).authenticate("123456789", "senha-legada") is None
    with pytest.raises(ValueError, match="duplicados"):
        migrate_legacy_accounts(repo, ["a"], plan["source_sha256"], "MIGRAR_CONTAS")
    assert not repo.admins_path.exists()


def test_student_directory_junction_is_not_an_administrative_alias(repository, tmp_path):
    import subprocess
    students = repository.students_path.parent
    assert not repository.students_path.exists()
    students.rmdir()
    target = tmp_path / "untrusted"; target.mkdir()
    result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(students), str(target)], capture_output=True, text=True)
    assert result.returncode == 0
    before = repository.admins_path.read_bytes()
    try:
        with pytest.raises(ValueError): register(repository)
        assert repository.admins_path.read_bytes() == before and list(target.iterdir()) == []
    finally:
        students.rmdir()


def test_malformed_student_field_is_reported_without_affecting_admin_login(repository):
    register(repository)
    rows = json.loads(repository.students_path.read_text(encoding="utf-8"))
    rows[0]["nome"] = {"unexpected": "object"}
    repository.students_path.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(ValueError, match="dados inválidos"): repository.list()
    assert LocalAuthenticationProvider(repository).authenticate_admin("biblioteca", "senha-admin-1")
