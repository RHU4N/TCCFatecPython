"""Etapas 05/06 — importação em lote, Entrada, Lixeira recuperável e integridade.

Tudo em LibraryRoot temporária com documentos sintéticos."""
import _winapi
import json
import os
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.services.batch_import_service import (CANCELADO, DUPLICADO, DUPLICADO_LIXEIRA, DUPLICADO_LOTE, ERRO, INTEGRADO, INVALIDO, REVISAO,
                                               BatchImportService, ImportRequest, collect_documents)
from src.services.entry_sync_service import EntrySyncService
from src.services.hash_service import compute_sha256
from src.services.integrity_service import LibraryIntegrityService
from src.services.library_paths import LibraryPaths
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.tcc_service import TccService
from src.storage import local_storage as storage_module
from src.storage.local_storage import TRASH_INFO, LocalFolderStorage, RestoreConflict
from tests import synthetic_docs as sd

ADMIN = SimpleNamespace(role="ADMIN", user_id="adm-1", ra="", nome="Equipe da biblioteca")
STUDENT = SimpleNamespace(role="STUDENT", user_id="s-1", ra="123", nome="Aluno")


@pytest.fixture
def lib(tmp_path):
    paths = LibraryPaths(tmp_path / "Library"); paths.ensure_structure()
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    storage.add_course("Gestão Empresarial"); storage.add_course("Análise e Desenvolvimento de Sistemas")
    service = TccService(storage, Mock(), MetadataExtractionService())
    return SimpleNamespace(paths=paths, storage=storage, service=service, engine=BatchImportService(service), tmp=tmp_path)


def make_tcc(folder, name, **kwargs):
    kwargs.setdefault("filler_pages", 0)
    title = kwargs.pop("title", ("SISTEMA FICTÍCIO PARA GESTÃO", f"DE ACERVO {name.upper()}"))
    return sd.cover_tcc(folder / f"{name}.pdf", title=title, **kwargs)


def simulate_external_duplicate(lib, source, digest, title):
    """Integrity fixtures bypass the app by copying files, as Explorer can do."""
    ident = str(uuid.uuid4())
    folder = lib.paths.tcc_root / "Gestão Empresarial" / ident
    folder.mkdir(parents=True)
    shutil.copy2(source, folder / "document.pdf")
    (folder / "metadata.json").write_text(json.dumps({"id": ident, "titulo": title,
        "curso": "Gestão Empresarial", "sha256": digest, "referencia_documento": "document.pdf"}), encoding="utf-8")


def run(lib, files, course="Gestão Empresarial", **kwargs):
    return lib.engine.run([ImportRequest(path, course) for path in files], ADMIN, **kwargs)


def test_batch_imports_many_with_only_the_course_and_preserves_sources(lib):
    sources = [make_tcc(lib.tmp / "origem", f"doc{index}") for index in range(5)]
    hashes = {path: compute_sha256(path) for path in sources}
    summary = run(lib, sources)
    # Uma leitura inicial e uma reconferência estrita sob lock por commit.
    assert summary.count(INTEGRADO) == 5 and summary.catalog_reads == 6
    for path in sources:
        assert path.exists() and compute_sha256(path) == hashes[path]  # origem intacta
    for tcc in lib.service.list():
        stored = lib.storage.get_document_source(tcc)
        assert compute_sha256(stored) == tcc.sha256 and tcc.curso == "Gestão Empresarial"
        assert "curso" in tcc.campos_editados_manual and tcc.titulo and tcc.autores and tcc.ano == "2026"


def test_chosen_course_prevails_over_document_course(lib):
    source = make_tcc(lib.tmp, "curso", course="ELETRÔNICA INDUSTRIAL")
    outcome = run(lib, [source], "Análise e Desenvolvimento de Sistemas").outcomes[0]
    tcc = lib.service.list()[0]
    assert tcc.curso == "Análise e Desenvolvimento de Sistemas"
    assert tcc.evidencias_metadados["curso"]["origem"] == "operador"
    assert "outro curso" in tcc.evidencias_metadados["curso"]["divergencia"] and "outro curso" in outcome.message
    working, changes = lib.service.preview_reextract(tcc)
    assert working.curso == "Análise e Desenvolvimento de Sistemas"
    assert next(item for item in changes if item["campo"] == "curso")["situacao"] == "manual"


def test_inactive_or_unknown_course_is_refused_and_nothing_is_written(lib):
    catalog = lib.storage.course_catalog
    row = catalog.resolve("Gestão Empresarial", catalog.list())
    catalog.set_active(row["id"], False, ADMIN)
    source = make_tcc(lib.tmp, "inativo")
    assert run(lib, [source]).outcomes[0].status == ERRO
    assert run(lib, [source], "Curso Inexistente").outcomes[0].status == ERRO
    assert lib.storage.list_tccs() == [] and source.exists()


def test_duplicates_in_catalog_archive_trash_and_batch(lib):
    first, archived, trashed = (make_tcc(lib.tmp, name) for name in ("a", "b", "c"))
    run(lib, [first, archived, trashed])
    by_name = {tcc.nome_arquivo_original: tcc for tcc in lib.service.list()}
    lib.service.archive(by_name["b.pdf"], ADMIN)
    lib.service.trash(by_name["c.pdf"], ADMIN, "teste")
    copy = lib.tmp / "copia" / "a.pdf"; copy.parent.mkdir(); shutil.copy2(first, copy)
    new = make_tcc(lib.tmp, "novo")
    twin = lib.tmp / "twin.pdf"; shutil.copy2(new, twin)
    summary = run(lib, [copy, archived, trashed, new, twin])
    assert [outcome.status for outcome in summary.outcomes] == [DUPLICADO, DUPLICADO, DUPLICADO_LIXEIRA, INTEGRADO, DUPLICADO_LOTE]
    assert summary.outcomes[2].trash_id == by_name["c.pdf"].id  # sugere restaurar, não restaura
    assert len(lib.storage.list_trash()) == 1 and all(path.exists() for path in (copy, archived, trashed, twin))


def test_same_name_different_hash_is_imported_with_warning(lib):
    first = make_tcc(lib.tmp / "x", "TCC"); second = make_tcc(lib.tmp / "y", "TCC", authors=("DIANA EXEMPLO ROCHA",))
    summary = run(lib, [first, second])
    assert summary.count(INTEGRADO) == 2 and "Mesmo nome" in summary.outcomes[1].message


def test_invalid_files_and_individual_failure_do_not_stop_batch(lib):
    legacy = lib.tmp / "antigo.doc"; legacy.write_bytes(b"doc")
    zero = lib.tmp / "vazio.pdf"; zero.write_bytes(b"")
    broken = lib.tmp / "quebrado.pdf"; broken.write_bytes(b"\0" * 4096)
    good = make_tcc(lib.tmp, "bom")
    summary = run(lib, [legacy, zero, broken, good])
    assert [outcome.status for outcome in summary.outcomes] == [INVALIDO, INVALIDO, INVALIDO, INTEGRADO]
    assert all(path.exists() for path in (legacy, zero, broken))


def test_cancellation_and_expired_session_stop_at_safe_point(lib):
    sources = [make_tcc(lib.tmp, f"c{index}") for index in range(4)]
    calls = []

    def cancel_after_first():
        calls.append(1)
        return len(lib.storage.list_tccs()) >= 1
    summary = run(lib, sources, should_cancel=cancel_after_first)
    assert summary.count(INTEGRADO) == 1 and summary.count(CANCELADO) == 3
    folders = [path for path in lib.paths.tcc_root.rglob("*") if path.is_dir() and len(path.name) == 36]
    assert len(folders) == 1 and (folders[0] / "metadata.json").exists()  # nenhum registro parcial


def test_runtime_failure_is_reported_and_next_items_continue(lib, monkeypatch):
    sources = [make_tcc(lib.tmp, f"r{index}") for index in range(3)]
    original = lib.service.prepare_metadata
    BrokenProcessPool = type("BrokenProcessPool", (RuntimeError,), {})
    state = {"calls": 0}

    def flaky(source, course=""):
        state["calls"] += 1
        if state["calls"] == 2:
            raise BrokenProcessPool()
        return original(source, course)
    monkeypatch.setattr(lib.service, "prepare_metadata", flaky)
    summary = run(lib, sources)
    assert [outcome.status for outcome in summary.outcomes] == [INTEGRADO, ERRO, INTEGRADO]
    assert "reiniciado" in summary.outcomes[1].message and summary.outcomes[1].retryable


def test_source_changed_during_import_is_not_saved(lib, monkeypatch):
    source = make_tcc(lib.tmp, "muda")
    original = lib.service.prepare_metadata

    def change(path, course=""):
        result = original(path, course)
        with open(path, "ab") as stream:
            stream.write(b"%alterado")
        return result
    monkeypatch.setattr(lib.service, "prepare_metadata", change)
    outcome = run(lib, [source]).outcomes[0]
    assert outcome.status == ERRO and "mudou" in outcome.message and lib.storage.list_tccs() == []


def test_two_concurrent_batches_import_the_same_document_once(lib):
    source = make_tcc(lib.tmp, "igual")
    copy = lib.tmp / "outro_pc.pdf"; shutil.copy2(source, copy)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda path: run(lib, [path]), [source, copy]))
    statuses = sorted(result.outcomes[0].status for result in results)
    assert statuses == [DUPLICADO, INTEGRADO] and len(lib.storage.list_tccs()) == 1


def test_student_cannot_import(lib):
    with pytest.raises(PermissionError):
        lib.engine.run([ImportRequest(make_tcc(lib.tmp, "aluno"), "Gestão Empresarial")], STUDENT)


def test_collect_folder_with_subfolders_groups_and_skips_temp_files(tmp_path):
    root = tmp_path / "Lote"
    for relative in ("2023GE/a.pdf", "2023GE/sub/b.docx", "2024GPI/c.pdf", "~$temp.docx", "notas.txt", "solto.pdf"):
        path = root / relative; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(b"x")
    found = {path.name: group for path, group in collect_documents([root])}
    assert found == {"a.pdf": "Lote/2023GE", "b.docx": "Lote/2023GE/sub", "c.pdf": "Lote/2024GPI", "solto.pdf": "Lote"}
    assert {path.name for path, _group in collect_documents([root], include_subfolders=False)} == {"solto.pdf"}


def test_entry_groups_need_course_and_copies_are_removed_only_after_verification(lib):
    entry = EntrySyncService(lib.service, lib.paths.entry_root, lib.paths.data_root / "import")
    ge = make_tcc(lib.paths.entry_root / "2023GE", "ge1")
    other = make_tcc(lib.paths.entry_root / "2021", "sem_curso")
    duplicate = lib.paths.entry_root / "2023GE" / "dup.pdf"; shutil.copy2(ge, duplicate)
    assert entry.pending_groups() == {"2023GE": 2, "2021": 1}
    summary = entry.sync(ADMIN, course_map={"2023GE": "Gestão Empresarial"})
    assert summary.added == 1 and summary.duplicates == 1
    assert [ge.exists(), duplicate.exists()].count(True) == 1 and other.exists()  # duplicado e grupo sem curso preservados
    tcc = lib.service.list()[0]
    assert tcc.curso == "Gestão Empresarial" and compute_sha256(lib.storage.get_document_source(tcc)) == tcc.sha256


def test_entry_keeps_copy_when_removal_not_authorized(lib):
    entry = EntrySyncService(lib.service, lib.paths.entry_root, lib.paths.data_root / "import")
    source = make_tcc(lib.paths.entry_root / "GE", "manter")
    entry.sync(ADMIN, course_map={"GE": "Gestão Empresarial"}, remove_imported=False)
    assert source.exists() and len(lib.service.list()) == 1


def test_incremental_index_sees_record_committed_by_another_computer(lib):
    source = make_tcc(lib.tmp, "concorrente")
    digest = compute_sha256(source)
    original = lib.service.prepare_metadata

    def other_pc_commits_first(path, course=""):
        result = original(path, course)
        other = TccService(LocalFolderStorage(lib.paths.tcc_root, lib.paths.courses_path, lib.paths.trash_root), Mock())
        other.storage.import_prevalidated(path, digest, dict(result))
        return result
    lib.service.prepare_metadata = other_pc_commits_first
    outcome = run(lib, [source]).outcomes[0]
    assert outcome.status == DUPLICADO and len(lib.storage.list_tccs()) == 1


def test_locked_recheck_sees_commit_even_with_unchanged_directory_mtime(lib):
    """Simulates SMB returning the same directory timestamp after another commit."""
    source = make_tcc(lib.tmp, "timestamp")
    run(lib, [make_tcc(lib.tmp, "existente")])
    course_folder = lib.paths.tcc_root / "Gestão Empresarial"
    previous = course_folder.stat()
    original = lib.service.prepare_metadata

    def concurrent_commit(path, course=""):
        result = original(path, course)
        lib.storage.import_prevalidated(path, compute_sha256(path), dict(result))
        os.utime(course_folder, ns=(previous.st_atime_ns, previous.st_mtime_ns))
        return result

    lib.service.prepare_metadata = concurrent_commit
    outcome = run(lib, [source]).outcomes[0]
    assert outcome.status == DUPLICADO and len(lib.storage.refresh()) == 2


def test_locked_recheck_sees_document_moved_to_trash_during_preparation(lib):
    source = make_tcc(lib.tmp, "concorrente_lixeira")
    original = lib.service.prepare_metadata

    def concurrent_trash(path, course=""):
        result = original(path, course)
        tcc = lib.storage.import_prevalidated(path, compute_sha256(path), dict(result))
        lib.storage.move_to_trash(tcc, ADMIN)
        return result

    lib.service.prepare_metadata = concurrent_trash
    outcome = run(lib, [source]).outcomes[0]
    assert outcome.status == DUPLICADO_LIXEIRA
    assert not lib.storage.refresh() and len(lib.storage.list_trash()) == 1 and source.exists()


def test_locked_recheck_aborts_when_another_record_becomes_unreadable(lib, monkeypatch):
    source = make_tcc(lib.tmp, "nao_gravar")
    existing = make_tcc(lib.tmp, "existente_inacessivel")
    run(lib, [existing])
    record = lib.storage.refresh()[0]
    victim = lib.storage.get_document_source(record).parent / "metadata.json"
    # A reconferência sob lock enumera todos os registros (stat) e relê só o
    # que mudou: a falha de rede aparece no acesso ao registro (Etapa 13).
    original_prepare, original_stamp = lib.service.prepare_metadata, storage_module._stamp
    def denied(*paths):
        if victim in paths:
            raise PermissionError("rede indisponível para um registro")
        return original_stamp(*paths)
    def prepare(path, course=""):
        result = original_prepare(path, course)
        monkeypatch.setattr(storage_module, "_stamp", denied)
        return result
    lib.service.prepare_metadata = prepare
    outcome = run(lib, [source]).outcomes[0]
    assert outcome.status == ERRO and source.exists()
    monkeypatch.undo()
    assert len(lib.storage.refresh()) == 1 and victim.exists()


def _separate_batch(root, source, ready, proceed, results):
    """Each process owns its service/cache, like two independent Windows clients."""
    try:
        paths = LibraryPaths(root)
        storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
        service = TccService(storage, Mock())
        def prepare(_source, selected_course=""):
            ready.put(True)
            if not proceed.wait(30):
                raise TimeoutError("Sincronização dos clientes excedeu o prazo")
            return dict(titulo="Documento concorrente", curso=selected_course, autores=["Autor sintético"], ano="2026", status="ATIVO")
        service.prepare_metadata = prepare
        summary = BatchImportService(service).run([ImportRequest(source, "Gestão Empresarial")], ADMIN)
        results.put(summary.outcomes[0].status)
    except Exception as error:
        results.put(type(error).__name__ + ": " + str(error))


def test_two_independent_processes_with_stale_initial_indexes_import_once(lib):
    from multiprocessing import get_context
    source = make_tcc(lib.tmp, "dois_processos")
    ctx = get_context("spawn")
    ready, results, proceed = ctx.Queue(), ctx.Queue(), ctx.Event()
    clients = [ctx.Process(target=_separate_batch, args=(str(lib.paths.library_root), str(source), ready, proceed, results)) for _ in range(2)]
    try:
        for client in clients:
            client.start()
        for _ in clients:
            assert ready.get(timeout=45)
        proceed.set()
        assert sorted(results.get(timeout=45) for _ in clients) == [DUPLICADO, INTEGRADO]
        for client in clients:
            client.join(timeout=10)
            assert client.exitcode == 0
    finally:
        for client in clients:
            if client.is_alive():
                client.terminate()
                client.join(timeout=10)
        ready.close()
        results.close()
    assert len(lib.storage.refresh()) == 1 and source.exists()


# ------------------------------------------------------------------ Lixeira
@pytest.fixture
def trashed(lib):
    run(lib, [make_tcc(lib.tmp, "lix")])
    tcc = lib.service.list()[0]
    lib.service.trash(tcc, ADMIN, "teste")
    return lib, tcc, lib.paths.trash_root / tcc.id


def test_missing_sidecar_is_listed_restorable_and_rebuildable(trashed):
    lib, tcc, folder = trashed
    (folder / TRASH_INFO).unlink()
    row = lib.service.list_trash(ADMIN)[0]
    assert row["integridade"] == "incompleto" and row["sem_registro"] and row["sha256"] == tcc.sha256
    info = lib.service.rebuild_trash_info(tcc.id, ADMIN)
    assert info["reconstruido"] and info["removido_em_utc"] == "" and info["responsavel"] == {}
    assert info["reconstruido_por"]["user_id"] == "adm-1"
    with pytest.raises(FileExistsError):
        lib.service.rebuild_trash_info(tcc.id, ADMIN)
    restored = lib.service.restore_from_trash(tcc.id, ADMIN)
    assert compute_sha256(lib.storage.get_document_source(restored)) == tcc.sha256


def test_corrupted_sidecar_is_never_deleted(trashed):
    lib, tcc, folder = trashed
    (folder / TRASH_INFO).write_text("{corrompido", encoding="utf-8")
    assert lib.service.list_trash(ADMIN)[0]["registro"] == "ilegivel"
    with pytest.raises(FileExistsError):
        lib.service.rebuild_trash_info(tcc.id, ADMIN)
    restored = lib.service.restore_from_trash(tcc.id, ADMIN)
    kept = lib.storage.get_document_source(restored).parent / "deletion_info.ilegivel.json"
    assert kept.read_text(encoding="utf-8") == "{corrompido"


def test_interruption_after_rename_is_completed_from_journal(lib, monkeypatch):
    run(lib, [make_tcc(lib.tmp, "int")])
    tcc = lib.service.list()[0]
    original = storage_module.atomic_write_json

    def fail_sidecar(path, data):
        if str(path).endswith(TRASH_INFO):
            raise OSError("queda de rede simulada")
        return original(path, data)
    monkeypatch.setattr(storage_module, "atomic_write_json", fail_sidecar)
    monkeypatch.setattr(LocalFolderStorage, "_rename_same_volume", staticmethod(lambda source, destination: (
        os.rename(source, destination) if "Lixeira" in str(destination) else (_ for _ in ()).throw(OSError("rede caiu")))))
    monkeypatch.setattr(LocalFolderStorage, "_journal_end", staticmethod(lambda path: None))
    with pytest.raises(OSError):
        lib.storage.move_to_trash(tcc, ADMIN)
    monkeypatch.undo()
    pending = lib.service.trash_operations(ADMIN)
    assert pending[0]["situacao"] == "movida"
    results = lib.service.recover_trash_operations(ADMIN)
    assert results[0]["resultado"] == "concluida"
    info = json.loads((lib.paths.trash_root / tcc.id / TRASH_INFO).read_text(encoding="utf-8"))
    assert info["recuperado"] and info["sha256"] == tcc.sha256 and lib.service.trash_operations(ADMIN) == []


def test_interruption_before_rename_and_ambiguous_states(lib, monkeypatch):
    run(lib, [make_tcc(lib.tmp, "a1"), make_tcc(lib.tmp, "a2")])
    first, second = lib.service.list()
    monkeypatch.setattr(LocalFolderStorage, "_rename_same_volume", staticmethod(lambda *_args: (_ for _ in ()).throw(SystemExit)))
    monkeypatch.setattr(LocalFolderStorage, "_journal_end", staticmethod(lambda path: None))
    for record in (first, second):
        with pytest.raises(SystemExit):
            lib.storage.move_to_trash(record, ADMIN)
    monkeypatch.undo()
    # segundo: as duas pastas existem (cópia manual) -> verificação manual, nada é apagado
    shutil.copytree(lib.storage.get_document_source(second).parent, lib.paths.trash_root / second.id)
    results = {item["id"]: item["resultado"] for item in lib.service.recover_trash_operations(ADMIN)}
    assert results == {first.id: "descartada", second.id: "manual"}
    assert lib.storage.get_document_source(first).exists() and lib.storage.get_document_source(second).exists()
    assert (lib.paths.trash_root / second.id).exists()


def test_restore_conflicts_are_explained_and_nothing_changes(trashed):
    lib, tcc, folder = trashed
    copy = lib.tmp / "reimport.pdf"; shutil.copy2(folder / "document.pdf", copy)
    simulate_external_duplicate(lib, copy, tcc.sha256, "Outro")
    with pytest.raises(RestoreConflict) as error:
        lib.service.restore_from_trash(tcc.id, ADMIN)
    assert error.value.conflicting_id and "SHA-256" in str(error.value)
    assert folder.exists() and compute_sha256(folder / "document.pdf") == tcc.sha256


def test_restore_occupied_destination_and_divergent_hash(trashed):
    lib, tcc, folder = trashed
    destination = lib.paths.tcc_root / "Gestão Empresarial" / tcc.id
    destination.mkdir(parents=True)
    with pytest.raises(RestoreConflict, match="já existe"):
        lib.service.restore_from_trash(tcc.id, ADMIN)
    destination.rmdir()
    with open(folder / "document.pdf", "ab") as stream:
        stream.write(b"x")
    with pytest.raises(ValueError, match="SHA-256"):
        lib.service.restore_from_trash(tcc.id, ADMIN)
    assert folder.exists()


def test_restore_with_renamed_or_removed_course(trashed):
    lib, tcc, _folder = trashed
    catalog = lib.storage.course_catalog
    row = catalog.resolve("Gestão Empresarial", catalog.list())
    catalog.update(row["id"], ADMIN, name="Gestão Empresarial e Negócios")
    restored = lib.service.restore_from_trash(tcc.id, ADMIN)
    assert "renomeado" in restored.restore_warnings["mensagem"] and restored.status == "ATIVO"
    lib.service.trash(restored, ADMIN)
    catalog.remove(row["id"], ADMIN, links={})
    again = lib.service.restore_from_trash(tcc.id, ADMIN)
    assert again.status == "REVISAO" and again.restore_warnings["revisao"]


def test_trash_requires_admin_and_has_no_permanent_delete(lib):
    for action in (lambda: lib.service.list_trash(STUDENT), lambda: lib.service.recover_trash_operations(STUDENT),
                   lambda: lib.service.rebuild_trash_info("x", STUDENT), lambda: lib.service.trash_operations(STUDENT)):
        with pytest.raises(PermissionError):
            action()
    names = dir(LocalFolderStorage) + dir(TccService)
    assert not [name for name in names if any(word in name.casefold() for word in ("empty_trash", "purge", "permanent", "esvaziar"))]


# --------------------------------------------------------------- integridade
def test_integrity_covers_trash_operations_links_hashes_and_courses(trashed):
    lib, tcc, folder = trashed
    run(lib, [make_tcc(lib.tmp, "vivo")])
    alive = lib.service.list()[0]
    document = lib.storage.get_document_source(alive)
    with open(document, "ab") as stream:
        stream.write(b"alterado")
    (folder / TRASH_INFO).unlink()
    _winapi.CreateJunction(str(lib.tmp), str(lib.paths.tcc_root / "atalho"))
    journal = lib.storage.journal_root; journal.mkdir(parents=True, exist_ok=True)
    (journal / f"lixeira-{tcc.id}-0000.json").write_text(json.dumps({"operacao": "LIXEIRA", "id": tcc.id, "origem": f"Outra/{tcc.id}"}), encoding="utf-8")
    metadata = document.parent / "metadata.json"
    raw = json.loads(metadata.read_text(encoding="utf-8")); raw["curso"] = "Curso Apagado"; metadata.write_text(json.dumps(raw), encoding="utf-8")
    before = {path: path.read_bytes() for path in lib.paths.library_root.rglob("*") if path.is_file() and "atalho" not in path.parts}
    scanner = LibraryIntegrityService(lib.paths.tcc_root, lib.paths.trash_root, journal, lib.paths.courses_path)
    quick = scanner.scan()
    deep = scanner.scan(verify_hashes=True)
    types = deep.counts
    for kind in ("LINK_NAO_PERMITIDO", "LIXEIRA_SEM_REGISTRO", "OPERACAO_INTERROMPIDA", "CURSO_NAO_CADASTRADO", "HASH_DIVERGENTE"):
        assert types[kind] >= 1, kind
    assert "HASH_DIVERGENTE" not in quick.counts and deep.trash == 1
    after = {path: path.read_bytes() for path in lib.paths.library_root.rglob("*") if path.is_file() and "atalho" not in path.parts}
    assert after == before  # verificação não destrutiva
    os.rmdir(lib.paths.tcc_root / "atalho")


def test_integrity_reports_same_document_in_catalog_and_trash(trashed):
    lib, tcc, folder = trashed
    copy = lib.tmp / "volta.pdf"; shutil.copy2(folder / "document.pdf", copy)
    simulate_external_duplicate(lib, copy, tcc.sha256, "Reimportado")
    report = LibraryIntegrityService(lib.paths.tcc_root, lib.paths.trash_root).scan()
    assert report.counts["HASH_DUPLICADO_LIXEIRA"] == 1


def test_locked_recheck_aborts_when_a_changed_record_is_unreadable(lib, monkeypatch):
    """Registro alterado depois da leitura e ilegível agora: nada é gravado."""
    source = make_tcc(lib.tmp, "nao_gravar_2")
    run(lib, [make_tcc(lib.tmp, "existente_alterado")])
    record = lib.storage.refresh()[0]
    victim = lib.storage.get_document_source(record).parent / "metadata.json"
    original_prepare, original_read = lib.service.prepare_metadata, storage_module._read_json
    def denied(path, *args, **kwargs):
        if path == victim:
            raise PermissionError("rede indisponível para um registro")
        return original_read(path, *args, **kwargs)
    def prepare(path, course=""):
        result = original_prepare(path, course)
        stat = victim.stat()
        os.utime(victim, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))  # outro PC alterou o registro
        monkeypatch.setattr(storage_module, "_read_json", denied)
        return result
    lib.service.prepare_metadata = prepare
    outcome = run(lib, [source]).outcomes[0]
    assert outcome.status == ERRO and source.exists()
    monkeypatch.undo()
    assert len(lib.storage.refresh()) == 1 and victim.exists()
