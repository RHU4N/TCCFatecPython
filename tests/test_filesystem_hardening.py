from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import subprocess
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
import pytest

from src.services.entry_sync_service import EntrySyncService
from src.services.library_paths import LibraryPaths
from src.services.log_service import LogService
from src.services.tcc_service import TccService
from src.storage.local_storage import LocalFolderStorage


def pdf(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    document = pymupdf.open(); document.new_page().insert_text((50, 50), "Teste"); document.save(path); document.close()


@pytest.fixture
def library(tmp_path):
    paths = LibraryPaths(tmp_path / "Library"); paths.ensure_structure()
    source = tmp_path / "source.pdf"; pdf(source)
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path)
    item = storage.add_tcc(source, titulo="Original", autores=["Ana Silva"], curso="ADS", ano="2025")
    return paths, storage, item, source


@pytest.mark.parametrize("reference", [r"C:document.pdf", r"C:\outside.pdf", r"\rooted.pdf", r"\\SERVER\share\doc.pdf", "../doc.pdf", "ADS/x/document.pdf:secret", "ADS/x/document.pdf."])
def test_windows_reference_forms_are_rejected(library, reference):
    paths, storage, item, source = library
    forged = replace(item, referencia_documento=reference)
    with pytest.raises(ValueError): storage.get_document_source(forged)
    with pytest.raises(ValueError): storage.update_tcc(forged)
    with pytest.raises(ValueError): storage.move_to_trash(forged)
    assert not storage.trash_root.exists() or not any(storage.trash_root.iterdir())


@pytest.mark.parametrize("ident", ["C:", "..", "../escape", "a/b", "a\\b", "NUL", "x:stream", "not-a-uuid"])
def test_import_refuses_unsafe_or_non_uuid_new_record_ids(library, ident):
    from src.services.hash_service import compute_sha256
    _paths, storage, _item, source = library
    with pytest.raises(ValueError): storage.import_prevalidated(source, compute_sha256(source), {"curso": "DSM"}, ident=ident)


def junction(link, target):
    # cmd.exe is used only for Windows' mklink builtin, never for deletion/moving.
    result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr or result.stdout


def test_course_junction_cannot_redirect_import_move_or_course_creation(library, tmp_path):
    paths, storage, item, source = library
    outside = tmp_path / "outside"; outside.mkdir(); sentinel = outside / "keep.txt"; sentinel.write_text("keep")
    link = paths.tcc_root / "DSM"; junction(link, outside)
    original = storage.get_document_source(item)
    try:
        from src.services.hash_service import compute_sha256
        with pytest.raises(ValueError): storage.import_prevalidated(source, compute_sha256(source), {"curso": "DSM"})
        item.curso = "DSM"
        with pytest.raises(ValueError): storage.update_tcc(item)
        with pytest.raises(ValueError): storage.add_course("DSM")
        assert original.exists() and sentinel.read_text() == "keep" and list(outside.iterdir()) == [sentinel]
    finally:
        link.rmdir()  # Native removal of this verified junction, not its contents.


def test_link_inside_record_blocks_trash_move(library, tmp_path):
    paths, storage, item, source = library
    folder = storage.get_document_source(item).parent
    outside = tmp_path / "outside"; outside.mkdir(); sentinel = outside / "keep.txt"; sentinel.write_text("keep")
    link = folder / "unexpected"; junction(link, outside)
    try:
        with pytest.raises(ValueError): storage.move_to_trash(item)
        assert sentinel.exists() and folder.exists() and storage.get_document_source(item).exists()
    finally:
        link.rmdir()


def test_simultaneous_metadata_edits_detect_conflict_instead_of_losing_changes(library):
    paths, storage, item, source = library
    second = LocalFolderStorage(paths.tcc_root, paths.courses_path)
    first_copy, second_copy = storage.list_tccs()[0], second.list_tccs()[0]
    barrier = Barrier(2)
    def edit(store, record, title):
        record.titulo = title; barrier.wait()
        try: store.update_tcc(record); return True
        except ValueError as error:
            assert "outra estação" in str(error) and "Atualize os dados" in str(error)
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(edit, storage, first_copy, "PC 1"), pool.submit(edit, second, second_copy, "PC 2")]
        results = [future.result() for future in futures]
    assert sorted(results) == [False, True]
    assert storage.list_tccs()[0].titulo in {"PC 1", "PC 2"}


def test_stale_archive_restore_and_trash_do_not_overwrite_other_pc(library):
    paths, storage, item, source = library
    admin = SimpleNamespace(role="ADMIN")
    service = TccService(storage, Mock())
    stale = service.list()[0]
    other = storage.list_tccs()[0]; other.orientador = "Nome atualizado"; storage.update_tcc(other)
    with pytest.raises(ValueError): service.archive(stale, admin)
    assert stale.status == "ATIVO" and stale.status_anterior == "REVISAO"
    with pytest.raises(ValueError): service.trash(stale, admin)
    service.refresh(); current = service.list()[0]; service.archive(current, admin)
    archived_old = deepcopy(current)
    other = storage.list_tccs()[0]; other.resumo = "Alterado no PC 2"; storage.update_tcc(other)
    with pytest.raises(ValueError): service.restore(archived_old, admin)
    assert storage.list_tccs()[0].status == "ARQUIVADO"


def test_refresh_does_not_discard_local_commit_that_happened_during_snapshot():
    from src.models.tcc import Tcc
    initial, added = Tcc(id="1"), Tcc(id="2")
    storage = Mock(); storage.list_tccs.return_value = [initial]
    entered, resume = Event(), Event()
    calls = []
    def refresh():
        calls.append(True)
        if len(calls) == 1:
            entered.set(); assert resume.wait(5)
            return [initial]
        return [initial, added]
    storage.refresh.side_effect = refresh
    service = TccService(storage, Mock())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(service.refresh)
        assert entered.wait(5)
        service._upsert_cache(added)
        resume.set()
        assert future.result(timeout=10) == [initial, added]


def test_entry_file_replaced_after_commit_is_preserved(library):
    paths, storage, item, source = library
    entry = paths.entry_root / "new.pdf"; pdf(entry)
    service = TccService(storage, Mock())
    commit = service.commit_prevalidated
    def replace_after_commit(*args, **kwargs):
        result = commit(*args, **kwargs)
        entry.write_bytes(b"Novo arquivo ainda nao importado")
        return result
    service.commit_prevalidated = replace_after_commit
    summary = EntrySyncService(service, paths.entry_root, paths.data_root / "import").sync(SimpleNamespace(role="ADMIN"))
    assert summary.added == 1 and entry.read_bytes() == b"Novo arquivo ainda nao importado"
    assert "mudou" in summary.items[0].message


def test_concurrent_course_writes_and_legacy_log_appends_are_serialized(library):
    paths, storage, _item, _source = library
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(storage.add_course, ["DSM", "Gestão Empresarial", "GESTAO EMPRESARIAL", "ADS"]))
    assert len(storage.list_courses()) == 3
    target = paths.logs_root / "legacy.jsonl"
    def log(index):
        return LogService(target).event("TEST_EVENT", details=str(index))
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(pool.map(log, range(20)))
    rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 20 and {row["details"] for row in rows} == {str(index) for index in range(20)}


def test_malformed_metadata_does_not_hide_valid_catalog_entries(library):
    paths, storage, item, source = library
    malformed = paths.tcc_root / "ADS" / "invalid"; malformed.mkdir()
    (malformed / "metadata.json").write_text('[]', encoding="utf-8")
    assert [record.id for record in storage.list_tccs()] == [item.id]


def test_junction_in_root_ancestor_is_refused_before_creating_directories(tmp_path):
    outside = tmp_path / "outside"; outside.mkdir()
    alias = tmp_path / "alias"; junction(alias, outside)
    try:
        with pytest.raises(ValueError): LocalFolderStorage(alias / "Library" / "TCCs")
        assert list(outside.iterdir()) == []
    finally:
        alias.rmdir()


def test_recursive_readers_prune_junctions_without_scanning_external_files(library, tmp_path):
    from src.storage.path_safety import iter_controlled_files
    paths, storage, item, source = library
    outside = tmp_path / "outside"; outside.mkdir()
    (outside / "metadata.json").write_text('{"id":"external","titulo":"Fora da raiz"}', encoding="utf-8")
    (outside / "external.jsonl").write_text('{"eventType":"EXTERNAL"}\n', encoding="utf-8")
    links = [paths.tcc_root / "redirect", paths.logs_root / "redirect"]
    for link in links: junction(link, outside)
    try:
        assert [record.id for record in storage.list_tccs()] == [item.id]
        assert LogService(paths.logs_root).read() == []
        assert all("redirect" not in path.parts for path in iter_controlled_files(paths.tcc_root))
    finally:
        for link in links: link.rmdir()
