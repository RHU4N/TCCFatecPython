"""Archive and Lixeira. Permanent deletion was formally replaced in Etapa 02:
the application never removes a document; it only moves the record folder."""
from dataclasses import replace
import json
import os
from types import SimpleNamespace
from unittest import mock
from unittest.mock import Mock
import pymupdf
import pytest

from src.models.tcc import Tcc
from src.services.hash_service import compute_sha256
from src.services.integrity_service import LibraryIntegrityService
from src.services.tcc_service import TccService
from src.storage.local_storage import LocalFolderStorage, TRASH_INFO


@pytest.fixture
def catalog(tmp_path):
    source = tmp_path / "source.pdf"
    doc = pymupdf.open(); doc.new_page(); doc.save(source); doc.close()
    storage = LocalFolderStorage(tmp_path / "TCCs")
    item = storage.add_tcc(source, titulo="Trabalho", autores=["Ana"], curso="ADS", ano="2025")
    logger = Mock()
    service = TccService(storage, logger)
    admin = SimpleNamespace(role="ADMIN", user_id="adm-1", ra="admin", nome="Equipe")
    return service, item, admin, tmp_path


def test_archive_restore_preserves_document_status_and_integrity(catalog):
    service, item, admin, _tmp = catalog
    source = service.storage.get_document_source(item)
    original = source.read_bytes()
    service.archive(item, admin)
    assert service.storage.list_tccs()[0].status == "ARQUIVADO"
    assert service.search() == [] and source.read_bytes() == original
    report = LibraryIntegrityService(service.storage.root).scan()
    assert report.active == 0 and not any(issue.type == "ATIVO_INCOMPLETO" for issue in report.issues)
    service.restore(item, admin)
    assert item.status == "ATIVO" and service.search() == [item]
    item.status = "REVISAO"
    service.archive(item, admin); service.restore(item, admin)
    assert item.status == "REVISAO" and service.search() == []


def test_no_permanent_delete_api_exists(catalog):
    service, _item, _admin, _tmp = catalog
    assert not hasattr(service, "delete") and not hasattr(service.storage, "delete_tcc")


def test_trash_requires_admin_and_preserves_bytes_hash_and_metadata(catalog):
    service, item, admin, tmp = catalog
    student = SimpleNamespace(role="STUDENT")
    for method in (service.archive, service.restore, service.trash):
        with pytest.raises(PermissionError): method(item, student)
    with pytest.raises(PermissionError): service.list_trash(student)
    with pytest.raises(PermissionError): service.restore_from_trash(item.id, student)
    source = service.storage.get_document_source(item)
    folder, original_bytes = source.parent, source.read_bytes()
    original_meta = (folder / "metadata.json").read_bytes()
    info = service.trash(item, admin, "duplicado no acervo")
    destination = tmp / "Lixeira" / item.id
    assert not folder.exists() and destination.is_dir()
    assert (destination / source.name).read_bytes() == original_bytes
    assert compute_sha256(destination / source.name) == item.sha256
    assert (destination / "metadata.json").read_bytes() == original_meta
    recorded = json.loads((destination / TRASH_INFO).read_text(encoding="utf-8"))
    assert recorded["sha256"] == item.sha256 and recorded["status_original"] == "ATIVO" and recorded["motivo"] == "duplicado no acervo"
    assert recorded["responsavel"]["ra"] == "admin" and recorded["pasta_original"] == f"ADS/{item.id}" and info["id"] == item.id
    assert service.list() == [] and service.storage.list_tccs() == [] and service.search() == []
    listed = service.list_trash(admin)
    assert [row["trash_id"] for row in listed] == [item.id] and listed[0]["titulo"] == "Trabalho"
    event_types = [call.args[0] for call in service.logger.event.call_args_list]
    assert "TCC_TRASHED" in event_types and "TCC_DELETED" not in event_types


def test_restore_from_trash_returns_record_with_status_and_same_bytes(catalog):
    service, item, admin, tmp = catalog
    service.archive(item, admin)
    original = service.storage.get_document_source(item).read_bytes()
    service.trash(item, admin)
    restored = service.restore_from_trash(item.id, admin)
    assert restored.status == "ARQUIVADO" and restored.id == item.id
    document = service.storage.get_document_source(restored)
    assert document.read_bytes() == original and not (document.parent / TRASH_INFO).exists()
    assert not (tmp / "Lixeira" / item.id).exists() and service.list_trash(admin) == []
    assert [tcc.id for tcc in service.storage.list_tccs()] == [item.id]
    assert "TCC_RESTORED_FROM_TRASH" in [call.args[0] for call in service.logger.event.call_args_list]


def test_restore_conflict_never_overwrites_existing_folder(catalog):
    service, item, admin, tmp = catalog
    folder = service.storage.get_document_source(item).parent
    service.trash(item, admin)
    folder.mkdir(parents=True); (folder / "intruso.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        service.restore_from_trash(item.id, admin)
    assert (folder / "intruso.txt").read_text(encoding="utf-8") == "keep" and (tmp / "Lixeira" / item.id).is_dir()


def test_trash_destination_conflict_and_failed_move_keep_the_record(catalog):
    service, item, admin, tmp = catalog
    source = service.storage.get_document_source(item)
    occupied = tmp / "Lixeira" / item.id; occupied.mkdir(parents=True)
    with pytest.raises(FileExistsError): service.trash(item, admin)
    assert source.exists() and service.list() == [item]
    occupied.rmdir()
    error = OSError("cross-volume"); error.winerror = 17
    with mock.patch("src.storage.local_storage.os.rename", side_effect=error):
        with pytest.raises(ValueError, match="volumes diferentes"):
            service.trash(item, admin)
    assert source.exists() and service.list() == [item]
    with mock.patch("src.storage.local_storage.atomic_write_json", side_effect=OSError("disco cheio")):
        with pytest.raises(OSError): service.trash(item, admin)
    assert source.exists() and not (tmp / "Lixeira" / item.id).exists()


def test_trash_refuses_changed_document_hash(catalog):
    service, item, admin, _tmp = catalog
    source = service.storage.get_document_source(item)
    source.write_bytes(source.read_bytes() + b"\n%alterado")
    with pytest.raises(ValueError, match="SHA-256"): service.trash(item, admin)
    assert source.exists()


@pytest.mark.parametrize("reference", ["../outside/document.pdf", "ADS/../outside/document.pdf", "ADS/document.pdf", "document.pdf", "ADS/other/document.pdf"])
def test_trash_rejects_traversal_and_wrong_identity(catalog, reference):
    service, item, admin, tmp = catalog
    source = service.storage.get_document_source(item)
    outside = tmp / "outside"; outside.mkdir(); (outside / "keep.txt").write_text("keep")
    forged = replace(item, referencia_documento=reference)
    with pytest.raises((ValueError, FileNotFoundError)):
        service.trash(forged, admin)
    assert source.exists() and (outside / "keep.txt").read_text() == "keep"


def test_trash_checks_persisted_identity(catalog):
    service, item, admin, _tmp = catalog
    source = service.storage.get_document_source(item)
    meta = source.parent / "metadata.json"
    raw = json.loads(meta.read_text(encoding="utf-8")); raw["id"] = "another"
    meta.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError): service.trash(item, admin)
    assert source.exists()


def test_restore_rejects_unsafe_trash_ids(catalog):
    service, _item, admin, _tmp = catalog
    for value in ("..", "../TCCs", "a/b", "NUL", "C:"):
        with pytest.raises(ValueError): service.restore_from_trash(value, admin)


def test_docx_record_goes_to_trash_and_back(tmp_path):
    from docx import Document
    word = tmp_path / "trabalho.docx"; document = Document(); document.add_paragraph("Texto sintético"); document.save(word)
    storage = LocalFolderStorage(tmp_path / "TCCs")
    item = storage.add_tcc(word, titulo="DOCX", autores=["Ana"], curso="ADS", ano="2025")
    service = TccService(storage, Mock()); admin = SimpleNamespace(role="ADMIN")
    original = storage.get_document_source(item).read_bytes()
    service.trash(item, admin)
    restored = service.restore_from_trash(item.id, admin)
    assert storage.get_document_source(restored).read_bytes() == original and restored.sha256 == item.sha256


def test_old_metadata_and_archive_roundtrip():
    assert Tcc.from_dict({"id": "1"}).status == "ATIVO"
    assert Tcc.from_dict({"id": "1", "status": "ARQUIVADO"}).status == "ARQUIVADO"


def test_old_tcc_deleted_events_keep_a_label():
    from src.ui.log_presentation import event_label
    assert event_label("TCC_DELETED") == "Excluiu um TCC"
    assert event_label("TCC_TRASHED") == "Enviou trabalho para Lixeira"
