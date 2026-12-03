"""Importação em lote unificada: seleção de arquivos, pasta e Entrada.

Fluxo por documento (o curso escolhido pelo operador é a única informação
obrigatória):

1. validar formato e existência;               (fora de locks)
2. calcular SHA-256 uma única vez;             (fora de locks)
3. conferir duplicidade no índice em memória (acervo, arquivados, Lixeira e
   o próprio lote) — o catálogo é lido UMA vez por lote;
4. extrair metadados no processo auxiliar do MuPDF; (fora de locks)
5. sob o lock do catálogo, por documento: reler o catálogo e a Lixeira,
   reconferir duplicidade, curso e identidade da origem,
   copiar, conferir o hash da cópia e gravar metadata.json;
6. registrar o resultado e seguir para o próximo documento.

Falhas individuais não interrompem o lote. O cancelamento só acontece entre
etapas seguras: um documento nunca fica parcialmente cadastrado e as origens
selecionadas nunca são apagadas (a cópia operacional da Entrada só é
removida quando o fluxo autoriza e depois de conferida).
"""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from src.services.document_handlers import LEGACY_DOC_MESSAGE, SUPPORTED_EXTENSIONS
from src.services.hash_service import compute_sha256
from src.storage.local_storage import DuplicateDocument, LocalFolderStorage
from src.storage.path_safety import reject_links
from src.storage.shared_file import shared_file_lock

INTEGRADO, REVISAO, DUPLICADO, DUPLICADO_LIXEIRA, DUPLICADO_LOTE = "INTEGRADO", "REVISAO", "DUPLICADO", "DUPLICADO_LIXEIRA", "DUPLICADO_LOTE"
INVALIDO, ERRO, CANCELADO = "INVALIDO", "ERRO", "CANCELADO"
STATUS_LABELS = {
    INTEGRADO: "Integrado", REVISAO: "Revisão necessária", DUPLICADO: "Já está no acervo",
    DUPLICADO_LIXEIRA: "Está na Lixeira", DUPLICADO_LOTE: "Repetido no lote", INVALIDO: "Arquivo inválido",
    ERRO: "Falha", CANCELADO: "Cancelado",
}
STAGES = ("Lendo documento", "Conferindo duplicidade", "Extraindo informações", "Salvando no acervo", "Gerando visualização do DOCX")
RETRYABLE = {ERRO, CANCELADO}


@dataclass(frozen=True)
class ImportRequest:
    """Pedido de um documento. ``record_id`` fixa o ID quando o lote tem diário."""
    source: Path
    course: str = ""
    group: str = ""
    remove_source: bool = False  # somente cópia operacional da Entrada, com autorização
    expected_digest: str = ""
    record_id: str = ""


@dataclass(frozen=True)
class ImportOutcome:
    """Resultado de um documento; ``warnings`` são avisos que não impedem o cadastro."""
    request: ImportRequest
    status: str
    message: str = ""
    tcc_id: str = ""
    title: str = ""
    warnings: tuple = ()
    digest: str = ""
    trash_id: str = ""

    @property
    def retryable(self):
        return self.status in RETRYABLE


@dataclass
class BatchSummary:
    outcomes: list = field(default_factory=list)
    elapsed: float = 0.0
    catalog_reads: int = 0

    def count(self, *statuses):
        return sum(outcome.status in statuses for outcome in self.outcomes)

    @property
    def counts(self):
        return {status: self.count(status) for status in STATUS_LABELS}


def collect_documents(paths, include_subfolders=True):
    """Arquivos de uma seleção mista (arquivos e pastas), sem seguir links.

    Retorna [(arquivo, grupo)], grupo = pasta de origem relativa à pasta
    selecionada (vazio para arquivos escolhidos diretamente).
    """
    found, seen = [], set()
    for raw in paths:
        path = Path(raw)
        try:
            if path.is_symlink():
                continue
            if path.is_file():
                key = os.path.normcase(str(path.absolute()))
                if key not in seen:
                    seen.add(key)
                    found.append((path, ""))
                continue
            if not path.is_dir():
                continue
        except OSError:
            continue
        for current, folders, files in os.walk(path, followlinks=False):
            folders[:] = sorted(folder for folder in folders if not folder.startswith(".")
                                and not Path(current, folder).is_symlink()) if include_subfolders else []
            for name in sorted(files, key=str.casefold):
                candidate = Path(current, name)
                if name.startswith(("~$", ".")) or candidate.suffix.casefold() not in SUPPORTED_EXTENSIONS | {".doc"}:
                    continue
                key = os.path.normcase(str(candidate.absolute()))
                if key in seen or candidate.is_symlink():
                    continue
                seen.add(key)
                relative = Path(current).relative_to(path)
                group = path.name if str(relative) == "." else f"{path.name}/{relative.as_posix()}"
                found.append((candidate, group))
    return found


class CatalogIndex:
    """Índice temporário em memória (o filesystem continua a fonte de verdade).

    O índice inicial evita extrações desnecessárias. A decisão de gravar usa
    uma leitura nova sob lock: mtime de diretório não é uma revisão confiável
    em SMB e não detecta alterações de metadata.json dentro de pastas antigas.
    """

    def __init__(self, service):
        self.service = service
        self.storage = getattr(service, "storage", None)
        self.hashes = {}   # sha256 -> (origem, título, id)
        self.ids, self.names = set(), set()
        self.batch = {}    # sha256 -> nome do arquivo importado neste lote
        self.reads = 0

    def build(self):
        """Carrega uma vez os hashes, IDs e nomes existentes."""
        snapshot = getattr(self.storage, "content_snapshot", None)
        if callable(snapshot) and callable(getattr(type(self.storage), "catalog_transaction", None)):
            # Mesma conferência central do armazenamento (enumeração completa
            # das pastas, releitura só do que mudou), sob o lock do catálogo.
            with self.storage.catalog_transaction():
                rows, trash_rows, invalid = snapshot()
            self.reads += 1
            if invalid:
                raise OSError("Há metadados inválidos no acervo; confira a integridade antes de importar.")
            for item in rows:
                self._add_record(item)
            self._add_trash(trash_rows)
            return self
        if self.storage is not None and hasattr(self.storage, "refresh"):
            items = self.storage.refresh()
        else:
            items = self.storage.list_tccs() if self.storage is not None and hasattr(self.storage, "list_tccs") else self.service.list()
        self.reads += 1
        for item in items or []:
            self._add_record(item)
        self._load_trash()
        return self

    def _add_record(self, item, origin=None):
        digest = str(getattr(item, "sha256", "") or "").casefold()
        status = str(getattr(item, "status", "") or "").upper()
        if digest:
            self.hashes[digest] = (origin or {"ARQUIVADO": "arquivado", "REVISAO": "revisao"}.get(status, "acervo"),
                                   getattr(item, "titulo", ""), getattr(item, "id", ""))
        if getattr(item, "id", ""):
            self.ids.add(item.id)
        if getattr(item, "nome_arquivo_original", ""):
            self.names.add(item.nome_arquivo_original.casefold())

    def _load_trash(self):
        lister = getattr(self.storage, "list_trash", None)
        if lister is None:
            return
        self._add_trash(lister())

    def _add_trash(self, rows):
        for row in rows or []:
            if row.get("ilegivel") or row.get("integridade") == "ilegivel":
                raise OSError("Não foi possível conferir a duplicidade na Lixeira; verifique os registros ilegíveis.")
            digest = str(row.get("sha256") or "").casefold()
            if digest:
                self.hashes.setdefault(digest, ("lixeira", row.get("titulo", ""), row.get("trash_id", "")))

    def refresh_changes(self):
        """Reconfere a fonte de verdade sob catalog lock, sem confiar em mtime.

        A leitura estrita aborta em rede/permissão incompleta. O custo extra
        por commit é deliberado: um índice desatualizado não autoriza importar.
        """
        self.hashes.clear()
        self.ids.clear()
        self.names.clear()
        self.build()
        invalid = getattr(self.storage, "last_scan_invalid", None)
        if isinstance(invalid, list) and invalid:
            raise OSError("Há metadados inválidos no acervo; confira a integridade antes de importar.")

    def find(self, digest):
        """(origem, título, id) do mesmo conteúdo no lote, acervo ou Lixeira, ou None."""
        digest = digest.casefold()
        if digest in self.batch:
            return ("lote", self.batch[digest], "")
        return self.hashes.get(digest)

    def committed(self, tcc, source_name):
        self._add_record(tcc)
        self.batch[str(tcc.sha256).casefold()] = source_name


class BatchImportService:
    """Motor único de importação. ``hasher`` e ``lock_path`` só mudam em testes e integrações."""
    def __init__(self, tcc_service, hasher: Callable = None, lock_path=None):
        self.service = tcc_service
        self.hasher = hasher or compute_sha256
        self.lock_path = lock_path

    @property
    def logger(self):
        return self.service.logger

    def _catalog_lock(self):
        storage = getattr(self.service, "storage", None)
        if callable(getattr(type(storage), "catalog_transaction", None)):
            return storage.catalog_transaction()
        path = getattr(storage, "catalog_lock_path", None)
        if path is None:
            if self.lock_path is None:
                raise RuntimeError("Lock do catálogo indisponível.")
            path = Path(self.lock_path)
        return shared_file_lock(path)

    def _courses(self):
        """Valida e normaliza cursos escolhidos: só cursos cadastrados e ativos."""
        catalog = getattr(self.service, "course_catalog", None)
        try:
            rows = catalog.list() if catalog is not None else []
        except (OSError, ValueError):
            rows = []
        return catalog, rows

    def _check_course(self, course, catalog, rows):
        """(curso canônico, problema). Só cursos cadastrados e ativos são aceitos."""
        if not course or not rows:
            return course, ""
        row = catalog.resolve(course, rows)
        if row is None:
            return course, "Curso não cadastrado em Administração > Cursos."
        if not row.get("active", True):
            return course, f"O curso {row['nome']} está desativado. Ative-o ou escolha outro curso."
        return row["nome"], ""

    def run(self, requests, session, progress=None, should_cancel=None, is_session_valid=None) -> BatchSummary:
        """Processa os pedidos em ordem (somente ADMIN).

        ``progress(posição, total, etapa, resultado, pedido)`` é chamado na thread do
        lote; a interface deve recebê-lo por sinal enfileirado. ``should_cancel`` e
        ``is_session_valid`` são consultados antes de cada etapa que grava.
        """
        if getattr(session, "role", "") != "ADMIN":
            self.logger.event("BLOCKED_ACTION", action="BATCH_IMPORT")
            raise PermissionError("Esta ação exige perfil de administrador.")
        should_cancel = should_cancel or (lambda: False)
        is_session_valid = is_session_valid or (lambda: True)
        started = time.perf_counter()
        requests = list(requests)
        summary = BatchSummary()
        index = CatalogIndex(self.service).build()
        catalog, rows = self._courses()
        try:
            self.logger.event("BATCH_IMPORT_STARTED", details=f"total={len(requests)}")
        except Exception:
            pass
        total = len(requests)
        for position, request in enumerate(requests, 1):
            if not is_session_valid():
                summary.outcomes.extend(
                    ImportOutcome(item, CANCELADO, "Sessão encerrada antes do processamento deste arquivo.")
                    for item in requests[position - 1:]
                )
                if progress:
                    progress(total, total, "Cancelado", None, request)
                break
            if should_cancel():
                summary.outcomes.extend(ImportOutcome(item, CANCELADO, "Cancelado antes do início.") for item in requests[position - 1:])
                if progress:
                    progress(total, total, "Cancelado", None, request)
                break
            outcome = self._process(
                request,
                position,
                total,
                index,
                catalog,
                rows,
                progress,
                lambda: should_cancel() or (not is_session_valid()),
                is_session_valid=is_session_valid,
            )
            summary.outcomes.append(outcome)
            if progress:
                progress(position, total, STATUS_LABELS[outcome.status], outcome, request)
        summary.elapsed = time.perf_counter() - started
        summary.catalog_reads = index.reads
        counts = ", ".join(f"{key.lower()}={value}" for key, value in summary.counts.items() if value)
        try:
            self.logger.event("BATCH_IMPORT_FINISHED", details=f"total={total} {counts} tempo={summary.elapsed:.1f}s")
        except Exception:
            pass
        return summary

    def _process(self, request, position, total, index, catalog, rows, progress, should_cancel, is_session_valid=None):
        """Um documento, da leitura ao cadastro. Falhas viram resultado, não exceção."""
        is_session_valid = is_session_valid or (lambda: True)
        source = Path(request.source)

        def stage(name):
            if progress:
                progress(position, total, name, None, request)

        stage(STAGES[0])
        if request.record_id and request.expected_digest:
            found = index.hashes.get(request.expected_digest)
            if found and found[2] == request.record_id:
                return self._duplicate_outcome(request, request.expected_digest, found)
        suffix = source.suffix.casefold()
        if suffix == ".doc":
            self._log("UNSUPPORTED_DOCUMENT", source, LEGACY_DOC_MESSAGE)
            return ImportOutcome(request, INVALIDO, LEGACY_DOC_MESSAGE)
        if suffix not in SUPPORTED_EXTENSIONS:
            return ImportOutcome(request, INVALIDO, "Formato não suportado. Selecione PDF ou DOCX.")
        course, problem = self._check_course(request.course, catalog, rows)
        if problem:
            return ImportOutcome(request, ERRO, problem)
        try:
            reject_links(source)
            info = source.stat()
            if not source.is_file():
                raise FileNotFoundError
            if info.st_size == 0:
                return ImportOutcome(request, INVALIDO, "Arquivo vazio (0 bytes).")
            identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
            stage(STAGES[1])
            digest = self.hasher(source)
        except FileNotFoundError:
            return ImportOutcome(request, ERRO, "Arquivo não encontrado.")
        except (OSError, ValueError) as error:
            return ImportOutcome(request, ERRO, f"Não foi possível ler o arquivo: {error}")
        if request.expected_digest and digest != request.expected_digest:
            return ImportOutcome(request, ERRO, "O arquivo mudou desde a seleção. Selecione a versão atual em um novo lote.")
        duplicate = self._duplicate(request, digest, index)
        if duplicate:
            return duplicate
        if not is_session_valid():
            return ImportOutcome(request, CANCELADO, "Sessão encerrada antes da extração.", digest=digest)
        if should_cancel():
            return ImportOutcome(request, CANCELADO, "Cancelado antes da extração.", digest=digest)
        stage(STAGES[2])
        metadata = None
        try:
            if hasattr(self.service, "prepare_metadata"):
                metadata = self.service.prepare_metadata(source, course)
        except ValueError as error:
            return ImportOutcome(request, INVALIDO, str(error) or "Documento inválido.", digest=digest)
        except Exception as error:
            name = type(error).__name__
            if name in {"BrokenProcessPool", "DocumentRuntimeRestarted", "DocumentRuntimeUnavailable"}:
                return ImportOutcome(request, ERRO, "O leitor de documentos foi reiniciado durante este arquivo. Tente novamente.", digest=digest)
            return ImportOutcome(request, ERRO, str(error) or name, digest=digest)
        if not is_session_valid():
            return ImportOutcome(request, CANCELADO, "Sessão encerrada antes de salvar; nada foi gravado.", digest=digest)
        if should_cancel():
            return ImportOutcome(request, CANCELADO, "Cancelado antes de salvar; nada foi gravado.", digest=digest)
        stage(STAGES[3])
        try:
            with self._catalog_lock():
                if should_cancel() or not is_session_valid():
                    return ImportOutcome(request, CANCELADO, "Cancelado antes de salvar; nada foi gravado.", digest=digest)
                # LocalFolderStorage reconfere acervo e Lixeira na própria
                # transação de gravação. Adaptadores sem essa garantia usam o índice.
                central_check = isinstance(index.storage, LocalFolderStorage)
                if not central_check:
                    index.refresh_changes()
                    duplicate = self._duplicate(request, digest, index)
                    if duplicate:
                        return duplicate
                if catalog is not None and course:
                    course, problem = self._check_course(course, catalog, catalog.list())
                    if problem:
                        return ImportOutcome(request, ERRO, problem, digest=digest)
                current = source.stat()
                if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) != identity:
                    return ImportOutcome(request, ERRO, "O arquivo mudou durante a importação; nada foi salvo.", digest=digest)
                same_name = source.name.casefold() in index.names
                ident = request.record_id or str(uuid.uuid4())
                while ident in index.ids:
                    if request.record_id:
                        raise ValueError("O identificador deste item já está ocupado no acervo.")
                    ident = str(uuid.uuid4())
                if metadata is None:
                    tcc = self.service.add_prevalidated(source, digest, selected_course=course, ident=ident)
                else:
                    try:
                        import inspect
                        accepts_validated = "validated" in inspect.signature(self.service.commit_prevalidated).parameters
                    except (TypeError, ValueError):
                        accepts_validated = False
                    if accepts_validated:
                        tcc = self.service.commit_prevalidated(source, digest, metadata, ident=ident, validated=True)
                    else:
                        tcc = self.service.commit_prevalidated(source, digest, metadata, ident=ident)
                if central_check:
                    index.reads += 1
                    same_name = getattr(tcc, "same_name_warning", same_name)
                index.committed(tcc, source.name)
        except DuplicateDocument as error:
            index.reads += 1
            return self._duplicate_outcome(request, digest, (error.origin, error.title, error.ident))
        except ValueError as error:
            return ImportOutcome(request, INVALIDO if "inválido" in str(error).casefold() else ERRO, str(error), digest=digest)
        except Exception as error:
            return ImportOutcome(request, ERRO, str(error) or type(error).__name__, digest=digest)
        warnings = []
        if same_name:
            warnings.append("Mesmo nome original com hash diferente.")
            self._log("TCC_IMPORT_WARNING", source, warnings[-1], tcc)
        evidence = getattr(tcc, "evidencias_metadados", {}) or {}
        divergence = (evidence.get("curso") or {}).get("divergencia") if isinstance(evidence, dict) else ""
        if divergence:
            warnings.append(divergence)
        if request.remove_source:
            removal = self._remove_entry_copy(source, identity, digest, tcc)
            if removal:
                warnings.append(removal)
        if suffix == ".docx" and hasattr(self.service, "ensure_preview") and not should_cancel() and is_session_valid():
            # O cadastro já está publicado: a conversão é um complemento e não muda o resultado.
            stage(STAGES[4])
            notice = self.service.ensure_preview(tcc)
            if notice:
                warnings.append(notice)
        status = REVISAO if getattr(tcc, "status", "") == "REVISAO" else INTEGRADO
        return ImportOutcome(request, status, " ".join(warnings), tcc.id, getattr(tcc, "titulo", ""), tuple(warnings), digest)

    @staticmethod
    def _duplicate(request, digest, index):
        found = index.find(digest)
        if not found:
            return None
        return BatchImportService._duplicate_outcome(request, digest, found)

    @staticmethod
    def _duplicate_outcome(request, digest, found):
        """Resultado de duplicidade; o próprio item de um lote retomado conta como concluído."""
        origin, title, ident = found
        label = f'"{title}"' if title else "um documento sem título"
        if request.record_id and request.record_id == ident and origin not in {"lote", "lixeira"}:
            status = REVISAO if origin == "revisao" else INTEGRADO
            return ImportOutcome(request, status, "Cadastro anterior confirmado no acervo.", ident, title, digest=digest)
        if origin == "lote":
            return ImportOutcome(request, DUPLICADO_LOTE, f"Mesmo conteúdo de {title} neste lote; não foi importado de novo.", digest=digest)
        if origin == "lixeira":
            return ImportOutcome(request, DUPLICADO_LIXEIRA, f"Este documento está na Lixeira ({label}). Para reutilizá-lo, restaure-o pela aba Lixeira.",
                                 digest=digest, trash_id=ident)
        where = "arquivado no acervo" if origin == "arquivado" else "no acervo"
        return ImportOutcome(request, DUPLICADO, f"Este documento já está cadastrado ({label}, {where}).", ident, title, digest=digest)

    def _remove_entry_copy(self, source, identity, digest, tcc):
        """Remove a cópia operacional da Entrada após conferir o cadastro."""
        storage = getattr(self.service, "storage", None)
        try:
            if storage is None or not hasattr(storage, "get_document_source"):
                return "Arquivo de Entrada preservado (conferência indisponível)."
            stored = storage.get_document_source(tcc)
            metadata = json.loads((Path(stored).parent / "metadata.json").read_text(encoding="utf-8-sig"))
            if metadata.get("id") != tcc.id or str(metadata.get("sha256", "")).casefold() != digest.casefold():
                return "Arquivo de Entrada preservado: o cadastro não confere."
            if compute_sha256(stored).casefold() != digest.casefold():
                return "Arquivo de Entrada preservado: a cópia no acervo não confere com o SHA-256."
            current = source.stat()
            if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) != identity:
                return "Arquivo de Entrada preservado: ele mudou durante a importação."
            source.unlink()
            return ""
        except (OSError, ValueError) as error:
            return f"Importado, mas o arquivo de Entrada não pôde ser removido: {error}"

    def _log(self, event, source, details, tcc=None):
        try:
            if tcc is not None:
                self.logger.event(event, tcc, details=details)
            else:
                self.logger.event(event, source_name=Path(source).name, details=details)
        except Exception:
            pass
