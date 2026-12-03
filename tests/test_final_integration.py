"""Final P0 regressions: independent clients, shared commit boundary and read-only startup."""
from multiprocessing import get_context
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
import pytest

from src.main import prepare_library
from src.services.authentication import LocalAuthenticationProvider
from src.services.batch_import_service import BatchImportService, ImportRequest
from src.services.entry_sync_service import EntrySyncService
from src.services.hash_service import compute_sha256
from src.services.library_paths import LibraryPaths
from src.services.settings_service import AppSettings, SharedSettingsService
from src.services.tcc_service import TccService
from src.services.user_repository import UserRepository, AccountStoreUnavailable
from src.storage.local_storage import LocalFolderStorage, DuplicateDocument

ADMIN = SimpleNamespace(role="ADMIN", user_id="synthetic", nome="Equipe sintética", ra="")


def _client(root, source, mode, course, barrier, synchronize_preparation, results):
    try:
        paths = LibraryPaths(root)
        storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
        service = TccService(storage, Mock())
        def prepare(_source, selected_course="", **_data):
            if synchronize_preparation:
                barrier.wait(timeout=30)
            return dict(titulo="Documento sintético concorrente", autores=["Autor Exemplo"],
                        curso=selected_course, ano="2026", status="ATIVO")
        service.prepare_metadata = prepare
        if not synchronize_preparation:
            barrier.wait(timeout=30)
        if mode == "manual":
            service.add(Path(source), selected_course=course)
            result = "INTEGRADO"
        elif mode == "direct":
            metadata = prepare(source, course)
            storage.import_prevalidated(source, compute_sha256(source), metadata)
            result = "INTEGRADO"
        elif mode == "restore":
            storage.restore_from_trash(Path(source).name, ADMIN)
            result = "INTEGRADO"
        elif mode == "entry":
            summary = EntrySyncService(service, paths.entry_root, paths.data_root / "import").sync(
                ADMIN, course_map={"ADS": course}, remove_imported=False)
            result = "INTEGRADO" if summary.added == 1 else summary.items[0].status
        else:
            result = BatchImportService(service).run([ImportRequest(Path(source), course)], ADMIN).outcomes[0].status
        results.put(result)
    except DuplicateDocument as error:
        results.put("DUPLICADO_LIXEIRA" if error.origin == "lixeira" else "DUPLICADO")
    except Exception as error:
        results.put(type(error).__name__ + ": " + str(error))


@pytest.fixture
def library(tmp_path):
    paths = LibraryPaths(tmp_path / "Library")
    paths.ensure_structure()
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    storage.add_course("ADS")
    storage.add_course("GE")
    source = tmp_path / "original.pdf"
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Documento sintético imutável")
    document.save(source)
    document.close()
    return paths, storage, source


def _race(paths, source, modes, synchronize_preparation=True, restore_id=None):
    context = get_context("spawn")
    barrier, results = context.Barrier(2), context.Queue()
    entry_source = paths.entry_root / "ADS" / "outro-nome.pdf"
    entry_source.parent.mkdir(parents=True, exist_ok=True)
    entry_source.write_bytes(source.read_bytes())
    clients = []
    for index, mode in enumerate(modes):
        selected = str(paths.trash_root / restore_id) if mode == "restore" else str(entry_source if mode == "entry" else source)
        clients.append(context.Process(target=_client, args=(str(paths.library_root), selected, mode,
                        "ADS" if index == 0 else "GE", barrier, synchronize_preparation, results)))
    try:
        for client in clients:
            client.start()
        statuses = [results.get(timeout=60) for _ in clients]
        for client in clients:
            client.join(timeout=10)
            assert client.exitcode == 0
        return statuses
    finally:
        for client in clients:
            if client.is_alive():
                client.terminate()
                client.join(timeout=10)
        results.close()


@pytest.mark.parametrize("modes", [("manual", "batch"), ("batch", "batch"), ("manual", "entry"), ("direct", "batch")])
@pytest.mark.parametrize("iteration", range(3))
def test_independent_clients_recheck_hash_under_same_lock(library, modes, iteration):
    paths, storage, source = library
    digest = compute_sha256(source)
    statuses = _race(paths, source, modes)
    assert sorted(statuses) == ["DUPLICADO", "INTEGRADO"], statuses
    rows = storage.refresh()
    assert len(rows) == 1 and rows[0].sha256 == digest
    metadata = list(paths.tcc_root.rglob("metadata.json"))
    assert len(metadata) == 1 and (metadata[0].parent / "document.pdf").is_file()
    assert len(list(paths.tcc_root.glob("*/*/"))) == 1
    assert compute_sha256(source) == digest and not list(paths.library_root.rglob("*.lock"))


@pytest.mark.parametrize("mode", ["manual", "batch", "direct"])
def test_restore_and_import_never_create_a_second_copy(library, mode):
    paths, storage, source = library
    tcc = storage.add_tcc(source, curso="ADS", titulo="Restaurável")
    storage.move_to_trash(tcc, ADMIN)
    statuses = _race(paths, source, ("restore", mode), synchronize_preparation=False, restore_id=tcc.id)
    assert statuses.count("INTEGRADO") == 1 and any(value.startswith("DUPLICADO") for value in statuses), statuses
    assert len(storage.refresh()) == 1 and storage.list_trash() == []
    assert compute_sha256(source) == tcc.sha256


def test_manual_creation_rejects_archived_and_trashed_content(library):
    _paths, storage, source = library
    tcc = storage.add_tcc(source, curso="ADS", titulo="Preservado")
    tcc.status = "ARQUIVADO"
    storage.update_tcc(tcc)
    with pytest.raises(DuplicateDocument):
        storage.add_tcc(source, curso="GE")
    storage.move_to_trash(tcc, ADMIN)
    with pytest.raises(DuplicateDocument) as error:
        storage.add_tcc(source, curso="GE")
    assert error.value.origin == "lixeira" and len(storage.list_trash()) == 1


def test_initialized_library_startup_never_writes_administrative_folders(library, monkeypatch):
    paths, storage, source = library
    users = UserRepository(paths.users_path, paths.courses_path)
    users.bootstrap_admin("admin", "Equipe Teste", "senha-sintetica-1")
    student = users.register_student("12345", "Aluno Exemplo", "aluno@aluno.cps.sp.gov.br", "ADS", "senha-sintetica-2", "senha-sintetica-2")
    storage.add_tcc(source, curso="ADS")
    before = sorted(str(path) for path in paths.library_root.rglob("*"))
    original = Path.mkdir
    def readonly(path, *args, **kwargs):
        if path.is_relative_to(paths.library_root):
            raise AssertionError("Startup attempted administrative mkdir")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "mkdir", readonly)
    monkeypatch.chdir(source.parent)
    prepare_library(paths, users, SharedSettingsService(paths.data_root), AppSettings(str(paths.library_root)))
    assert LocalAuthenticationProvider(users).authenticate(student.ra, "senha-sintetica-2").role == "STUDENT"
    readonly_storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    assert len(readonly_storage.refresh()) == 1
    assert sorted(str(path) for path in paths.library_root.rglob("*")) == before


def test_incomplete_existing_installation_does_not_enable_bootstrap(library):
    paths, _storage, _source = library
    users = UserRepository(paths.users_path, paths.courses_path)
    users.bootstrap_admin("admin", "Equipe Teste", "senha-sintetica-1")
    paths.tcc_root.rename(paths.library_root.parent / "TCCs-offline")
    with pytest.raises(FileNotFoundError, match="Instalação incompleta"):
        prepare_library(paths, users, SharedSettingsService(paths.data_root), AppSettings(str(paths.library_root)))
    assert not users.needs_bootstrap() and not paths.tcc_root.exists()


def test_unreadable_admin_store_never_creates_folders_or_bootstraps(library, monkeypatch):
    paths, _storage, _source = library
    users = UserRepository(paths.users_path, paths.courses_path)
    original = Path.read_text
    users.bootstrap_admin("admin", "Equipe Teste", "senha-sintetica-1")
    def denied(path, *args, **kwargs):
        if path == users.admins_path:
            raise PermissionError("administrative store unavailable")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(AccountStoreUnavailable):
        prepare_library(paths, users, SharedSettingsService(paths.data_root), AppSettings(str(paths.library_root)))
