"""Diário dos lotes de importação, para retomar após interrupção (só ADMIN).

Dados/lotes/<UUID>/ guarda o plano (lote.json), um arquivo de situação por
item e as marcas concluido.json ou encerrado.json. Cada item já nasce com o ID
que terá no acervo: retomar um lote nunca duplica o que chegou a ser gravado.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4

from src.services.batch_import_service import (
    CANCELADO, ERRO, STATUS_LABELS, BatchSummary, ImportOutcome, ImportRequest,
)
from src.services.hash_service import compute_sha256
from src.storage.path_safety import controlled_path, reject_links
from src.storage.shared_file import atomic_write_json, strict_exists


PENDING = "PENDENTE"
PROCESSING = "PROCESSANDO"
UNFINISHED = {PENDING, PROCESSING, CANCELADO, ERRO}


class BatchInUse(ValueError):
    """Outra estação está executando este lote."""
    def __init__(self):
        super().__init__("Este lote está em uso em outra estação. Aguarde e atualize a lista.")


@contextmanager
def _owner(path):
    """Posse exclusiva do lote enquanto o arquivo estiver aberto."""
    # O sistema ou o servidor libera este lock quando o arquivo fecha, até se o processo
    # for encerrado à força. O arquivo permanece para que todos usem o mesmo.
    with path.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise BatchInUse() from error
            raise
        yield


def _now():
    return datetime.now(timezone.utc).isoformat()


def _read(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def _identity(source):
    """Identidade da origem (volume, arquivo, tamanho e data) para detectar troca."""
    info = reject_links(source).stat()
    if not source.is_file():
        raise FileNotFoundError
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


class ImportJournal:
    """Cria, lista, executa e encerra lotes registrados."""
    def __init__(self, storage):
        self.root = storage.journal_root.parent / "lotes"

    @staticmethod
    def new_id():
        return str(uuid4())

    @staticmethod
    def _admin(session):
        if getattr(session, "role", "") != "ADMIN":
            raise PermissionError("Esta ação exige perfil de administrador.")

    def _folder(self, batch_id):
        if str(UUID(batch_id)) != batch_id:
            raise ValueError("Identificador de lote inválido.")
        return controlled_path(self.root, batch_id)

    @staticmethod
    def _status_path(folder, index):
        return controlled_path(folder, f"{index:06d}.json")

    def _load(self, folder):
        """(plano, itens, encerrado). Qualquer inconsistência invalida o lote inteiro."""
        try:
            data = _read(controlled_path(folder, "lote.json"))
            if (not isinstance(data, dict) or data.get("version") != 1 or data.get("id") != folder.name
                    or data.get("mode") not in {"manual", "entrada"} or not isinstance(data.get("items"), list)):
                raise ValueError("Formato do lote não reconhecido.")
            datetime.fromisoformat(str(data["created"]))
            closed = strict_exists(controlled_path(folder, "encerrado.json"))
            items = []
            for index, item in enumerate(data["items"]):
                if not isinstance(item, dict):
                    raise ValueError("Item inválido no lote.")
                source, digest, ident = Path(item["source"]), item.get("digest", "") or "", item["id"]
                if not isinstance(item.get("course"), str) or not isinstance(item.get("group"), str):
                    raise ValueError("Dados do item inválidos no lote.")
                if not source.is_absolute() or str(UUID(ident)) != ident or (
                    digest and (not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest))
                ):
                    raise ValueError("Origem registrada inválida. Selecione o arquivo em um novo lote.")
                request = ImportRequest(source, item["course"], item["group"],
                                        data["mode"] == "entrada" and bool(item.get("remove", False)), digest, ident)
                try:
                    state = _read(self._status_path(folder, index))
                except FileNotFoundError:
                    state = {"status": ERRO if item.get("error") else PENDING, "message": str(item.get("error") or "")}
                if not isinstance(state, dict) or state.get("status") not in set(STATUS_LABELS) | {PENDING, PROCESSING}:
                    raise ValueError("Situação de item inválida no diário de importação.")
                items.append(ImportOutcome(request, state["status"], str(state.get("message", "") or ""),
                                           str(state.get("tcc_id", "") or ""), digest=str(state.get("digest", "") or ""),
                                           trash_id=str(state.get("trash_id", "") or "")))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError, OSError) as error:
            raise ValueError("Registro de lote corrompido ou ilegível.") from error
        return data, items, closed

    def get(self, batch_id, session):
        self._admin(session)
        folder = self._folder(batch_id)
        with _owner(controlled_path(folder, "uso.lock")):
            return self._load(folder)

    def interrupted(self, session):
        """[(criação, id, restantes, total)] dos lotes que podem ser retomados."""
        self._admin(session)
        root = reject_links(self.root)
        if not strict_exists(root):
            return []
        found = []
        for folder in root.iterdir():
            try:
                if str(UUID(folder.name)) != folder.name:
                    continue
            except ValueError:
                continue
            if any(strict_exists(controlled_path(folder, name)) for name in ("concluido.json", "encerrado.json")):
                continue
            if not strict_exists(controlled_path(folder, "lote.json")):
                continue
            try:
                data, items, closed = self.get(folder.name, session)
            except (BatchInUse, ValueError, OSError):
                continue
            remaining = sum(item.status in UNFINISHED for item in items)
            if remaining and not closed:
                found.append((data["created"], data["id"], remaining, len(items)))
        return sorted(found, reverse=True)

    def close(self, batch_id, session):
        """Encerra o lote sem continuar; o que já foi cadastrado permanece."""
        self._admin(session)
        folder = self._folder(batch_id)
        with _owner(controlled_path(folder, "uso.lock")):
            self._load(folder)
            atomic_write_json(controlled_path(folder, "encerrado.json"), {"updated": _now()})

    def _create(self, folder, requests, mode):
        items = []
        for request in requests:
            source = Path(request.source).absolute()
            identity, problem = None, ""
            try:
                identity = _identity(source)
            except (OSError, ValueError):
                problem = "Não foi possível conferir a origem. Selecione o arquivo novamente em um novo lote."
            items.append({"id": self.new_id(), "source": str(source), "identity": identity, "course": request.course,
                          "group": request.group, "remove": mode == "entrada" and request.remove_source, "error": problem})
        atomic_write_json(controlled_path(folder, "lote.json"), {"version": 1, "id": folder.name, "created": _now(),
                                                                "mode": mode, "items": items})

    def _fingerprint(self, folder, data, cancel):
        """Grava o SHA-256 de cada origem antes de importar.

        Se a origem mudar depois, o item é recusado em vez de importar outra versão.
        Mídia ausente continua pendente, para ser retomada quando reconectada.
        """
        changed = False
        for item in data["items"]:
            if cancel():
                break
            if item.get("digest") or item["error"]:
                continue
            source = Path(item["source"])
            try:
                if _identity(source) != item["identity"]:
                    raise ValueError
                digest = compute_sha256(source)
                if _identity(source) != item["identity"]:
                    raise ValueError
            except FileNotFoundError:
                # Continua pendente para quando a mesma mídia for reconectada.
                continue
            except OSError:
                continue
            except ValueError:
                item["error"] = "A origem mudou desde a seleção. Selecione a versão atual em um novo lote."
            else:
                item["digest"] = digest
            changed = True
        if changed:
            atomic_write_json(controlled_path(folder, "lote.json"), data)

    def run(self, batch_id, session, runner, progress, cancel, *, mode, requests=None):
        """Executa ou retoma o lote, gravando a situação de cada item antes e depois.

        ``requests`` cria um lote novo; None retoma o existente. ``runner`` é o motor
        de importação (manual ou Entrada) e ``cancel`` é consultado entre itens.
        """
        self._admin(session)
        folder = self._folder(batch_id)
        if requests is not None:
            folder.mkdir(parents=True, exist_ok=False)
        started = perf_counter()
        with _owner(controlled_path(folder, "uso.lock")):
            if requests is not None:
                self._create(folder, requests, mode)
            data, items, closed = self._load(folder)
            if closed or data["mode"] != mode:
                raise ValueError("Este lote foi encerrado ou pertence a outro modo de importação.")
            self._fingerprint(folder, data, cancel)
            data, items, _ = self._load(folder)
            indexes = [i for i, item in enumerate(items) if item.status in UNFINISHED and item.request.expected_digest]
            attempted = set()

            def store(index, outcome):
                atomic_write_json(self._status_path(folder, index), {"status": outcome.status, "updated": _now(),
                    "message": outcome.message, "tcc_id": outcome.tcc_id, "digest": outcome.digest, "trash_id": outcome.trash_id})
                items[index] = outcome

            def checkpoint(position, total, stage, outcome, request):
                index = indexes[position - 1]
                if outcome is not None:
                    store(index, outcome)
                elif stage != "Cancelado" and index not in attempted:
                    attempted.add(index)
                    store(index, ImportOutcome(request, PROCESSING))
                progress(index + 1, len(items), stage, outcome, request)

            result = runner([items[i].request for i in indexes], checkpoint, cancel) if indexes else BatchSummary()
            for index, outcome in zip(indexes, result.outcomes):
                if items[index] != outcome:
                    store(index, outcome)
            for index, item in enumerate(items):
                updated_error = data["items"][index].get("error", "")
                if item.status in UNFINISHED and not item.request.expected_digest and updated_error:
                    store(index, ImportOutcome(item.request, ERRO, str(updated_error)))
                elif item.status == PENDING:
                    store(index, ImportOutcome(item.request, CANCELADO if cancel() else ERRO,
                          "Cancelado antes do início." if cancel() else "Origem indisponível. Confira se o arquivo foi removido ou renomeado e reconecte a mídia antes de retomar."))
            if all(item.status not in UNFINISHED for item in items):
                atomic_write_json(controlled_path(folder, "concluido.json"), {"updated": _now()})
            return BatchSummary(items, perf_counter() - started, result.catalog_reads)
