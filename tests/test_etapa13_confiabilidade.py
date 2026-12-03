"""Etapa 13 — confiabilidade: recuperação administrativa e concorrência.

Cada teste reproduz uma falha encontrada na auditoria e trava a correção.
Sincronização determinística: latência injetada no fsync e Barrier entre threads.
"""
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from src.services import admin_recovery as recovery_module
from src.services.admin_recovery import AdminRecoveryService
from src.services.authentication import LocalAuthenticationProvider, SessionContext
from src.services.library_paths import LibraryPaths
from src.services.log_service import LogService
from src.services.login_throttle import LoginThrottle
from src.services.user_repository import UserRepository
from src.storage import shared_file
from src.storage.local_storage import LocalFolderStorage

ROOT = Path(__file__).resolve().parents[1]
EMAIL, OLD, NEW = "biblioteca@exemplo.net", "SenhaAntiga#2026", "SenhaNova#2026"


@pytest.fixture
def slow_fsync(monkeypatch):
    """Disco lento determinístico (HD externo/SMB): cada fsync custa 150 ms."""
    real = os.fsync
    monkeypatch.setattr(shared_file.os, "fsync", lambda descriptor: (time.sleep(.15), real(descriptor))[1])


# ------------------------------------------------------------- concorrência
def test_legacy_log_appends_do_not_starve_on_slow_disk(tmp_path, slow_fsync):
    """Causa raiz do teste intermitente: cada LogService tinha o próprio Lock e o
    lock em arquivo desistia após 3 s de consultas a cada 100 ms (inanição)."""
    for repetition in range(3):
        target = tmp_path / f"r{repetition}" / "legacy.jsonl"
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda index: LogService(target).event("TEST_EVENT", details=str(index)), range(20)))
        rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
        assert results.count(False) == 0
        assert sorted(int(row["details"]) for row in rows) == list(range(20))


def test_concurrent_course_writes_on_slow_disk(tmp_path, slow_fsync):
    paths = LibraryPaths(tmp_path / "Library"); paths.ensure_structure()
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    names = ["DSM", "Gestão Empresarial", "GESTAO EMPRESARIAL", "ADS", "Logística", "Eventos", "Comércio Exterior", "dsm"]
    errors = []

    def add(name):
        try:
            storage.add_course(name)
        except ValueError:
            pass  # nome já cadastrado com outra grafia: recusa esperada
        except Exception as error:  # TimeoutError seria a falha antiga
            errors.append(error)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(add, names))
    assert not errors
    assert len(storage.list_courses()) == 6


def test_cross_process_legacy_log_keeps_every_event(tmp_path):
    target = tmp_path / "legacy.jsonl"
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from src.services.log_service import LogService; "
            "from pathlib import Path; log = LogService(Path(sys.argv[2])); "
            "sys.exit(0 if all(log.event('TEST_EVENT', details=f'{sys.argv[3]}-{i}') for i in range(15)) else 1)")
    processes = [subprocess.Popen([sys.executable, "-c", code, str(ROOT), str(target), str(number)]) for number in range(3)]
    assert [process.wait(timeout=120) for process in processes] == [0, 0, 0]
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 45 and len({row["details"] for row in rows}) == 45


def test_same_thread_reentry_still_times_out_instead_of_hanging(tmp_path):
    target = tmp_path / "x.json"
    started = time.monotonic()
    with shared_file.shared_file_lock(target, retries=3, retry_delay=.05):
        with pytest.raises(TimeoutError):
            with shared_file.shared_file_lock(target, retries=3, retry_delay=.05):
                pass
    assert time.monotonic() - started < 5
    with shared_file.shared_file_lock(target, retries=3, retry_delay=.05):
        pass  # liberado corretamente


# ------------------------------------------------- recuperação administrativa
@pytest.fixture
def recovery(tmp_path):
    paths = LibraryPaths(tmp_path / "Library"); paths.ensure_structure()
    users = UserRepository(paths.users_path, courses_path=paths.courses_path)
    admin = users.bootstrap_admin(EMAIL, OLD)
    logs = paths.logs_root
    service = AdminRecoveryService(users, logger=LogService(logs), throttle=LoginThrottle())
    key = service.initialize_on_bootstrap(admin)
    auth = LocalAuthenticationProvider(users, throttle=LoginThrottle())
    return service, users, auth, key, admin, paths


def _record(service):
    return json.loads(service.path.read_text(encoding="utf-8"))


def _fail_nth_write(monkeypatch, service, failing_calls):
    """Faz a N-ésima gravação de admin_recovery.json falhar (queda/rede)."""
    real, calls = service._write_record, {"n": 0}

    def write(record):
        calls["n"] += 1
        if calls["n"] in failing_calls:
            raise OSError("queda simulada")
        return real(record)
    monkeypatch.setattr(service, "_write_record", write)


def test_crash_between_key_reservation_and_password_change_can_be_resumed(recovery, monkeypatch):
    service, users, auth, key, admin, _paths = recovery
    # Fase A grava; a senha falha; a restauração do registro também falha (queda).
    _fail_nth_write(monkeypatch, service, {2})
    monkeypatch.setattr(users, "_set_password", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("rede caiu")))
    with pytest.raises(OSError):
        service.redeem(EMAIL, key, NEW, NEW)
    monkeypatch.undo()
    assert isinstance(_record(service).get("pending"), dict)
    assert auth.authenticate_admin(EMAIL, OLD) is not None  # senha não mudou
    _user, new_key = service.redeem(EMAIL, key, NEW, NEW)  # retomada com a chave ainda não consumida
    assert new_key and auth.authenticate_admin(EMAIL, NEW) is not None
    assert "pending" not in _record(service)
    with pytest.raises(ValueError):
        service.redeem(EMAIL, key, "Outra#Senha2026", "Outra#Senha2026")  # agora consumida
    service.redeem(EMAIL, new_key, "Mais#Uma2026", "Mais#Uma2026")


def test_crash_after_password_change_consumes_key_and_never_reuses_it(recovery, monkeypatch):
    service, users, auth, key, admin, _paths = recovery
    _fail_nth_write(monkeypatch, service, {2})  # fase C falha: senha já trocada
    _user, delivered = service.redeem(EMAIL, key, NEW, NEW)
    monkeypatch.undo()
    assert delivered is None  # a chave que seria desativada não é entregue
    assert auth.authenticate_admin(EMAIL, NEW) is not None
    with pytest.raises(ValueError):
        service.redeem(EMAIL, key, "Reuso#Indevido2026", "Reuso#Indevido2026")
    assert auth.authenticate_admin(EMAIL, NEW) is not None  # a reutilização não trocou a senha
    status = service.status()  # o que a tela de Configurações mostra
    assert status["configured"] is False and status["rotated_reason"] == "interrupted_recovery"
    # A biblioteca não fica sem recuperação: quem definiu a senha entra e gera outra chave.
    session = SessionContext.for_user(users.find_admin(EMAIL))
    replacement = service.rotate(session)
    assert service.status()["configured"] and "pending" not in _record(service)
    service.redeem(EMAIL, replacement, "Depois#Rotacao2026", "Depois#Rotacao2026")


def test_password_write_failure_restores_the_unused_key(recovery, monkeypatch):
    service, users, auth, key, _admin, _paths = recovery
    monkeypatch.setattr(users, "_set_password", lambda *args, **kwargs: (_ for _ in ()).throw(PermissionError("arquivo bloqueado")))
    with pytest.raises(PermissionError):
        service.redeem(EMAIL, key, NEW, NEW)
    monkeypatch.undo()
    assert "pending" not in _record(service)
    service.redeem(EMAIL, key, NEW, NEW)  # a chave continuava válida


def test_two_simultaneous_redeems_with_one_key_succeed_once(recovery):
    service, _users, auth, key, _admin, _paths = recovery
    barrier = threading.Barrier(2)

    def attempt(password):
        barrier.wait()
        try:
            return service.redeem(EMAIL, key, password, password)[1]
        except ValueError:
            return None
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, ["Primeira#Senha2026", "Segunda#Senha2026"]))
    assert sum(result is not None for result in results) == 1
    winner = "Primeira#Senha2026" if results[0] else "Segunda#Senha2026"
    assert auth.authenticate_admin(EMAIL, winner) is not None


def test_redeem_racing_normal_password_change_keeps_consistency(recovery):
    service, users, auth, key, admin, _paths = recovery
    barrier = threading.Barrier(2)

    def recover():
        barrier.wait()
        try:
            return service.redeem(EMAIL, key, NEW, NEW)[1]
        except ValueError:
            return None

    def change():
        barrier.wait()
        try:
            users.change_password(admin.id, OLD, "Troca#Normal2026", "Troca#Normal2026")
            return True
        except ValueError:
            return False
    with ThreadPoolExecutor(2) as pool:
        recovered, changed = pool.submit(recover), pool.submit(change)
        recovered, changed = recovered.result(), changed.result()
    record = _record(service)
    assert "pending" not in record
    if recovered:  # a recuperação venceu (por último): a senha é a dela e a chave antiga foi consumida
        assert auth.authenticate_admin(EMAIL, NEW) is not None
        with pytest.raises(ValueError):
            service.redeem(EMAIL, key, "X#Reuso2026", "X#Reuso2026")
    else:  # a troca normal venceu: a chave antiga continua válida (não foi consumida)
        assert changed and auth.authenticate_admin(EMAIL, "Troca#Normal2026") is not None
        service.redeem(EMAIL, key, NEW, NEW)


def test_redeem_racing_rotation_never_leaves_two_valid_keys(recovery):
    service, users, _auth, key, admin, _paths = recovery
    session = SessionContext.for_user(admin)
    barrier = threading.Barrier(2)
    outcome = {}

    def recover():
        barrier.wait()
        try:
            outcome["recovered"] = service.redeem(EMAIL, key, NEW, NEW)[1]
        except ValueError:
            outcome["recovered"] = None

    def rotate():
        barrier.wait()
        outcome["rotated"] = service.rotate(session)
    threads = [threading.Thread(target=recover), threading.Thread(target=rotate)]
    for thread in threads: thread.start()
    for thread in threads: thread.join(60)
    with pytest.raises(ValueError):
        service.redeem(EMAIL, key, "Y#Reuso2026", "Y#Reuso2026")  # a chave original nunca volta a valer
    valid = [candidate for candidate in (outcome.get("recovered"), outcome.get("rotated")) if candidate]
    record = _record(service)
    matching = [candidate for candidate in valid if LocalAuthenticationProvider.verify_password(
        recovery_module.normalize_recovery_key(candidate), record["key_hash"], record["key_salt"])]
    assert len(matching) == 1 and "pending" not in record


def test_missing_or_corrupt_key_file_never_reopens_bootstrap(recovery):
    service, users, _auth, key, admin, paths = recovery
    service.path.write_text("{corrompido", encoding="utf-8")
    assert users.needs_bootstrap() is False and service.status()["corrupted"]
    with pytest.raises(ValueError):
        service.redeem(EMAIL, key, NEW, NEW)
    replacement = service.rotate(SessionContext.for_user(admin))
    assert list(paths.accounts_root.glob("admin_recovery.ilegivel-*.json"))  # o arquivo ilegível foi preservado
    service.path.unlink()
    assert users.needs_bootstrap() is False and not service.status()["configured"]
    assert replacement


def test_secrets_never_reach_logs(recovery):
    service, _users, _auth, key, _admin, paths = recovery
    with pytest.raises(ValueError):
        service.redeem(EMAIL, "ERRA-DAAA-AAAA-AAAA-AAAA-AAAA", NEW, NEW)
    _user, new_key = service.redeem(EMAIL, key, NEW, NEW)
    text = "".join(path.read_text(encoding="utf-8") for path in paths.logs_root.rglob("*.jsonl"))
    record = _record(service)
    for secret in (key, new_key, recovery_module.normalize_recovery_key(new_key), NEW, OLD, record["key_hash"], record["key_salt"]):
        assert secret not in text
    assert "ADMIN_RECOVERY_COMPLETED" in text and "ADMIN_RECOVERY_FAILED" in text


def test_key_generation_is_cryptographic_and_has_120_bits():
    keys = {recovery_module.generate_admin_recovery_key() for _ in range(2000)}
    assert len(keys) == 2000
    sample = next(iter(keys))
    assert len(recovery_module.normalize_recovery_key(sample)) == recovery_module.KEY_LENGTH == 24
    assert len(recovery_module.ALPHABET) == 32 and not set("0O1I") & set(recovery_module.ALPHABET)
    assert "secrets.choice" in Path(recovery_module.__file__).read_text(encoding="utf-8")


def test_bootstrap_key_write_failure_keeps_admin_and_bootstrap_closed(tmp_path, monkeypatch):
    paths = LibraryPaths(tmp_path / "Library"); paths.ensure_structure()
    users = UserRepository(paths.users_path, courses_path=paths.courses_path)
    admin = users.bootstrap_admin(EMAIL, OLD)
    service = AdminRecoveryService(users, logger=LogService(paths.logs_root))
    monkeypatch.setattr(service, "_write_record", lambda record: (_ for _ in ()).throw(PermissionError("sem acesso")))
    with pytest.raises(PermissionError):
        service.initialize_on_bootstrap(admin)
    monkeypatch.undo()
    assert users.needs_bootstrap() is False and not service.status()["configured"]
    assert service.rotate(SessionContext.for_user(admin))  # o ADMIN gera a chave depois
