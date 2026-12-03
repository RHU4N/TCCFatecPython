from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf as fitz
import pytest

import src.services.entry_sync_service as entry_sync_module
from src.models.tcc import Tcc
from src.services.entry_sync_service import EntrySyncService, get_entry_course
from src.services.library_paths import LibraryPaths
from src.services.tcc_service import TccService
from src.storage.local_storage import LocalFolderStorage


def make_pdf(path, text="TCC"):
    path.parent.mkdir(parents=True, exist_ok=True)
    document = fitz.open()
    document.new_page().insert_text((72, 72), text)
    document.save(path)
    document.close()


def build_sync(tmp_path, extracted=None):
    paths = LibraryPaths(tmp_path / "Library")
    paths.ensure_structure()
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path)
    extractor = Mock()
    extractor.extract.return_value = extracted if extracted is not None else {
        "titulo": "Biblioteca", "autores": ["Ana"], "curso": "Extraído",
        "orientador": "Carlos", "ano": "2026", "palavras_chave": ["software"],
    }
    logger = Mock()
    service = TccService(storage, logger, extractor)
    sync = EntrySyncService(service, paths.entry_root, paths.data_root / "import")
    return paths, service, sync, extractor


def test_entry_detection_and_successful_sync_remove_source_only_after_commit(tmp_path):
    paths, service, sync, _extractor = build_sync(tmp_path)
    source = paths.entry_root / "DSM" / "trabalho.pdf"
    make_pdf(source)
    assert sync.count_pending_entry_files() == 1

    summary = sync.sync(SimpleNamespace(role="ADMIN"))

    assert summary.added == 1 and summary.failures == 0
    assert not source.exists()
    item = service.list()[0]
    assert item.curso == "Extraído"
    assert "curso" not in item.campos_editados_manual
    assert (paths.tcc_root / item.referencia_documento).is_file()


def test_batch_rechecks_catalog_per_commit_and_hashes_each_source_once(tmp_path, monkeypatch):
    paths, service, sync, _extractor = build_sync(tmp_path)
    original_snapshot = service.storage.content_snapshot
    service.storage.content_snapshot = Mock(wraps=original_snapshot)
    original_hash = entry_sync_module.compute_sha256
    hash_calls = []

    def counted_hash(source):
        hash_calls.append(source)
        return original_hash(source)

    monkeypatch.setattr(entry_sync_module, "compute_sha256", counted_hash)
    for index in range(100):
        make_pdf(paths.entry_root / "DSM" / f"item-{index}.pdf", f"TCC {index}")

    summary = sync.sync(SimpleNamespace(role="ADMIN"))

    assert summary.added == 100
    assert service.storage.content_snapshot.call_count == 101  # initial snapshot + one strict verification per commit
    assert len(hash_calls) == 100
    assert len(service.list()) == 100


def test_thousand_synthetic_items_recheck_each_commit_and_hash_once_each(tmp_path, monkeypatch):
    paths = LibraryPaths(tmp_path / "Library")
    paths.ensure_structure()

    class CountingStorage:
        def __init__(self):
            self.reads = 0

        def list_tccs(self):
            self.reads += 1
            return []

    storage = CountingStorage()
    hash_calls = []

    def fake_hash(source):
        hash_calls.append(source)
        return hashlib.sha256(source.name.encode()).hexdigest()

    class SyntheticService:
        def __init__(self):
            self.storage = storage
            self.logger = Mock()

        def add_prevalidated(self, source, digest, selected_course="", ident=None):
            return Tcc(
                id=ident, curso=selected_course, sha256=digest,
                nome_arquivo_original=source.name, status="ATIVO",
            )

    monkeypatch.setattr(entry_sync_module, "compute_sha256", fake_hash)
    for index in range(1_000):
        target = paths.entry_root / "DSM" / f"synthetic-{index}.pdf"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x")
    sync = EntrySyncService(SyntheticService(), paths.entry_root, paths.data_root / "import")

    summary = sync.sync(SimpleNamespace(role="ADMIN"))

    assert summary.added == 1_000
    assert storage.reads == 1_001
    assert len(hash_calls) == 1_000


def test_duplicate_in_same_batch_skips_extraction_and_additional_commit_scan(tmp_path):
    paths, service, sync, _extractor = build_sync(tmp_path)
    first = paths.entry_root / "DSM" / "a.pdf"
    second = paths.entry_root / "DSM" / "b.pdf"
    make_pdf(first, "mesmo")
    second.parent.mkdir(parents=True, exist_ok=True)
    second.write_bytes(first.read_bytes())
    original_snapshot = service.storage.content_snapshot
    service.storage.content_snapshot = Mock(wraps=original_snapshot)

    summary = sync.sync(SimpleNamespace(role="ADMIN"))

    assert summary.added == 1 and summary.duplicates == 1
    assert service.storage.content_snapshot.call_count == 2  # initial snapshot and one commit; duplicate skips both stages
    assert second.exists()


def test_same_name_with_different_hashes_is_imported_with_warning(tmp_path):
    paths, service, sync, _extractor = build_sync(tmp_path)
    first = paths.entry_root / "ADS" / "TCC.pdf"
    second = paths.entry_root / "DSM" / "TCC.pdf"
    make_pdf(first, "conteúdo A")
    make_pdf(second, "conteúdo B")

    summary = sync.sync(SimpleNamespace(role="ADMIN"))

    assert summary.added == 2
    assert summary.duplicates == 0
    assert len({item.id for item in service.list()}) == 2
    assert len({item.referencia_documento for item in service.list()}) == 2
    assert any("Mesmo nome" in item.message for item in summary.items)
    assert any(call.args[0] == "TCC_IMPORT_WARNING" for call in service.logger.event.call_args_list)


def test_review_status_persists_and_can_only_activate_with_required_fields(tmp_path):
    paths, service, sync, _extractor = build_sync(tmp_path, {
        "titulo": "", "autores": ["Ana"], "curso": "Extraído", "ano": "2026"
    })
    source = paths.entry_root / "DSM" / "revisar.pdf"
    make_pdf(source)

    summary = sync.sync(SimpleNamespace(role="ADMIN"))
    item = service.list()[0]
    metadata_path = (paths.tcc_root / item.referencia_documento).parent / "metadata.json"
    assert summary.review == 1 and item.status == "REVISAO"
    assert json.loads(metadata_path.read_text(encoding="utf-8"))["status"] == "REVISAO"
    assert service.search(allowed_statuses={"ATIVO"}) == []
    assert service.search(allowed_statuses={"ATIVO", "REVISAO"}) == [item]

    with pytest.raises(ValueError, match="obrigatórias"):
        service.update(item, {}, mark_reviewed=True)
    assert item.status == "REVISAO"

    service.update(item, {"titulo": "Título corrigido"}, mark_reviewed=True)
    assert item.status == "ATIVO"
    assert json.loads(metadata_path.read_text(encoding="utf-8"))["status"] == "ATIVO"
    service.logger.event.assert_any_call("TCC_REVIEWED", item)


def test_entry_course_uses_first_directory_and_rejects_outside_path(tmp_path):
    entry = tmp_path / "Entrada"
    nested = entry / "DSM" / "Lote2026" / "2026" / "trabalho.pdf"
    root_file = entry / "direto.pdf"
    outside = tmp_path / "fora.pdf"
    assert get_entry_course(entry, nested) == "DSM"
    assert get_entry_course(entry, root_file) == "SemCurso"
    with pytest.raises(ValueError, match="não pertence"):
        get_entry_course(entry, outside)


def test_pending_count_stops_after_limit(tmp_path):
    paths, _service, sync, _extractor = build_sync(tmp_path)
    for index in range(4):
        target = paths.entry_root / "DSM" / f"{index}.pdf"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"synthetic")
    assert sync.count_pending_entry_files(limit=2) == 3


def test_sync_failure_and_duplicate_preserve_entry_file(tmp_path):
    paths, service, sync, extractor = build_sync(tmp_path)
    failed = paths.entry_root / "ADS" / "falha.pdf"
    make_pdf(failed)
    extractor.extract.side_effect = RuntimeError("falha simulada")
    summary = sync.sync(SimpleNamespace(role="ADMIN"))
    assert summary.failures == 1 and failed.exists() and service.list() == []
    failed.unlink()

    extractor.extract.side_effect = None
    extractor.extract.return_value = {"titulo": "OK", "autores": ["Ana"], "curso": "ADS", "ano": "2026"}
    first = paths.entry_root / "ADS" / "original.pdf"
    make_pdf(first, "igual")
    assert sync.sync(SimpleNamespace(role="ADMIN")).added == 1
    duplicate = paths.entry_root / "ADS" / "copia.pdf"
    duplicate.parent.mkdir(parents=True, exist_ok=True)
    duplicate.write_bytes((paths.tcc_root / service.list()[0].referencia_documento).read_bytes())
    extractor.reset_mock()
    duplicate_summary = sync.sync(SimpleNamespace(role="ADMIN"))
    assert duplicate_summary.duplicates == 1
    extractor.extract.assert_not_called()
    assert duplicate.exists()
    assert len(service.list()) == 1


def test_student_cannot_sync_and_concurrent_sync_imports_once(tmp_path):
    paths, service, sync, _extractor = build_sync(tmp_path)
    source = paths.entry_root / "DSM" / "concorrente.pdf"
    make_pdf(source)
    with pytest.raises(PermissionError):
        sync.sync(SimpleNamespace(role="STUDENT"))
    assert source.exists()

    admin = SimpleNamespace(role="ADMIN")
    with ThreadPoolExecutor(max_workers=2) as pool:
        summaries = list(pool.map(lambda _value: sync.sync(admin), range(2)))
    assert sum(summary.added for summary in summaries) == 1
    assert len(service.list()) == 1
    assert not source.exists()


def test_entry_sync_and_normal_add_share_catalog_lock_for_same_hash(tmp_path):
    paths, service, sync, _extractor = build_sync(tmp_path)
    entry_source = paths.entry_root / "DSM" / "entrada.pdf"
    normal_source = tmp_path / "cadastro-normal.pdf"
    make_pdf(entry_source, "mesmo conteúdo")
    normal_source.write_bytes(entry_source.read_bytes())
    admin = SimpleNamespace(role="ADMIN")

    def normal_add():
        try:
            return service.add(normal_source, selected_course="DSM")
        except ValueError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        sync_future = pool.submit(sync.sync, admin)
        add_future = pool.submit(normal_add)
        sync_future.result()
        add_future.result()

    persisted = service.storage.list_tccs()
    assert len(persisted) == 1
    assert len({item.sha256 for item in persisted}) == 1
