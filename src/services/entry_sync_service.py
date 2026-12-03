"""Importação dos documentos depositados em Entrada/, com o mesmo motor do lote.

O nome da pasta só SUGERE o curso. A cópia em Entrada é removida apenas
quando autorizado e depois de conferido o cadastro gravado.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from src.services.hash_service import compute_sha256
from src.services.document_handlers import SUPPORTED_EXTENSIONS, handler_for
from src.storage.shared_file import shared_file_lock
from src.storage.path_safety import controlled_path, iter_controlled_files


@dataclass(frozen=True)
class EntrySyncItem:
    """Resultado de um arquivo, nos nomes históricos (IMPORTADO, REVISAR...)."""
    source: Path
    course: str
    status: str
    message: str = ""
    tcc_id: str = ""


@dataclass(frozen=True)
class EntrySyncSummary:
    """Totais de uma sincronização."""
    items: tuple[EntrySyncItem, ...]

    @property
    def added(self):
        return sum(item.status in {"IMPORTADO", "REVISAR"} for item in self.items)

    @property
    def duplicates(self):
        return sum(item.status == "DUPLICADO" for item in self.items)

    @property
    def failures(self):
        return sum(item.status == "ERRO" for item in self.items)

    @property
    def review(self):
        return sum(item.status == "REVISAR" for item in self.items)


def get_entry_course(entry_root: Path, source: Path) -> str:
    """Primeira pasta dentro de Entrada ou "SemCurso"; recusa arquivos de fora dela."""
    root = Path(entry_root).absolute()
    candidate = Path(source).absolute()
    try:
        relative = candidate.relative_to(root)
        controlled_path(root, relative)
    except ValueError as error:
        raise ValueError("O arquivo informado não pertence a Entrada.") from error
    if not relative.parts or relative.parts[0] == "..":
        raise ValueError("O arquivo informado não pertence a Entrada.")
    return relative.parts[0] if len(relative.parts) > 1 else "SemCurso"


STATUS_MAP = {"INTEGRADO": "IMPORTADO", "REVISAO": "REVISAR", "DUPLICADO": "DUPLICADO", "DUPLICADO_LIXEIRA": "DUPLICADO",
              "DUPLICADO_LOTE": "DUPLICADO", "INVALIDO": "ERRO", "ERRO": "ERRO", "CANCELADO": "CANCELADO"}


def entry_groups(entry_root, files):
    """Agrupa arquivos pela primeira pasta dentro de Entrada ("" = raiz).

    O nome da pasta pode SUGERIR um curso, mas nunca confirma curso, ano ou
    semestre: a associação grupo -> curso é sempre do operador.
    """
    root = Path(entry_root).absolute()
    groups = {}
    for path in files:
        relative = Path(path).absolute().relative_to(root)
        groups.setdefault(relative.parts[0] if len(relative.parts) > 1 else "", []).append(Path(path))
    return groups


class EntrySyncService:
    """Localiza os pendentes e os importa sob um lock próprio da Entrada."""
    def __init__(self, tcc_service, entry_root, import_lock_path):
        self.tcc_service = tcc_service
        self.entry_root = Path(entry_root).absolute()
        self.import_lock_path = Path(import_lock_path).absolute()

    def pending_files(self):
        if not self.entry_root.is_dir():
            return []
        return sorted((path for path in iter_controlled_files(self.entry_root)
                       if path.suffix.casefold() in SUPPORTED_EXTENSIONS | {".doc"} and not path.name.startswith(("~$", "."))),
                      key=lambda path: str(path).casefold())

    def count_pending_entry_files(self, limit=10_000) -> int:
        """Contagem limitada, para não varrer pastas enormes na abertura."""
        if not self.entry_root.is_dir():
            return 0
        count = 0
        for path in iter_controlled_files(self.entry_root):
            if not path.name.startswith(("~$", ".")) and path.suffix.casefold() in SUPPORTED_EXTENSIONS | {".doc"}:
                count += 1
                if count > limit:
                    return limit + 1
        return count

    def pending_groups(self):
        """{grupo: quantidade} para a associação coletiva de cursos."""
        return {group: len(files) for group, files in entry_groups(self.entry_root, self.pending_files()).items()}

    def sync(self, session, progress: Callable[[int, int, EntrySyncItem], None] | None = None,
             course_map: dict | None = None, remove_imported: bool = True, should_cancel=None) -> EntrySyncSummary:
        """Importa a Entrada com o mesmo motor da importação manual.

        course_map: {grupo: curso}. Grupos sem curso ficam na Entrada. Sem
        course_map (modo legado), o curso vem do documento e vai para revisão
        se não puder ser confirmado.
        remove_imported: remove a cópia operacional de Entrada após conferir
        cadastro, metadata.json, SHA-256 da cópia e identidade da origem.
        """
        from src.services.batch_import_service import ImportRequest
        if getattr(session, "role", "") != "ADMIN":
            self.tcc_service.logger.event("BLOCKED_ACTION", action="ENTRY_SYNC")
            raise PermissionError("Esta ação exige perfil de administrador.")
        self.entry_root.mkdir(parents=True, exist_ok=True)
        # O lock da Entrada evita que dois computadores processem os mesmos arquivos.
        with shared_file_lock(self.import_lock_path):
            pending = self.pending_files()
            requests = []
            for source in pending:
                try:
                    group = get_entry_course(self.entry_root, source)
                except ValueError:
                    continue
                key = "" if group == "SemCurso" else group
                if course_map is not None and not course_map.get(key):
                    continue
                course = course_map.get(key, "") if course_map is not None else ""
                requests.append(ImportRequest(source, course, key, remove_source=remove_imported))

            def relay(index, total, stage, outcome, request):
                if progress is None:
                    return
                if outcome is None:
                    progress(index, total, EntrySyncItem(request.source, request.group or "SemCurso", "PROCESSANDO", stage))
                else:
                    progress(index, total, self._item(outcome))

            result = self._run(requests, session, relay, should_cancel)
        summary = EntrySyncSummary(tuple(self._item(outcome) for outcome in result.outcomes))
        self.tcc_service.logger.event(
            "ENTRY_SYNC_FINISHED",
            details=f"total={len(summary.items)} added={summary.added} duplicates={summary.duplicates} failures={summary.failures} review={summary.review}",
        )
        return summary

    def _run(self, requests, session, progress, should_cancel, is_session_valid=None):
        from src.services.batch_import_service import BatchImportService
        batch = BatchImportService(self.tcc_service, hasher=lambda path: compute_sha256(path),
                                   lock_path=self.import_lock_path.parent / "catalog")
        return batch.run(requests, session, progress, should_cancel, is_session_valid=is_session_valid)

    def run_requests(self, session, requests, progress=None, should_cancel=None, is_session_valid=None):
        """Usado pela tela: pedidos já associados a cursos, sob o lock da Entrada."""
        if getattr(session, "role", "") != "ADMIN":
            self.tcc_service.logger.event("BLOCKED_ACTION", action="ENTRY_SYNC")
            raise PermissionError("Esta ação exige perfil de administrador.")
        for request in requests:
            controlled_path(self.entry_root, Path(request.source).absolute().relative_to(self.entry_root))  # só arquivos da Entrada
        with shared_file_lock(self.import_lock_path):
            result = self._run(requests, session, progress, should_cancel, is_session_valid=is_session_valid)
        summary = EntrySyncSummary(tuple(self._item(outcome) for outcome in result.outcomes))
        self.tcc_service.logger.event(
            "ENTRY_SYNC_FINISHED",
            details=f"total={len(summary.items)} added={summary.added} duplicates={summary.duplicates} failures={summary.failures} review={summary.review}",
        )
        return result

    @staticmethod
    def _item(outcome):
        request = outcome.request
        return EntrySyncItem(request.source, request.group or "SemCurso", STATUS_MAP[outcome.status], outcome.message, outcome.tcc_id)
