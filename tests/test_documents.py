from types import SimpleNamespace
from unittest.mock import Mock
import pymupdf
import pytest
from docx import Document

from src.services.document_handlers import handler_for, LEGACY_DOC_MESSAGE
from src.services.document_runtime import submit_document_job, open_remote_document, render_remote_page, close_remote_document
from src.services.entry_sync_service import EntrySyncService
from src.services.hash_service import compute_sha256
from src.services.library_paths import LibraryPaths
from src.services.metadata.layout import read_docx_lines
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.tcc_service import TccService
from src.storage.local_storage import LocalFolderStorage


def make_docx(path):
    document = Document()
    for text in ["Título: Sistema de gestão de biblioteca", "Autores: Ana Maria Silva; Bruno Souza",
                 "Curso: Gestão Empresarial", "Orientador: José Carlos Lima", "Sorocaba, 2025"]:
        document.add_paragraph(text)
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Conteúdo <seguro>"
    table.cell(0, 1).text = "Leitura interna"
    document.save(path)


def test_docx_import_extract_open_and_duplicate(tmp_path):
    source = tmp_path / "documento.docx"; make_docx(source)
    data = MetadataExtractionService().extract(source)
    assert data["titulo"] == "Sistema de gestão de biblioteca"
    assert data["autores"] == ["Ana Maria Silva", "Bruno Souza"] and data["ano"] == "2025"
    storage = LocalFolderStorage(tmp_path / "TCCs")
    service = TccService(storage, Mock(), MetadataExtractionService())
    item = service.add(source)
    assert item.referencia_documento.endswith("document.docx") and len(item.sha256) == 64
    with storage.open_document(item) as document:
        assert document.page_count >= 1
        assert "Leitura interna" in "".join(page.get_text() for page in document)
    copy = tmp_path / "renomeado.DOCX"; copy.write_bytes(source.read_bytes())
    with pytest.raises(ValueError, match="já está cadastrado"): service.add(copy)


def test_legacy_doc_and_invalid_docx_fail_clearly(tmp_path):
    legacy = tmp_path / "antigo.doc"; legacy.write_bytes(b"legacy")
    with pytest.raises(ValueError, match="Formato .doc legado"): handler_for(legacy)
    storage = LocalFolderStorage(tmp_path / "TCCs")
    with pytest.raises(ValueError, match="Formato .doc legado"): storage.add_tcc(legacy)
    invalid = tmp_path / "broken.docx"; invalid.write_bytes(b"broken")
    with pytest.raises(ValueError, match="DOCX inválido"): storage.add_tcc(invalid)


def test_entry_accepts_docx_and_retains_unsupported_doc(tmp_path):
    paths = LibraryPaths(tmp_path / "Library"); paths.ensure_structure()
    folder = paths.entry_root / "2018GPI"; folder.mkdir()
    source = folder / "trabalho.docx"; make_docx(source)
    legacy = folder / "antigo.doc"; legacy.write_bytes(b"legacy")
    logger = Mock()
    service = TccService(LocalFolderStorage(paths.tcc_root), logger, MetadataExtractionService())
    sync = EntrySyncService(service, paths.entry_root, paths.data_root / "import")
    assert sync.count_pending_entry_files() == 2
    summary = sync.sync(SimpleNamespace(role="ADMIN"))
    assert summary.added == 1 and summary.failures == 1
    assert not source.exists() and legacy.exists()
    assert service.list()[0].curso == "Gestão Empresarial"
    assert any(call.args[0] == "UNSUPPORTED_DOCUMENT" for call in logger.event.call_args_list)


def test_process_runtime_reads_and_rasterizes_supported_documents(tmp_path):
    source = tmp_path / "test.docx"; make_docx(source)
    descriptor = submit_document_job(open_remote_document, str(source)).result(timeout=30)
    raw, thumbs = submit_document_job(render_remote_page, descriptor["token"], 0, .5, [0]).result(timeout=30)
    assert len(raw[0]) == raw[2] * raw[3] and thumbs[0][0] == 0
    submit_document_job(close_remote_document, descriptor["token"]).result(timeout=10)


def test_docx_reflows_body_and_keeps_rendering_isolated(tmp_path):
    source = tmp_path / "estrutura.docx"
    image = tmp_path / "figura.png"
    with pymupdf.open() as fixture:
        sheet = fixture.new_page(width=80, height=80)
        sheet.draw_rect(pymupdf.Rect(5, 5, 60, 60), fill=(.1, .3, .5))
        sheet.get_pixmap().save(image)
    docx = Document()
    docx.sections[0].header.paragraphs[0].text = "Identificação no cabeçalho"
    docx.add_heading("Título de exemplo", level=1)
    docx.add_paragraph("Parágrafo legível.")
    docx.add_paragraph("Primeiro item", style="List Bullet")
    docx.add_picture(str(image))
    docx.add_page_break()
    docx.add_table(rows=1, cols=1).cell(0, 0).text = "Célula após a quebra"
    docx.save(source)
    digest = compute_sha256(source)

    blocks, pages = read_docx_lines(source)
    assert pages == 2
    assert any(block.text == "Célula após a quebra" for block in blocks)
    with handler_for(source).open(source) as rendered:
        text = "\n".join(page.get_text() for page in rendered)
        for expected in ("Título de exemplo", "Parágrafo legível.", "Primeiro item", "Célula após a quebra"):
            assert expected in text
        assert "Identificação no cabeçalho" not in text
        assert all(not page.get_images() for page in rendered)
        assert rendered[0].get_pixmap().width > 0
    assert compute_sha256(source) == digest
