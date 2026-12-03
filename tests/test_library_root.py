import json

import pymupdf as fitz
import pytest

from src.models.tcc import Tcc
from src.models.user import User
from src.services.authentication import SessionContext
from src.services.library_paths import LibraryPaths, safe_course_folder_name
from src.services.log_service import LogService
from src.services.user_repository import UserRepository
from src.storage.local_storage import LocalFolderStorage


def make_pdf(path):
    document = fitz.open()
    document.new_page().insert_text((72, 72), "Teste")
    document.save(path)
    document.close()


def test_library_paths_create_managed_structure_and_canonical_files(tmp_path):
    paths = LibraryPaths(tmp_path / "Library")
    paths.ensure_structure()
    assert all(path.is_dir() for path in (paths.entry_root, paths.tcc_root, paths.logs_root, paths.accounts_root, paths.data_root))
    assert paths.users_path == paths.accounts_root / "users.json"
    assert paths.courses_path == paths.data_root / "courses.json"
    assert paths.catalog_path == paths.data_root / "catalog.json"

    repository = UserRepository(paths.users_path)
    repository.bootstrap_admin("1", "Admin", "senha-segura-1")
    LogService(paths.logs_root, SessionContext.for_user(User("u", "1", "Admin"))).event("LOGIN_SUCCESS")
    assert paths.admins_path.is_file()
    assert not paths.users_path.exists()
    assert len(list(paths.logs_root.rglob("*.jsonl"))) == 1


def test_safe_course_folder_is_readable_stable_and_collision_safe():
    assert safe_course_folder_name("") == "SemCurso"
    assert safe_course_folder_name("DSM") == "DSM"
    assert safe_course_folder_name("  Gestão   Empresarial ") == "Gestão Empresarial"
    assert safe_course_folder_name("ADS/DSM") != safe_course_folder_name("ADS:DSM")
    assert "/" not in safe_course_folder_name("ADS/DSM")
    assert safe_course_folder_name("..") != ".."
    long_prefix = "Curso " + "A" * 200
    first = safe_course_folder_name(long_prefix + "X")
    second = safe_course_folder_name(long_prefix + "Y")
    assert first != second
    assert len(first) <= 120 and len(second) <= 120


def test_legacy_materia_is_ignored_and_never_written():
    item = Tcc.from_dict({"id": "1", "titulo": "Legado", "materia": "Campo antigo", "palavras_chave": ["software"]})
    assert not hasattr(item, "materia")
    assert "materia" not in item.to_dict()


def test_storage_uses_course_id_tree_recursive_listing_and_relative_reference(tmp_path):
    paths = LibraryPaths(tmp_path / "Library")
    paths.ensure_structure()
    store = LocalFolderStorage(paths.tcc_root, paths.courses_path)
    pdf = tmp_path / "documento.pdf"
    make_pdf(pdf)
    item = store.add_tcc(pdf, titulo="Teste", curso="DSM", palavras_chave=["Python"])
    parts = item.referencia_documento.split("/")
    assert parts[0] == "DSM" and parts[1] == item.id and parts[2] == "document.pdf"
    assert store.get_document_source(item).is_file()
    assert store.list_tccs()[0].palavras_chave == ["Python"]
    assert paths.courses_path.parent == paths.data_root


def test_sem_curso_traversal_and_course_move_are_safe(tmp_path):
    paths = LibraryPaths(tmp_path / "Library")
    paths.ensure_structure()
    store = LocalFolderStorage(paths.tcc_root, paths.courses_path)
    pdf = tmp_path / "documento.pdf"
    make_pdf(pdf)
    item = store.add_tcc(pdf, titulo="Teste")
    old_document = store.get_document_source(item)
    assert item.referencia_documento.startswith("SemCurso/")
    item.curso = "ADS"
    store.update_tcc(item)
    assert item.referencia_documento.startswith("ADS/")
    assert store.get_document_source(item).is_file()
    assert not old_document.exists()
    item.referencia_documento = "../fora.pdf"
    with pytest.raises(ValueError):
        store.get_document_source(item)


def test_recursive_legacy_metadata_loads_without_materia(tmp_path):
    root = tmp_path / "TCCs"
    folder = root / "ADS" / "legacy-id"
    folder.mkdir(parents=True)
    (folder / "document.pdf").write_bytes(b"%PDF")
    (folder / "metadata.json").write_text(json.dumps({
        "id": "legacy-id", "titulo": "Legado", "materia": "ignorar",
        "referencia_documento": "document.pdf", "palavras_chave": ["educação"],
    }), encoding="utf-8")
    item = LocalFolderStorage(root).list_tccs()[0]
    assert item.titulo == "Legado"
    assert item.referencia_documento == "ADS/legacy-id/document.pdf"
    assert not hasattr(item, "materia")
