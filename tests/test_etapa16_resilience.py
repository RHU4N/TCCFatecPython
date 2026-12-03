import csv
import multiprocessing as mp
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts.backup_library import create_backup, restore_backup, verify_backup
from src.services.batch_import_service import DUPLICADO, ERRO, INTEGRADO, REVISAO, STAGES, BatchImportService, ImportRequest
from src.services.catalog_export import FIELDS, export_inventory
from src.services.entry_sync_service import EntrySyncService
from src.services.hash_service import compute_sha256
from src.services.import_journal import ImportJournal, PROCESSING
from src.services.library_paths import LibraryPaths
from src.services.log_service import LogService
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.tcc_service import TccService
from src.storage.local_storage import CatalogConflict, LocalFolderStorage
from tests.synthetic_docs import cover_tcc


ADMIN = SimpleNamespace(role="ADMIN", user_id="sintetico", ra="", nome="Equipe Sintética")
STUDENT = SimpleNamespace(role="STUDENT")
COURSE = "Gestão Empresarial"
EDIT = {"titulo": "Título conferido", "autores": ["Pessoa Sintética"], "ano": "2025", "curso": COURSE}


def library(root):
    paths = LibraryPaths(root)
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    return TccService(storage, LogService(paths.logs_root, ADMIN), MetadataExtractionService())


def make_library(root):
    paths = LibraryPaths(root)
    paths.ensure_structure()
    service = library(root)
    service.storage.add_course(COURSE)
    return service


def selected(service, ident):
    return next(record for record in service.list() if record.id == ident)


def _checkpoint_process(root, batch_id, sources, where):
    service = library(root)
    batch = BatchImportService(service)
    journal = ImportJournal(service.storage)

    def runner(items, progress, cancel):
        def interrupt(position, total, stage, outcome, request):
            if position == 1 and ((where == "before" and stage == STAGES[2]) or (where == "after" and outcome)):
                os._exit(71)
            progress(position, total, stage, outcome, request)

        return batch.run(items, ADMIN, interrupt, cancel)

    journal.run(batch_id, ADMIN, runner, lambda *_: None, lambda: False, mode="manual",
                requests=[ImportRequest(path, COURSE) for path in sources])


@pytest.mark.parametrize("where", ["before", "after"])
def test_process_exit_resume_reconciles_and_preserves_origins(tmp_path, where):
    root = tmp_path / "Library"
    service = make_library(root)
    journal = ImportJournal(service.storage)
    batch_id = journal.new_id()
    sources = [cover_tcc(tmp_path / f"a{i}.pdf", title=("ACERVO SINTÉTICO", f"DOCUMENTO {i}"),
                         date="" if i == 0 else "2025", filler_pages=0) for i in range(3)]
    hashes = [compute_sha256(source) for source in sources]
    context = mp.get_context("spawn")
    process = context.Process(target=_checkpoint_process, args=(root, batch_id, sources, where))
    process.start()
    try:
        process.join(45)
        assert process.exitcode == 71
    finally:
        if process.is_alive():
            process.terminate()
            process.join()
    assert journal.interrupted(ADMIN)[0][1] == batch_id
    _data, items, _closed = journal.get(batch_id, ADMIN)
    assert items[0].status == PROCESSING
    removed = sources[-1].with_name("movido.pdf")
    sources[-1].rename(removed)
    with pytest.raises(PermissionError):
        journal.get(batch_id, STUDENT)

    engine = BatchImportService(service)
    runner = lambda rows, progress, cancel: engine.run(rows, ADMIN, progress, cancel)
    result = journal.run(batch_id, ADMIN, runner, lambda *_: None, lambda: False, mode="manual")
    assert [item.status for item in result.outcomes] == [REVISAO, INTEGRADO, ERRO]
    if where == "after":
        assert "confirmado" in result.outcomes[0].message
    assert result.outcomes[0].tcc_id == items[0].request.record_id
    assert [compute_sha256(source) for source in (*sources[:2], removed)] == hashes
    saved = library(root).list()
    assert len(saved) == 2 and {item.sha256 for item in saved} == set(hashes[:2])
    journal.close(batch_id, ADMIN)
    assert journal.interrupted(ADMIN) == []
    with pytest.raises(ValueError, match="encerrado"):
        journal.run(batch_id, ADMIN, runner, lambda *_: None, lambda: False, mode="manual")


def test_changed_source_and_failed_publication(tmp_path, monkeypatch):
    service = make_library(tmp_path / "Library")
    source = cover_tcc(tmp_path / "a.pdf", filler_pages=0)
    journal = ImportJournal(service.storage)
    ident = journal.new_id()

    def interrupt(rows, *_):
        raise ConnectionError("mídia indisponível")

    with pytest.raises(ConnectionError):
        journal.run(ident, ADMIN, interrupt, lambda *_: None, lambda: False, mode="manual", requests=[ImportRequest(source, COURSE)])
    source.write_bytes(b"conteudo diferente")
    engine = BatchImportService(service)
    result = journal.run(ident, ADMIN, lambda rows, progress, cancel: engine.run(rows, ADMIN, progress, cancel),
                         lambda *_: None, lambda: False, mode="manual")
    assert result.outcomes[0].status == ERRO and "mudou" in result.outcomes[0].message

    good = cover_tcc(tmp_path / "novo.pdf", filler_pages=0)

    def unavailable(*_):
        raise OSError("Compartilhamento indisponível na publicação")

    monkeypatch.setattr(service.storage, "_rename_same_volume", unavailable)
    result = engine.run([ImportRequest(good, COURSE)], ADMIN)
    assert result.outcomes[0].status == ERRO
    assert not service.storage.list_tccs(strict=True)
    assert not list(service.storage.root.rglob("document.pdf"))


def _operation(root, ident, action, barrier, finish, result, winner):
    try:
        service = library(root)
        tcc = selected(service, ident)
        preview = service.preview_reextract(tcc)[0] if action == "reprocess" else None
        barrier.wait(25)
        if not winner and not finish.wait(25):
            raise TimeoutError("Outra estação não concluiu a ação.")
        if action == "approval":
            service.update(tcc, EDIT, mark_reviewed=True)
        elif action == "edit":
            service.update(tcc, {"titulo": "Título editado em outra estação"})
        elif action == "reprocess":
            service.apply_reextract(tcc, preview)
        elif action == "archive":
            service.archive(tcc, ADMIN)
        else:
            service.trash(tcc, ADMIN, "Ensaio sintético")
        result.put("saved")
    except Exception as error:
        result.put(type(error).__name__)
    finally:
        if winner:
            finish.set()


@pytest.mark.parametrize("first,second", [("edit", "edit"), ("approval", "approval"), ("archive", "approval"),
                                             ("trash", "approval"), ("edit", "reprocess")])
def test_independent_processes_reject_stale_administrative_actions(tmp_path, first, second):
    root = tmp_path / "Library"
    service = make_library(root)
    source = cover_tcc(tmp_path / "a.pdf", date="", filler_pages=0)
    item = service.add(source, selected_course=COURSE)
    context = mp.get_context("spawn")
    barrier, done, result = context.Barrier(2), context.Event(), context.Queue()
    processes = [context.Process(target=_operation, args=(root, item.id, action, barrier, done, result, index == 0))
                 for index, action in enumerate((first, second))]
    try:
        for process in processes:
            process.start()
        assert sorted(result.get(timeout=35) for _ in processes) == [CatalogConflict.__name__, "saved"]
    finally:
        for process in processes:
            process.join(5)
            if process.is_alive():
                process.terminate()
                process.join()
    assert source.is_file()
    current = library(root)
    if first == "trash":
        assert current.list() == [] and current.list_trash(ADMIN)[0]["sha256"] == item.sha256
    else:
        assert selected(current, item.id).sha256 == item.sha256


def _racing_import(root, source, mode, barrier, result):
    try:
        service = library(root)
        original = service.prepare_metadata

        def prepare(*args, **kwargs):
            metadata = original(*args, **kwargs)
            barrier.wait(25)
            return metadata

        service.prepare_metadata = prepare
        if mode == "manual":
            from src.storage.local_storage import DuplicateDocument
            try:
                service.add(source, selected_course=COURSE)
            except DuplicateDocument:
                result.put(DUPLICADO)
            else:
                result.put("saved")
        else:
            requests = [ImportRequest(source, COURSE)]
            if mode == "entry":
                paths = LibraryPaths(root)
                direct = EntrySyncService(service, paths.entry_root, paths.data_root / "import")
                summary = direct.run_requests(ADMIN, requests)
            else:
                summary = BatchImportService(service).run(requests, ADMIN)
            status = summary.outcomes[0].status
            result.put("saved" if status in {REVISAO, INTEGRADO} else status)
    except Exception as error:
        result.put(type(error).__name__)


@pytest.mark.parametrize("other", ["manual", "entry"])
def test_batch_deduplicates_other_import_paths_in_independent_processes(tmp_path, other):
    root = tmp_path / "Library"
    make_library(root)
    source = cover_tcc(tmp_path / "original.pdf", filler_pages=0)
    second = root / "Entrada" / "copia.pdf"
    second.write_bytes(source.read_bytes())
    context = mp.get_context("spawn")
    barrier, result = context.Barrier(2), context.Queue()
    processes = [context.Process(target=_racing_import, args=(root, path, mode, barrier, result))
                 for path, mode in ((source, "batch"), (second, other))]
    try:
        for process in processes:
            process.start()
        assert sorted(result.get(timeout=40) for _ in processes) == [DUPLICADO, "saved"]
    finally:
        for process in processes:
            process.join(5)
            if process.is_alive():
                process.terminate()
                process.join()
    assert len(library(root).list()) == 1
    assert compute_sha256(source) == compute_sha256(second)


def _import_waiting_for_edit(root, source, ready, edited, result):
    service = library(root)
    original = service.prepare_metadata

    def prepare(*args, **kwargs):
        metadata = original(*args, **kwargs)
        ready.set()
        if not edited.wait(25):
            raise TimeoutError("Edição concorrente não concluída.")
        return metadata

    service.prepare_metadata = prepare
    outcome = BatchImportService(service).run([ImportRequest(source, COURSE)], ADMIN).outcomes[0]
    result.put(outcome.status)


def test_batch_preserves_an_edit_from_another_process_after_its_initial_scan(tmp_path):
    root = tmp_path / "Library"
    service = make_library(root)
    source = cover_tcc(tmp_path / "original.pdf", filler_pages=0)
    tcc = service.add(source, selected_course=COURSE)
    new_source = cover_tcc(tmp_path / "novo.pdf", title=("TRABALHO SINTÉTICO", "OUTRO TÍTULO"), filler_pages=0)
    context = mp.get_context("spawn")
    ready, edited, result = context.Event(), context.Event(), context.Queue()
    process = context.Process(target=_import_waiting_for_edit, args=(root, new_source, ready, edited, result))
    process.start()
    try:
        assert ready.wait(30)
        service.update(tcc, {"titulo": "Edição preservada"})
        edited.set()
        assert result.get(timeout=35) in {INTEGRADO, REVISAO}
    finally:
        edited.set()
        process.join(5)
        if process.is_alive():
            process.terminate()
            process.join()
    current = library(root)
    assert len(current.list()) == 2
    assert selected(current, tcc.id).titulo == "Edição preservada"


def test_inventory_filters_all_rows_and_protects_cells(tmp_path):
    service = make_library(tmp_path / "Library")
    for index in range(30):
        source = cover_tcc(tmp_path / f"in-{index}.pdf", title=("ESTUDO SINTÉTICO", f"ITEM {index}"), filler_pages=0)
        item = service.add(source, selected_course=COURSE)
        service.update(item, {"titulo": f"  =FÓRMULA {index}", "orientador": "+123", "resumo": "\t@exemplo",
                              "autores": ["-Nome Sintético"], "palavras_chave": ["Teste", "@termo"]})
    destination = tmp_path / "inventario.csv"
    with pytest.raises(PermissionError):
        export_inventory(service, STUDENT, destination)
    assert not destination.exists()
    assert export_inventory(service, ADMIN, destination, lambda item: item.titulo.endswith("7")) == 3
    assert export_inventory(service, ADMIN, destination) == 30
    assert destination.read_bytes().startswith(b"\xef\xbb\xbf")
    with destination.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter=";"))
    assert tuple(rows[0]) == FIELDS and len(rows) == 30
    assert rows[0]["Título"].startswith("'  =FÓRMULA")
    assert rows[0]["Orientador"] == "'+123" and rows[0]["Resumo"] == "'\t@exemplo"
    assert rows[0]["Autores"].startswith("'-") and rows[0]["Data de atualização (UTC)"]


def test_backup_verified_after_loss_and_corruption_in_isolated_destination(tmp_path):
    root = tmp_path / "Library"
    service = make_library(root)
    source = cover_tcc(tmp_path / "entrada.pdf", filler_pages=0)
    item = service.add(source, selected_course=COURSE)
    service.trash(item, ADMIN)
    second = cover_tcc(tmp_path / "b.pdf", title=("ITEM SINTÉTICO", "EM REVISÃO"), date="", filler_pages=0)
    review = service.add(second, selected_course=COURSE)
    journal = ImportJournal(service.storage)
    batch_id = journal.new_id()
    journal.run(batch_id, ADMIN, lambda *_: pytest.fail("lote cancelado"), lambda *_: None, lambda: True,
                mode="manual", requests=[ImportRequest(second, COURSE)])
    paths = LibraryPaths(root)
    paths.admins_path.write_text("{}", encoding="utf-8")
    paths.students_path.parent.mkdir()
    paths.students_path.write_text("{}", encoding="utf-8")
    pending = service.storage.journal_root / "exemplo.json"
    pending.parent.mkdir(exist_ok=True)
    pending.write_text("{}", encoding="utf-8")
    settings = tmp_path / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    backup = tmp_path / "backup"
    count = create_backup(root, settings, backup)
    assert count == verify_backup(backup)
    document = service.storage.get_document_source(review)
    document.unlink()
    (document.parent / "metadata.json").write_bytes(b"corrompido")
    paths.courses_path.unlink()
    restored = tmp_path / "isolado"
    assert restore_backup(backup, restored) == count
    restored_service = library(restored / "Library")
    restored_tcc = selected(restored_service, review.id)
    assert compute_sha256(restored_service.storage.get_document_source(restored_tcc)) == review.sha256
    assert (restored / "Library" / "Lixeira" / item.id / "document.pdf").is_file()
    assert (restored / "Library" / "Dados" / "operacoes" / "exemplo.json").exists()
    assert ImportJournal(restored_service.storage).interrupted(ADMIN)[0][1] == batch_id
    assert not document.exists()
    with pytest.raises(FileExistsError):
        restore_backup(backup, root)
    (backup / "App" / "Data" / "settings.json").write_bytes(b"corrompido")
    with pytest.raises(ValueError, match="SHA-256"):
        restore_backup(backup, tmp_path / "recusado")
    assert not (tmp_path / "recusado").exists()


def test_corrupt_journal_and_modified_retry_handled_cleanly(tmp_path):
    service = make_library(tmp_path / "Library")
    journal = ImportJournal(service.storage)
    valid_id = journal.new_id()
    valid_src = cover_tcc(tmp_path / "valido.pdf", filler_pages=0)
    journal.run(valid_id, ADMIN, lambda *_: None, lambda *_: None, lambda: True,
                mode="manual", requests=[ImportRequest(valid_src, COURSE)])

    corrupt_meta = journal.root / journal.new_id()
    corrupt_meta.mkdir(parents=True)
    (corrupt_meta / "lote.json").write_text("{corrupt", encoding="utf-8")

    corrupt_item = journal.root / journal.new_id()
    corrupt_item.mkdir(parents=True)
    (corrupt_item / "lote.json").write_text(
        '{"version":1,"id":"' + corrupt_item.name + '","created":"2026-11-28T12:00:00+00:00","mode":"manual","items":[{"id":"'
        + journal.new_id() + '","source":"' + str(valid_src).replace("\\", "\\\\") + '","course":"' + COURSE
        + '","group":"","remove":false,"error":""}]}',
        encoding="utf-8",
    )
    (corrupt_item / "000000.json").write_text("{bad-item", encoding="utf-8")

    assert [entry[1] for entry in journal.interrupted(ADMIN)] == [valid_id]
    with pytest.raises(ValueError, match="corrompido"):
        journal.get(corrupt_meta.name, ADMIN)
    with pytest.raises(ValueError, match="corrompido"):
        journal.get(corrupt_item.name, ADMIN)

    # File missing during initial fingerprint then modified before retry
    retry_id = journal.new_id()
    changing = cover_tcc(tmp_path / "alterado.pdf", filler_pages=0)
    changing_shadow = changing.with_name("oculto.pdf")
    retry_folder = journal._folder(retry_id)
    retry_folder.mkdir(parents=True)
    journal._create(retry_folder, [ImportRequest(changing, COURSE)], "manual")
    changing.rename(changing_shadow)
    engine = BatchImportService(service)
    first = journal.run(retry_id, ADMIN, lambda rows, p, c: engine.run(rows, ADMIN, p, c), lambda *_: None, lambda: False, mode="manual")
    assert first.outcomes[0].status == ERRO and "indisponível" in first.outcomes[0].message

    # Reconnect modified file: must update outcome message and still refuse import
    changing_shadow.write_bytes(b"conteudo alterado")
    changing_shadow.rename(changing)
    second = journal.run(retry_id, ADMIN, lambda rows, p, c: engine.run(rows, ADMIN, p, c), lambda *_: None, lambda: False, mode="manual")
    assert second.outcomes[0].status == ERRO and "mudou" in second.outcomes[0].message
    assert not service.list()


def test_recovered_import_dialog_button_layout(tmp_path):
    from PySide6.QtWidgets import QApplication
    from src.ui.import_dialog import ImportDialog

    _app = QApplication.instance() or QApplication([])
    service = make_library(tmp_path / "Library")
    source = cover_tcc(tmp_path / "ui_lote.pdf", filler_pages=0)
    journal = ImportJournal(service.storage)
    batch_id = journal.new_id()
    journal.run(batch_id, ADMIN, lambda *_: None, lambda *_: None, lambda: True,
                mode="manual", requests=[ImportRequest(source, COURSE)])
    recovered = journal.get(batch_id, ADMIN)
    dialog = ImportDialog(service, ADMIN, recovered=recovered)
    try:
        assert dialog.start_button.isHidden()
        assert dialog.start_button not in dialog._action_buttons
        assert dialog.retry_button is dialog._action_buttons[0]
        assert dialog.retry_button.property("variant") == "primary"
        assert dialog.end_batch_button in dialog._action_buttons
    finally:
        dialog.close()

