"""Etapa 02: read-only catalog refresh, concurrency, viewer revalidation and MuPDF runtime recovery."""
import json
import os
import threading
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import Mock

import pymupdf
import pytest

from src.services import document_runtime as runtime
from src.services.tcc_service import TccService
from src.storage.local_storage import CatalogReadIncomplete, LocalFolderStorage

ADMIN = SimpleNamespace(role="ADMIN", user_id="a", ra="admin", nome="Equipe")
STUDENT = SimpleNamespace(role="STUDENT")


def make_pdf(path, text="Documento sintético"):
    document = pymupdf.open(); document.new_page().insert_text((72, 72), text); document.save(path); document.close()
    return path


@pytest.fixture
def library(tmp_path):
    storage = LocalFolderStorage(tmp_path / "Library" / "TCCs")
    items = [storage.add_tcc(make_pdf(tmp_path / f"s{index}.pdf", f"Documento {index}"), titulo=f"Trabalho {index}",
                             autores=["Ana Silva"], curso="ADS", ano="2025") for index in range(3)]
    return storage, items, tmp_path


def snapshot(root):
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def test_refresh_creates_no_lock_or_file(library):
    storage, items, _tmp = library
    before = snapshot(storage.root.parent)
    service = TccService(storage, Mock())
    assert len(service.refresh()) == 3
    assert snapshot(storage.root.parent) == before
    assert not any(name.endswith(".lock") for name in snapshot(storage.root.parent))


def test_refresh_works_when_creating_files_is_denied(library):
    """Simulates a student with read-only rights on TCCs: any create/exclusive open fails."""
    storage, _items, _tmp = library
    import src.storage.shared_file as shared
    def denied(*_args, **_kwargs):
        raise PermissionError("somente leitura")
    with mock.patch.object(shared.os, "open", denied), mock.patch.object(Path, "mkdir", denied):
        assert len(storage.refresh()) == 3


def test_mutations_still_use_the_catalog_lock(library):
    storage, items, _tmp = library
    import src.storage.local_storage as module
    calls = []
    real = module.shared_file_lock
    def spy(path, *args, **kwargs):
        calls.append(Path(path).name)
        return real(path, *args, **kwargs)
    with mock.patch.object(module, "shared_file_lock", spy):
        storage.move_to_trash(items[0], ADMIN)
        storage.restore_from_trash(items[0].id, ADMIN)
        storage.refresh()
    assert calls.count("catalog") == 2


def test_metadata_disappearing_during_scan_skips_only_that_record(library):
    storage, items, _tmp = library
    import src.storage.local_storage as module
    real = module._read_json
    victim = storage.get_document_source(items[1]).parent / "metadata.json"
    def flaky(path, *args, **kwargs):
        if Path(path) == victim: raise FileNotFoundError(path)
        return real(path, *args, **kwargs)
    with mock.patch.object(module, "_read_json", flaky):
        rows = storage.refresh()
    assert sorted(row.id for row in rows) == sorted([items[0].id, items[2].id])


def test_sharing_violation_during_atomic_replace_is_retried(library):
    storage, items, _tmp = library
    import src.storage.local_storage as module
    target = storage.get_document_source(items[0]).parent / "metadata.json"
    original, state = Path.read_text, {"failures": 0}
    def busy(self, *args, **kwargs):
        if self == target and state["failures"] < 2:
            state["failures"] += 1
            raise PermissionError("sharing violation")
        return original(self, *args, **kwargs)
    with mock.patch.object(Path, "read_text", busy), mock.patch.object(module.time, "sleep"):
        assert len(storage.refresh()) == 3


def test_interrupted_scan_raises_and_service_keeps_previous_snapshot(library):
    storage, items, _tmp = library
    service = TccService(storage, Mock())
    import src.storage.path_safety as safety
    real_walk = safety.os.walk
    def broken_walk(top, topdown=True, onerror=None, followlinks=False):
        for index, entry in enumerate(real_walk(top, topdown=topdown, onerror=onerror, followlinks=followlinks)):
            if index == 1 and onerror:
                onerror(OSError(64, "network name no longer available"))
            yield entry
    with mock.patch.object(safety.os, "walk", broken_walk):
        with pytest.raises(CatalogReadIncomplete):
            service.refresh()
    assert len(service.list()) == 3 and service.snapshot_stale
    service.refresh()
    assert not service.snapshot_stale


def test_one_unreadable_record_also_keeps_previous_complete_catalog(library):
    storage, items, _tmp = library
    service = TccService(storage, Mock())
    import src.storage.local_storage as module
    original = module._read_json
    victim = storage.get_document_source(items[0]).parent / "metadata.json"
    def unreadable(path, *args, **kwargs):
        if Path(path) == victim:
            raise PermissionError("registro sem acesso durante falha de rede")
        return original(path, *args, **kwargs)
    with mock.patch.object(module, "_read_json", unreadable):
        with pytest.raises(CatalogReadIncomplete):
            service.refresh()
    assert len(service.list()) == 3 and service.snapshot_stale


def test_metadata_lstat_permission_failure_is_an_incomplete_scan(library):
    storage, items, _tmp = library
    victim = storage.get_document_source(items[0]).parent / "metadata.json"
    original = Path.lstat
    def denied(path, *args, **kwargs):
        if path == victim:
            raise PermissionError("metadata inacessível")
        return original(path, *args, **kwargs)
    with mock.patch.object(Path, "lstat", denied):
        with pytest.raises(CatalogReadIncomplete):
            storage.refresh()
    assert storage.last_scan_incomplete


def test_unavailable_root_is_not_presented_as_empty_success(library):
    storage, _items, _tmp = library
    service = TccService(storage, Mock())
    with mock.patch.object(LocalFolderStorage, "available", new_callable=mock.PropertyMock, return_value=False):
        with pytest.raises(CatalogReadIncomplete):
            service.refresh()
    assert len(service.list()) == 3


def test_refresh_concurrent_with_edit_import_and_trash(library):
    storage, items, tmp = library
    service = TccService(storage, Mock())
    errors, stop = [], threading.Event()
    def reader():
        while not stop.is_set():
            try:
                rows = storage.refresh()
                assert all(row.id for row in rows)
            except Exception as error:  # any failure is a bug here
                errors.append(error)
    threads = [threading.Thread(target=reader) for _ in range(2)]
    for thread in threads: thread.start()
    try:
        for round_ in range(4):
            current = {row.id: row for row in storage.list_tccs()}
            record = current[items[0].id]; record.titulo = f"Editado {round_}"; storage.update_tcc(record)
            service.add(make_pdf(tmp / f"novo{round_}.pdf", f"Novo {round_}"), selected_course="ADS")
            trashed = current[items[1].id] if round_ % 2 == 0 else None
            if trashed:
                storage.move_to_trash(trashed, ADMIN)
            else:
                storage.restore_from_trash(items[1].id, ADMIN)
    finally:
        stop.set()
        for thread in threads: thread.join(30)
    assert errors == []
    final = storage.refresh()
    assert len(final) == 3 + 4 and len({row.id for row in final}) == len(final)


def _hold_open(path, seconds):
    handle = open(path, "rb")  # Python opens without FILE_SHARE_DELETE on Windows
    timer = threading.Timer(seconds, handle.close); timer.start()
    return handle, timer


def test_edit_and_trash_tolerate_a_reader_holding_files_for_a_moment(library):
    """Regression found by CI: without the read lock, a refresh on another PC
    can hold metadata.json/document open while an ADMIN saves or trashes."""
    storage, items, _tmp = library
    record = storage.list_tccs()[0]
    metadata = storage.get_document_source(record).parent / "metadata.json"
    _handle, timer = _hold_open(metadata, .3)
    record.titulo = "Salvo apesar do leitor"; storage.update_tcc(record)
    timer.join()
    assert any(row.titulo == "Salvo apesar do leitor" for row in storage.list_tccs())
    victim = next(row for row in storage.list_tccs() if row.id == items[1].id)
    document = storage.get_document_source(victim)
    _handle, timer = _hold_open(document, .3)
    storage.move_to_trash(victim, ADMIN)
    timer.join()
    assert (storage.trash_root / victim.id / document.name).exists() and not document.parent.exists()


def test_persistent_sharing_block_fails_after_bounded_wait_and_keeps_record(library, monkeypatch):
    import src.storage.shared_file as shared
    storage, items, _tmp = library
    monkeypatch.setattr(shared, "SHARING_RETRY_SECONDS", .3)
    victim = next(row for row in storage.list_tccs() if row.id == items[2].id)
    document = storage.get_document_source(victim)
    handle = open(document, "rb")
    try:
        if os.name == "nt":
            with pytest.raises(PermissionError):
                storage.move_to_trash(victim, ADMIN)
            assert document.exists() and not (storage.trash_root / victim.id).exists()
    finally:
        handle.close()


def test_open_revalidates_record_moved_or_archived_after_snapshot(library):
    storage, items, _tmp = library
    service = TccService(storage, Mock())
    stale = service.list()[0]
    other = next(row for row in storage.list_tccs() if row.id == stale.id)
    other.status_anterior, other.status = "ATIVO", "ARQUIVADO"; storage.update_tcc(other)
    with pytest.raises(PermissionError):
        service.open_for_viewer(stale, STUDENT)
    removed = service.list()[1]
    storage.move_to_trash(next(row for row in storage.list_tccs() if row.id == removed.id), ADMIN)
    with pytest.raises(FileNotFoundError, match="Atualize o catálogo"):
        service.open_for_viewer(removed, ADMIN)


# ------------------------------------------------------------------ runtime
@pytest.fixture
def fresh_runtime():
    runtime.shutdown_document_runtime()
    runtime._restarts.clear()
    yield runtime
    runtime.shutdown_document_runtime()
    runtime._restarts.clear()


def test_runtime_recovers_after_helper_process_dies(fresh_runtime, tmp_path):
    pdf = make_pdf(tmp_path / "ok.pdf")
    events = []
    runtime.add_restart_listener(lambda event, details: events.append(event))
    first = runtime.submit_document_job(runtime.open_remote_document, str(pdf))
    old = runtime.RemoteDocument(dict(first.result(timeout=60), generation=first.generation))
    with pytest.raises(BrokenProcessPool):
        runtime.submit_document_job(os._exit, 3).result(timeout=60)
    # validation, extraction and a new document all work again without restarting the app
    runtime.submit_document_job(runtime.validate_document, str(pdf)).result(timeout=60)
    assert "evidencias_metadados" in runtime.submit_document_job(runtime.extract_metadata, str(pdf)).result(timeout=60)
    reopened = runtime.submit_document_job(runtime.open_remote_document, str(pdf))
    new = runtime.RemoteDocument(dict(reopened.result(timeout=60), generation=reopened.generation))
    raster, _thumbs = new.render_future(0, 1.0, []).result(timeout=60)
    assert raster[1] > 0
    # the token of the dead process is never sent to the new one
    assert old.stale and not new.stale
    with pytest.raises(runtime.DocumentRuntimeRestarted):
        old.render_future(0, 1.0, [])
    old.close(); new.close()
    assert "DOCUMENT_RUNTIME_FAILED" in events and "DOCUMENT_RUNTIME_RESTARTED" in events
    runtime._listeners.clear()


def test_unknown_token_in_new_process_is_reported_as_restart(fresh_runtime):
    with pytest.raises(runtime.DocumentRuntimeRestarted):
        runtime.submit_document_job(runtime.render_remote_page, "token-de-outro-processo", 0, 1.0, []).result(timeout=60)


def test_discarded_pool_invalidates_tokens_before_next_generation_is_started():
    document = runtime.RemoteDocument({"token": "dead-pool", "page_count": 1}, generation=runtime.current_generation())
    with mock.patch.object(runtime, "_pool", None), mock.patch.object(runtime, "submit_document_job") as submit:
        assert document.stale
        with pytest.raises(runtime.DocumentRuntimeRestarted):
            document.render_future(0, 1, [])
        document.close()
        submit.assert_not_called()


def test_restart_storm_is_limited(fresh_runtime):
    with mock.patch.object(runtime, "MAX_RESTARTS", 2):
        for _ in range(3):
            try:
                runtime.submit_document_job(os._exit, 3).result(timeout=60)
            except (BrokenProcessPool, runtime.DocumentRuntimeUnavailable):
                pass
        with pytest.raises(runtime.DocumentRuntimeUnavailable):
            runtime.submit_document_job(runtime.validate_document, "x.pdf")
    runtime._restarts.clear()
    runtime.submit_document_job(runtime.validate_document, "inexistente.pdf").exception(timeout=60)


def test_viewer_shows_clear_message_and_offers_manual_reopen(fresh_runtime):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from src.ui.viewer_view import Viewer
    app = QApplication.instance() or QApplication([])
    class DeadDocument:
        page_count, stale, is_closed = 3, True, False
        def render_future(self, *_args):
            raise runtime.DocumentRuntimeRestarted("O processo de leitura foi reiniciado.")
        def close(self): self.is_closed = True
    reopened = []
    document = DeadDocument()
    viewer = Viewer(document, "Teste", lambda _duration: None, reopen=lambda: reopened.append(True))
    viewer.show(); app.processEvents()
    assert viewer.runtime_lost and not viewer.shield.isHidden() and viewer.viewer_content.isHidden()
    assert viewer.cache_size == 0 and viewer.image.pixmap().isNull()
    assert viewer.resume.text() == "Reabrir documento" and not viewer.resume.isHidden()
    viewer.resume_view()  # focus return must not reveal anything
    assert viewer.viewer_content.isHidden()
    viewer.resume.click(); app.processEvents()
    from PySide6.QtTest import QTest
    QTest.qWait(20); app.processEvents()
    assert reopened == [True] and document.is_closed
