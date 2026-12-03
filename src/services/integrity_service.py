"""Verificação somente leitura do acervo, da Lixeira e das operações interrompidas."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date
import json
import os
from pathlib import Path

from src.models.tcc import Tcc, plausible_year
from src.services.library_paths import safe_course_folder_name
from src.services.hash_service import compute_sha256
from src.storage.path_safety import iter_controlled_files


@dataclass(frozen=True)
class IntegrityIssue:
    """Um problema encontrado, com orientação para a revisão humana."""
    type: str
    tcc: str
    path: str
    detail: str

    @property
    def guidance(self):
        """Orienta a revisão sem editar o catálogo ou escolher um original."""
        if self.type == "OPERACAO_INTERROMPIDA":
            return "Confira o diário e a ação Operações interrompidas. Preserve ambos os caminhos se houver conflito."
        if self.type == "PREPARO_PENDENTE":
            return "Confira lotes ativos/interrompidos e o backup. Preserve a pasta até identificar o lote e o original."
        if self.type == "ORFAO":
            return "Confira ID, original e backup. Use a importação administrativa após confirmar que não há registro válido."
        if "CURSO" in self.type:
            return "Confira Administração > Cursos e ajuste pela edição administrativa após validar o registro."
        if self.type == "VISUALIZACAO_INVALIDA":
            return "Use Reprocessar no Acervo, em uma estação com LibreOffice, para gerar novamente. O original não é afetado."
        if "DUPLICADO" in self.type:
            return "Compare catálogo, Lixeira e SHA-256. Resolva a autoridade dos registros com a biblioteca."
        if "ILEGIVEL" in self.type or self.type in {"VARREDURA_INCOMPLETA", "LINK_NAO_PERMITIDO"}:
            return "Solicite à TI a verificação do caminho e das permissões. Repita a leitura antes de concluir a triagem."
        if self.type in {"ATIVO_INCOMPLETO", "REVISAO_PRONTA", "ANO_INVALIDO"}:
            return "Confira os campos no original e corrija pela Central de Revisão ou no Acervo."
        return "Compare com o backup verificado e o original. Encaminhe a inconsistência à TI sem excluir arquivos."


@dataclass(frozen=True)
class IntegrityReport:
    """Resultado da verificação, com textos para tela e cópia."""
    total: int
    active: int
    review: int
    issues: tuple[IntegrityIssue, ...]
    archived: int = 0
    trash: int = 0
    hashes_verified: bool = False

    @property
    def counts(self):
        return Counter(issue.type for issue in self.issues)

    LABELS = (
        ("METADATA_INVALIDO", "Metadata inválido"), ("ID_AUSENTE", "Metadata sem ID"), ("ID_DUPLICADO", "ID duplicado"),
        ("HASH_DUPLICADO", "Hash duplicado"), ("PDF_AUSENTE", "Documento ausente"), ("VISUALIZACAO_INVALIDA", "Visualização do DOCX inválida"), ("REFERENCIA_INVALIDA", "Referência inválida"),
        ("PDF_FORA_RAIZ", "Referência fora da pasta TCCs"), ("ORFAO", "Documento órfão (sem metadata)"),
        ("ATIVO_INCOMPLETO", "Ativo incompleto"), ("REVISAO_PRONTA", "Revisão pronta para confirmar"),
        ("ANO_INVALIDO", "Ano ausente ou implausível"), ("PASTA_CURSO_INCOERENTE", "Pasta incoerente com o curso"),
        ("HASH_DIVERGENTE", "Documento diferente do SHA-256 cadastrado"), ("LINK_NAO_PERMITIDO", "Link ou junction"),
        ("CURSO_NAO_CADASTRADO", "Curso não cadastrado"), ("OPERACAO_INTERROMPIDA", "Operação interrompida"),
        ("LIXEIRA_SEM_REGISTRO", "Lixeira: deletion_info.json ausente"), ("LIXEIRA_REGISTRO_ILEGIVEL", "Lixeira: registro ilegível"),
        ("LIXEIRA_METADATA_INVALIDO", "Lixeira: metadata inválido"), ("LIXEIRA_DOCUMENTO_AUSENTE", "Lixeira: documento ausente"),
        ("LIXEIRA_HASH_DIVERGENTE", "Lixeira: SHA-256 divergente"), ("HASH_DUPLICADO_LIXEIRA", "Mesmo documento no acervo e na Lixeira"),
    )

    def summary_text(self):
        counts = self.counts
        lines = [
            "Verificação concluída",
            f"TCCs cadastrados: {self.total:,}".replace(",", "."),
            f"Ativos: {self.active:,}".replace(",", "."),
            f"Revisão: {self.review:,}".replace(",", "."),
            f"Arquivados: {self.archived:,}".replace(",", "."),
            f"Itens na Lixeira: {self.trash:,}".replace(",", "."),
            "SHA-256 conferido: " + ("sim, todos os documentos" if self.hashes_verified else "não (verificação rápida)"),
            "",
            f"Problemas: {len(self.issues):,}".replace(",", "."),
        ]
        lines.extend(f"{label}: {counts[key]}" for key, label in self.LABELS)
        other = sorted(set(counts) - {key for key, _label in self.LABELS})
        lines.extend(f"{key}: {counts[key]}" for key in other)
        return chr(10).join(lines)

    def screen_text(self):
        """Resumo curto para a tela; a relação completa continua em Copiar resultado."""
        labels = dict(self.LABELS)
        found = "; ".join(f"{labels.get(key, key)}: {count}" for key, count in sorted(self.counts.items()) if count)
        checked = "SHA-256 de todos os documentos conferido" if self.hashes_verified else "verificação rápida, sem SHA-256"
        return (f"Verificação concluída ({checked}). Cadastrados: {self.total} • Ativos: {self.active} • Revisão: {self.review} • "
                f"Arquivados: {self.archived} • Lixeira: {self.trash}\nProblemas: {len(self.issues)}" + (f" — {found}" if found else ""))

    def details_text(self):
        rows = [self.summary_text(), "", "TIPO | TCC | CAMINHO | DETALHE | ORIENTAÇÃO"]
        rows.extend(f"{item.type} | {item.tcc} | {item.path} | {item.detail} | {item.guidance}" for item in self.issues)
        return "\n".join(rows)


class DuplicateTracker:
    """Devolve o primeiro rótulo já visto para um valor repetido."""
    def __init__(self):
        self._first = {}

    def add(self, value, label):
        if value in self._first:
            return self._first[value]
        self._first[value] = label
        return None


class LibraryIntegrityService:
    """Verificação NÃO destrutiva: nada é alterado, movido ou apagado.

    O SHA-256 cadastrado nunca é recalculado e substituído; a conferência
    completa (verify_hashes=True) só compara e relata divergências.
    """

    def __init__(self, tcc_root, trash_root=None, journal_root=None, courses_path=None):
        self.root = Path(tcc_root)
        self.trash_root = Path(trash_root) if trash_root else None
        self.journal_root = Path(journal_root) if journal_root else None
        self.courses_path = Path(courses_path) if courses_path else None

    def scan(self, progress=None, verify_hashes=False):
        """Percorre tudo e devolve o relatório.

        ``verify_hashes`` relê cada documento (demorado em rede). ``progress(atual,
        total)`` é chamado na thread da verificação.
        """
        root = self.root.resolve()
        issues = []
        files = self._inventory(self.root, issues)
        metadata_files = [path for path in files if path.name.casefold() == "metadata.json"]
        # Vale qualquer PDF/DOCX, não só document.*: um arquivo copiado à mão para TCCs/ sem
        # metadata também é órfão. Temporários do Office (~$x.docx) e arquivos ocultos não
        # são documentos acadêmicos.
        documents = [path for path in files if path.suffix.casefold() in {".pdf", ".docx"}
                     and not path.name.startswith(("~$", "."))]
        metadata_paths = {path.resolve() for path in metadata_files}
        referenced = set()
        seen_ids = DuplicateTracker()
        seen_hashes = DuplicateTracker()
        total_items = len(metadata_files) + len(documents)
        active = review = registered = archived = 0
        catalog, course_rows = self._courses()
        hashes_by_record = {}

        for index, metadata_path in enumerate(metadata_files, 1):
            display_path = self._display_path(metadata_path, root)
            try:
                raw = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
                if not isinstance(raw, dict):
                    raise ValueError("metadata.json deve conter um objeto JSON.")
                Tcc.from_dict(raw)
            except (OSError, TypeError, ValueError) as error:
                issues.append(IntegrityIssue("METADATA_INVALIDO", "", display_path, str(error)))
                if progress:
                    progress(index, total_items)
                continue

            registered += 1
            ident = str(raw.get("id") or "").strip()
            title = str(raw.get("titulo") or "").strip()
            tcc_label = ident or title or metadata_path.parent.name
            if not ident:
                issues.append(IntegrityIssue("ID_AUSENTE", tcc_label, display_path, "Metadata sem identificador."))
            else:
                first_id = seen_ids.add(ident, display_path)
                if first_id is not None:
                    issues.append(IntegrityIssue("ID_DUPLICADO", tcc_label, display_path, f"Mesmo ID de {first_id}."))

            digest = str(raw.get("sha256") or "").strip().casefold()
            if digest:
                first_hash = seen_hashes.add(digest, tcc_label)
                if first_hash is not None:
                    issues.append(IntegrityIssue("HASH_DUPLICADO", tcc_label, display_path, f"Mesmo hash de {first_hash}."))

            status = str(raw.get("status") or "ATIVO").upper()
            if status == "REVISAO":
                review += 1
            elif status == "ATIVO":
                active += 1
            elif status == "ARQUIVADO":
                archived += 1
            missing = self._missing_required(raw)
            if status == "ATIVO" and missing:
                issues.append(IntegrityIssue("ATIVO_INCOMPLETO", tcc_label, display_path, "Campos ausentes: " + ", ".join(missing) + "."))
            elif status == "REVISAO" and not missing:
                issues.append(IntegrityIssue("REVISAO_PRONTA", tcc_label, display_path, "Todos os campos obrigatórios estão preenchidos; aguarda confirmação do ADMIN."))

            year = str(raw.get("ano") or "").strip()
            if not plausible_year(year):
                issues.append(IntegrityIssue("ANO_INVALIDO", tcc_label, display_path, "Ano vazio, não numérico ou fora da faixa plausível."))

            course = str(raw.get("curso") or "").strip()
            if course and course_rows and catalog.resolve(course, course_rows) is None:
                issues.append(IntegrityIssue("CURSO_NAO_CADASTRADO", tcc_label, display_path, f"Curso \"{course}\" não resolve em Administração > Cursos."))
            if course and metadata_path.parent.parent.name != safe_course_folder_name(course):
                issues.append(IntegrityIssue("PASTA_CURSO_INCOERENTE", tcc_label, display_path, "A pasta não corresponde ao curso resolvido."))

            document = self._resolve_reference(raw.get("referencia_documento"), metadata_path, root, tcc_label, issues)
            if document is not None:
                referenced.add(document.resolve())
            if document is not None and not document.is_file():
                issues.append(IntegrityIssue("PDF_AUSENTE", tcc_label, self._display_path(document, root), "Documento não encontrado."))
            elif document is not None and document.suffix.casefold() == ".docx" and self._preview_invalid(document, digest, verify_hashes):
                issues.append(IntegrityIssue("VISUALIZACAO_INVALIDA", tcc_label, self._display_path(document, root),
                                             "O PDF de consulta não corresponde ao DOCX; a consulta usa o leitor interno."))
            if document is not None and document.is_file() and verify_hashes and digest:
                try:
                    if compute_sha256(document).casefold() != digest:
                        issues.append(IntegrityIssue("HASH_DIVERGENTE", tcc_label, self._display_path(document, root),
                                                     "O documento não corresponde ao SHA-256 cadastrado (o cadastro NÃO foi alterado)."))
                except OSError as error:
                    issues.append(IntegrityIssue("PDF_AUSENTE", tcc_label, self._display_path(document, root), f"Documento ilegível: {error}"))
            if digest:
                hashes_by_record[digest] = tcc_label
            if progress:
                progress(index, total_items)

        offset = len(metadata_files)
        for index, document in enumerate(documents, 1):
            if (document.parent / "metadata.json").resolve() not in metadata_paths or (
                    document.name.casefold() not in {"document.pdf", "document.docx"} and document.resolve() not in referenced):
                issues.append(IntegrityIssue("ORFAO", document.parent.name, self._display_path(document, root), "Documento sem metadata.json."))
            if progress:
                progress(offset + index, total_items)

        trash_count = self._scan_trash(issues, hashes_by_record, verify_hashes)
        self._scan_operations(issues)
        self._scan_staging(issues)
        return IntegrityReport(registered, active, review, tuple(issues), archived, trash_count, verify_hashes)

    @staticmethod
    def _preview_invalid(document, digest, verify):
        from src.storage.local_storage import preview_state
        try:
            return preview_state(document, digest, verify) == "invalida"
        except OSError:
            return False

    def _courses(self):
        if self.courses_path is None:
            return None, []
        from src.services.course_catalog import CourseCatalog
        catalog = CourseCatalog(self.courses_path)
        try:
            return catalog, catalog.list()
        except (OSError, ValueError):
            return catalog, []

    @staticmethod
    def _inventory(folder, issues):
        """Lista uma vez, sem seguir links e registrando erro de leitura."""
        def inaccessible(error):
            issues.append(IntegrityIssue("VARREDURA_INCOMPLETA", "", folder.name, type(error).__name__))

        def link(path):
            issues.append(IntegrityIssue("LINK_NAO_PERMITIDO", "", path.relative_to(folder).as_posix(),
                                         "O redirecionamento foi ignorado pela varredura."))

        try:
            return sorted(iter_controlled_files(folder, onerror=inaccessible, onlink=link))
        except (OSError, ValueError) as error:
            inaccessible(error)
            return []

    def _storage(self):
        from src.storage.local_storage import LocalFolderStorage
        return LocalFolderStorage(self.root, trash_root=self.trash_root, journal_root=self.journal_root)

    def _scan_trash(self, issues, hashes_by_record, verify_hashes):
        if self.trash_root is None or not self.trash_root.is_dir() or not self.root.is_dir():
            return 0
        storage = self._storage()
        self._inventory(self.trash_root, issues)
        try:
            rows = storage.list_trash()
        except (OSError, ValueError) as error:
            issues.append(IntegrityIssue("LIXEIRA_REGISTRO_ILEGIVEL", "", "Lixeira", f"Lixeira ilegível: {error}"))
            return 0
        mapping = {"deletion_info.json ausente": "LIXEIRA_SEM_REGISTRO", "deletion_info.json ilegível": "LIXEIRA_REGISTRO_ILEGIVEL",
                   "metadata.json ausente": "LIXEIRA_METADATA_INVALIDO", "metadata.json inválido": "LIXEIRA_METADATA_INVALIDO",
                   "ID do metadata.json diferente da pasta": "LIXEIRA_METADATA_INVALIDO", "documento ausente": "LIXEIRA_DOCUMENTO_AUSENTE",
                   "item ilegível": "LIXEIRA_REGISTRO_ILEGIVEL"}
        for row in rows:
            label = row.get("titulo") or row["trash_id"]
            path = f"Lixeira/{row['trash_id']}"
            for problem in row.get("problemas", []):
                issues.append(IntegrityIssue(mapping.get(problem, "LIXEIRA_REGISTRO_ILEGIVEL"), label, path, problem.capitalize() + "."))
            digest = str(row.get("sha256") or "").casefold()
            if digest and digest in hashes_by_record:
                issues.append(IntegrityIssue("HASH_DUPLICADO_LIXEIRA", label, path, f"Mesmo SHA-256 de {hashes_by_record[digest]} no acervo."))
            if verify_hashes and digest and "documento ausente" not in row.get("problemas", []):
                try:
                    if compute_sha256(self.trash_root / row["trash_id"] / row.get("documento", "document.pdf")).casefold() != digest:
                        issues.append(IntegrityIssue("LIXEIRA_HASH_DIVERGENTE", label, path, "O documento não corresponde ao SHA-256 registrado."))
                except (OSError, ValueError) as error:
                    issues.append(IntegrityIssue("LIXEIRA_REGISTRO_ILEGIVEL", label, path, type(error).__name__))
        return len(rows)

    def _scan_operations(self, issues):
        """Operações do diário que ainda não terminaram."""
        if self.journal_root is None or not self.journal_root.is_dir() or not self.root.is_dir():
            return
        try:
            entries = self._storage().pending_operations()
        except (OSError, ValueError) as error:
            issues.append(IntegrityIssue("VARREDURA_INCOMPLETA", "", "Dados/operacoes", type(error).__name__))
            return
        for entry in entries:
            if entry.get("situacao") == "nao_iniciada":
                continue
            issues.append(IntegrityIssue("OPERACAO_INTERROMPIDA", entry.get("id", ""), f"Dados/operacoes/{entry.get('arquivo', '')}",
                                         f"{entry.get('operacao', 'Operação')}: {entry.get('diagnostico', '')}"))

    def _scan_staging(self, issues):
        """Sobras da área de preparo de importações interrompidas."""
        from src.storage.path_safety import reject_links
        from src.storage.shared_file import strict_exists

        staging = (self.journal_root.parent if self.journal_root else self.root.parent / "Dados") / "importacoes-preparo"
        try:
            if strict_exists(staging):
                for path in sorted(reject_links(staging).iterdir()):
                    issues.append(IntegrityIssue("PREPARO_PENDENTE", "", f"Dados/importacoes-preparo/{path.name}",
                                                 "Pasta ou arquivo de preparação presente. Pode pertencer a um lote em execução."))
        except (OSError, ValueError) as error:
            issues.append(IntegrityIssue("VARREDURA_INCOMPLETA", "", "Dados/importacoes-preparo", type(error).__name__))

    @staticmethod
    def _missing_required(raw):
        missing = []
        for field, label in (("titulo", "título"), ("autores", "autores"), ("curso", "curso"), ("ano", "ano")):
            if not raw.get(field):
                missing.append(label)
        return missing

    def _resolve_reference(self, reference, metadata_path, root, tcc_label, issues):
        raw = str(reference or "").strip()
        if not raw:
            return metadata_path.parent / "document.pdf"
        candidate = Path(raw)
        display = raw
        if candidate.is_absolute():
            issues.append(IntegrityIssue("REFERENCIA_INVALIDA", tcc_label, display, "A referência deve ser relativa ao TccRoot."))
            try:
                candidate.resolve().relative_to(root)
            except (OSError, ValueError):
                issues.append(IntegrityIssue("PDF_FORA_RAIZ", tcc_label, display, "A referência aponta para fora de TccRoot."))
            return None
        if ".." in candidate.parts:
            issues.append(IntegrityIssue("REFERENCIA_INVALIDA", tcc_label, display, "A referência contém navegação para diretório pai."))
            return None
        try:
            resolved = ((metadata_path.parent if len(candidate.parts) == 1 else root) / candidate).resolve()
            resolved.relative_to(root)
            return resolved
        except (OSError, ValueError):
            issues.append(IntegrityIssue("PDF_FORA_RAIZ", tcc_label, display, "A referência aponta para fora de TccRoot."))
            return None

    @staticmethod
    def _display_path(path, root):
        try:
            return Path(path).resolve().relative_to(root).as_posix()
        except (OSError, ValueError):
            return str(path)
