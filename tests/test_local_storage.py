import pymupdf as fitz
import pytest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from src.storage.local_storage import LocalFolderStorage
def make_pdf(path):
    d=fitz.open(); d.new_page().insert_text((72,72),"Teste"); d.save(path); d.close()
def test_add_list_and_duplicate(tmp_path):
    pdf=tmp_path/"Gestao.pdf"; make_pdf(pdf); store=LocalFolderStorage(tmp_path/"store")
    item=store.add_tcc(pdf,titulo="Gestão",palavras_chave=["software"])
    assert store.list_tccs()[0].titulo == "Gestão"
    with pytest.raises(ValueError): store.add_tcc(pdf,titulo="Outra",palavras_chave=["software"])
    with store.open_document(item) as doc: assert doc.page_count == 1

def test_duplicate_original_name_and_renamed_content(tmp_path):
    first=tmp_path/"TCC.pdf"; make_pdf(first); store=LocalFolderStorage(tmp_path/"store")
    first_item = store.add_tcc(first,titulo="Primeiro")
    renamed=tmp_path/"copia.pdf"; renamed.write_bytes(first.read_bytes())
    with pytest.raises(ValueError, match="já está cadastrado"): store.add_tcc(renamed)
    other=tmp_path/"other"/"TCC.pdf"; other.parent.mkdir(); make_pdf(other)
    second = store.add_tcc(other)
    assert second.id != first_item.id
    assert second.referencia_documento != first_item.referencia_documento
    assert second.same_name_warning is True

def test_update_courses_invalid_metadata_and_missing_pdf(tmp_path):
    pdf=tmp_path/"doc.pdf"; make_pdf(pdf); store=LocalFolderStorage(tmp_path/"store")
    item=store.add_tcc(pdf,titulo="Antes"); item.titulo="Depois"; store.update_tcc(item)
    assert store.list_tccs()[0].titulo == "Depois"
    assert store.add_course("ADS") == "ADS"; assert store.list_courses() == ["ADS"]
    broken=store.root/"broken"; broken.mkdir(); (broken/"metadata.json").write_text("{",encoding="utf-8")
    assert len(store.list_tccs()) == 1
    store.get_document_source(item).unlink()
    with pytest.raises(FileNotFoundError): store.open_document(item)

def test_pdf_uppercase_extension_and_case_insensitive_duplicate_name(tmp_path):
    upper=tmp_path/"Documento.PDF"; make_pdf(upper); store=LocalFolderStorage(tmp_path/"store")
    store.add_tcc(upper,titulo="Primeiro")
    second=tmp_path/"other"/"documento.pdf"; second.parent.mkdir(); make_pdf(second)
    assert store.add_tcc(second,titulo="Segundo").same_name_warning is True
    assert len(store.list_tccs()) == 2

def test_concurrent_catalog_and_course_writes_remain_consistent(tmp_path):
    first, second = tmp_path / "one.pdf", tmp_path / "two.pdf"; make_pdf(first); make_pdf(second)
    store = LocalFolderStorage(tmp_path / "store")
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda value: store.add_tcc(value, titulo=value.stem), (first, second)))
        list(pool.map(store.add_course, ("ADS", "DSM")))
    assert {item.titulo for item in store.list_tccs()} == {"one", "two"}
    assert store.list_courses() == ["ADS", "DSM"]

def test_course_duplicate_normalizes_accents_case_and_spaces(tmp_path):
    store = LocalFolderStorage(tmp_path / "store")
    assert store.add_course("Gestão  Empresarial") == "Gestão Empresarial"  # espaços internos normalizados (Etapa 03/04)
    assert store.add_course("  GESTAO EMPRESARIAL  ") == "Gestão Empresarial"
    assert store.list_courses() == ["Gestão Empresarial"]


def test_normal_add_hashes_in_streaming_without_read_bytes(tmp_path, monkeypatch):
    pdf = tmp_path / "streaming.pdf"; make_pdf(pdf)
    store = LocalFolderStorage(tmp_path / "store")
    monkeypatch.setattr(Path, "read_bytes", lambda _path: (_ for _ in ()).throw(AssertionError("read_bytes não deve ser usado")))
    assert store.add_tcc(pdf, titulo="Streaming").sha256
