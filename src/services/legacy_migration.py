"""Cópia de uma biblioteca no formato antigo para uma LibraryRoot nova.

Nunca altera a origem nem sobrescreve destinos. Usado somente por
scripts/migrate_legacy_library.py.
"""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from src.services.library_paths import LibraryPaths, safe_course_folder_name


@dataclass(frozen=True)
class PlannedCopy:
    kind: str
    source: Path
    destination: Path


@dataclass(frozen=True)
class PlannedTcc:
    source_directory: Path
    destination_directory: Path
    document_source: Path
    metadata: dict


@dataclass(frozen=True)
class LegacyMigrationPlan:
    source_root: Path
    paths: LibraryPaths
    tccs: tuple[PlannedTcc, ...]
    files: tuple[PlannedCopy, ...]
    warnings: tuple[str, ...]


def detect_legacy_library(source_root, library_root) -> LegacyMigrationPlan:
    """Monta o plano sem gravar; problemas viram avisos para revisão."""
    source = Path(source_root).expanduser().resolve()
    paths = LibraryPaths(Path(library_root).expanduser().resolve())
    if source == paths.library_root.resolve():
        raise ValueError("A origem legada e a nova LibraryRoot devem ser diferentes.")

    warnings: list[str] = []
    tccs: list[PlannedTcc] = []
    legacy_tcc_root = source / "TCCs" if (source / "TCCs").is_dir() else source
    if legacy_tcc_root.is_dir():
        for directory in sorted((item for item in legacy_tcc_root.iterdir() if item.is_dir()), key=lambda item: item.name.casefold()):
            metadata_path = directory / "metadata.json"
            if not metadata_path.is_file():
                continue
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
                if not isinstance(metadata, dict):
                    raise ValueError("metadata.json não contém um objeto")
            except (OSError, ValueError, json.JSONDecodeError) as error:
                warnings.append(f"{metadata_path}: {error}")
                continue

            document = _legacy_document(legacy_tcc_root, directory, metadata.get("referencia_documento"))
            if document is None:
                warnings.append(f"{directory}: document.pdf não encontrado")
                continue
            tcc_id = directory.name
            course_folder = safe_course_folder_name(str(metadata.get("curso") or ""))
            destination = paths.tcc_root / course_folder / tcc_id
            cleaned = dict(metadata)
            cleaned.pop("materia", None)
            cleaned["referencia_documento"] = f"{course_folder}/{tcc_id}/document.pdf"
            tccs.append(PlannedTcc(directory, destination, document, cleaned))

    files: list[PlannedCopy] = []
    candidates = (
        ("catálogo", (source / "Data" / "catalog.json", source / "SharedData" / "catalog.json", source / "catalog.json"), paths.catalog_path),
        ("usuários", (source / "Data" / "users.json", source / "SharedData" / "users.json", source / "users.json"), paths.users_path),
        ("cursos", (source / "TCCs" / "courses.json", source / "SharedData" / "courses.json", source / "Data" / "courses.json", source / "courses.json"), paths.courses_path),
    )
    for kind, sources, destination in candidates:
        found = next((candidate for candidate in sources if candidate.is_file()), None)
        if found is not None:
            files.append(PlannedCopy(kind, found, destination))

    legacy_logs = next((candidate for candidate in (source / "Logs", source / "logs") if candidate.is_dir()), None)
    if legacy_logs is not None:
        for log_file in sorted(item for item in legacy_logs.rglob("*") if item.is_file()):
            files.append(PlannedCopy("log", log_file, paths.logs_root / log_file.relative_to(legacy_logs)))

    return LegacyMigrationPlan(source, paths, tuple(tccs), tuple(files), tuple(warnings))


def apply_migration(plan: LegacyMigrationPlan) -> None:
    """Executa o plano e desfaz o que criou se algo falhar."""
    destinations = [item.destination_directory for item in plan.tccs] + [item.destination for item in plan.files]
    duplicates = {path for path in destinations if destinations.count(path) > 1}
    conflicts = [path for path in destinations if path.exists()]
    if duplicates:
        raise FileExistsError(f"Mais de um item aponta para o mesmo destino: {sorted(map(str, duplicates))}")
    if conflicts:
        raise FileExistsError(f"A migração não sobrescreve destinos existentes: {conflicts[0]}")

    created: list[Path] = []
    plan.paths.ensure_structure()
    try:
        for item in plan.tccs:
            item.destination_directory.parent.mkdir(parents=True, exist_ok=True)
            temporary = item.destination_directory.parent / f".{item.destination_directory.name}.migrating-{uuid.uuid4().hex}"
            temporary.mkdir()
            try:
                shutil.copy2(item.document_source, temporary / "document.pdf")
                (temporary / "metadata.json").write_text(
                    json.dumps(item.metadata, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                if (temporary / "document.pdf").stat().st_size != item.document_source.stat().st_size:
                    raise OSError("A validação da cópia do PDF falhou.")
                json.loads((temporary / "metadata.json").read_text(encoding="utf-8"))
                temporary.rename(item.destination_directory)
                created.append(item.destination_directory)
            except Exception:
                shutil.rmtree(temporary, ignore_errors=True)
                raise

        for item in plan.files:
            item.destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = item.destination.with_name(f".{item.destination.name}.migrating-{uuid.uuid4().hex}")
            if item.kind == "catálogo":
                catalog = json.loads(item.source.read_text(encoding="utf-8-sig"))
                temporary.write_text(
                    json.dumps(_without_legacy_subject(catalog), ensure_ascii=False, indent=2), encoding="utf-8"
                )
                json.loads(temporary.read_text(encoding="utf-8"))
            else:
                shutil.copy2(item.source, temporary)
                if temporary.stat().st_size != item.source.stat().st_size:
                    temporary.unlink(missing_ok=True)
                    raise OSError(f"A validação da cópia falhou: {item.source}")
            temporary.rename(item.destination)
            created.append(item.destination)
    except Exception:
        for path in reversed(created):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        raise


def _legacy_document(tcc_root: Path, directory: Path, reference) -> Path | None:
    direct = directory / "document.pdf"
    if direct.is_file():
        return direct
    if not reference:
        return None
    reference_path = Path(str(reference))
    if reference_path.is_absolute() or ".." in reference_path.parts:
        return None
    candidate = (tcc_root / reference_path).resolve()
    try:
        candidate.relative_to(tcc_root.resolve())
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def _without_legacy_subject(value):
    if isinstance(value, dict):
        return {
            key: _without_legacy_subject(item)
            for key, item in value.items()
            if key.casefold() not in {"materia", "materiaarea"}
        }
    if isinstance(value, list):
        return [_without_legacy_subject(item) for item in value]
    return value
