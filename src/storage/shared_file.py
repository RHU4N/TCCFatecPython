"""Locks e escrita atômica em arquivos compartilhados por SMB.

Protocolo do lock: arquivo ``<alvo>.lock`` criado com O_CREAT|O_EXCL, mantido
aberto pelo dono e renovado por um heartbeat. Em SMB a criação exclusiva é
atômica no servidor; ``mtime`` não é usado para saber quem tem o lock, só para
reconhecer um dono que parou de renovar há dez minutos.

Remover qualquer uma destas proteções permite que duas estações gravem o
mesmo cadastro ao mesmo tempo, com perda silenciosa de dados.
"""

import json
import os
import platform
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


STALE_LOCK_SECONDS = 600
# Uma trava em memória por arquivo de lock: escritores do MESMO processo
# esperam bloqueados aqui (sem consultar o disco a cada 100 ms, o que causava
# inanição e TimeoutError sob disco lento — Etapa 13). O lock em arquivo
# continua serializando processos e computadores diferentes.
_process_locks = {}
_process_locks_guard = threading.Lock()


def _process_lock(lock_path):
    """Trava em memória comum a todos os usos do mesmo arquivo de lock neste processo."""
    key = os.path.normcase(os.path.abspath(str(lock_path)))
    with _process_locks_guard:
        return _process_locks.setdefault(key, threading.Lock())


# Servidor ou compartilhamento fora do ar: o Python os apresenta como FileNotFoundError.
_NETWORK_ABSENCE = {53, 67}


def strict_exists(path):
    """True/False somente quando o sistema responde; rede e permissão geram erro.

    ``Path.exists`` trata alguns erros como ausência. Aqui isso reabriria a
    configuração inicial de uma biblioteca apenas inacessível.
    """
    try:
        os.stat(path)
        return True
    except (FileNotFoundError, NotADirectoryError) as error:
        if getattr(error, "winerror", None) in _NETWORK_ABSENCE:
            raise ConnectionError("O servidor ou compartilhamento não está acessível.") from error
        return False


@contextmanager
def shared_file_lock(target, retries=30, retry_delay=.1, stale_after=STALE_LOCK_SECONDS):
    """Serializa leitura, validação e escrita entre threads, processos e estações.

    A espera pelo lock em memória usa ``retries * retry_delay``. Após adquiri-lo,
    há até ``retries`` tentativas no arquivo. Se o lock continuar ocupado,
    a operação gera ``TimeoutError``. A recuperação exige tempo sem heartbeat
    e rename atômico. Um erro de leitura não confirma abandono. O lock não é reentrante.
    """
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(str(target) + ".lock")
    token = uuid.uuid4().hex
    local = _process_lock(lock_path)
    # Um uso reentrante termina em TimeoutError com a espera limitada.
    if not local.acquire(timeout=max(retries * retry_delay, .001)):
        raise TimeoutError("Os dados estão sendo atualizados por outro computador.")
    try:
        with _file_lock(lock_path, token, retries, retry_delay, stale_after):
            yield
    finally:
        local.release()


@contextmanager
def _file_lock(lock_path, token, retries, retry_delay, stale_after):
    """Parte em arquivo do lock: criação exclusiva, registro do dono e heartbeat."""
    descriptor = None
    permission_strikes = 0
    for attempt in range(retries):
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            permission_strikes = 0
            time.sleep(retry_delay)
        except PermissionError:
            # No NTFS, abrir um lock removido ainda em DELETE_PENDING (ou sob verificação do
            # antivírus) gera acesso negado em vez de EEXIST.
            if os.name == "nt" and attempt + 1 < retries and (strict_exists(lock_path) or permission_strikes < 5):
                permission_strikes += 1
                time.sleep(min(retry_delay, .05) if retry_delay else .02)
                continue
            raise

    if descriptor is None and _recover_stale_lock(lock_path, stale_after):
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            descriptor = None

    if descriptor is None:
        raise TimeoutError("Os dados estão sendo atualizados por outro computador.")

    # A criação exclusiva já ocorreu. Se o disco/share falhar antes do fsync,
    # fecha o handle e retira somente o arquivo que acabamos de criar.
    identity = None
    try:
        identity = os.fstat(descriptor)
        payload = json.dumps({
            "token": token,
            "computerName": platform.node(),
            "processId": os.getpid(),
            "createdUtc": datetime.now(timezone.utc).isoformat(),
        }).encode("utf-8")
        if os.write(descriptor, payload) != len(payload):
            raise OSError("Não foi possível gravar o registro completo do lock.")
        os.fsync(descriptor)
    except BaseException:
        os.close(descriptor)
        try:
            if identity and os.path.samestat(identity, lock_path.stat()):
                retry_sharing_violation(lock_path.unlink)
        except OSError:
            pass  # se a origem não puder ser confirmada, aguarda expiração conservadora
        raise

    heartbeat_stop = threading.Event()
    heartbeat_interval = max(min(float(stale_after) / 3, 30), .001)
    heartbeat = threading.Thread(
        target=_heartbeat_lock,
        args=(lock_path, identity, heartbeat_stop, heartbeat_interval),
        daemon=True,
    )
    heartbeat.start()
    try:
        yield
    finally:
        heartbeat_stop.set()
        heartbeat.join(timeout=max(heartbeat_interval * 2, .1))
        os.close(descriptor)
        _remove_owned_lock(lock_path, token)


def _heartbeat_lock(lock_path, identity, stop, interval):
    """Renova a data do lock enquanto ele ainda for o arquivo que este processo criou."""
    while not stop.wait(interval):
        try:
            if not os.path.samestat(identity, lock_path.stat()):
                return
            os.utime(lock_path, None)
        except FileNotFoundError:
            return
        except OSError:
            continue  # uma falha transitória do SMB não encerra todas as renovações


def _remove_owned_lock(lock_path, token):
    """Remove o lock só se o token for o nosso; nunca o de outra estação."""
    try:
        current = json.loads(Path(lock_path).read_text(encoding="utf-8"))
        if current.get("token") == token:
            retry_sharing_violation(lambda: Path(lock_path).unlink(missing_ok=True))
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def _recover_stale_lock(lock_path, stale_after):
    """Retira um lock sem renovação. O rename garante que só uma estação o recupere."""
    try:
        if time.time() - lock_path.stat().st_mtime < stale_after:
            return False
        quarantine = lock_path.with_name(f".{lock_path.name}.{uuid.uuid4().hex}.stale")
        lock_path.replace(quarantine)
        quarantine.unlink(missing_ok=True)
        return True
    except OSError:
        return False


SHARING_RETRY_SECONDS = 3.0


def retry_sharing_violation(operation, budget=None):
    """Repete por pouco tempo uma substituição/rename enquanto outro PC lê o arquivo.

    No Windows/SMB, um leitor com o arquivo aberto faz ``os.replace`` e
    ``os.rename`` falharem com acesso negado por alguns milissegundos. Como a
    consulta não usa o lock do catálogo, quem grava precisa tolerar esses
    leitores. Uma falta real de permissão ainda falha ao fim do prazo.
    """
    deadline = time.monotonic() + (SHARING_RETRY_SECONDS if budget is None else budget)
    delay = .02
    while True:
        try:
            return operation()
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, .25)


def read_shared_text(path):
    """Tolera compartilhamento temporário sem transformar acesso negado em ausência."""
    return retry_sharing_violation(lambda: Path(path).read_text(encoding="utf-8-sig"), budget=.35)


def atomic_write_json(target, value):
    """Grava o JSON em temporário na mesma pasta, com fsync, e substitui o alvo.

    Quem lê vê sempre o arquivo anterior ou o novo, nunca um conteúdo parcial. O
    temporário precisa ficar na mesma pasta: entre volumes a troca não é atômica.
    """
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as output:
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.flush()
            os.fsync(output.fileno())
        retry_sharing_violation(lambda: temporary.replace(target))
    finally:
        temporary.unlink(missing_ok=True)
