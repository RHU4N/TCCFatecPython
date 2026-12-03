from unittest.mock import Mock
from datetime import date
import pymupdf
import pytest

from src.services.metadata_extraction_service import MetadataExtractionService, PageBlock
from src.services.tcc_service import TccService, requires_review


def block(text, page=0, y=100, size=12, centered=False):
    return PageBlock(text, page, 50, y, 550, y + 20, size, False, centered, 600, 800)


def extract_blocks(tmp_path, monkeypatch, blocks):
    path = tmp_path / "2018GPI" / "nome_sugestivo_2025.pdf"
    path.parent.mkdir()
    document = pymupdf.open(); document.new_page(); document.save(path); document.close()
    parser = MetadataExtractionService()
    monkeypatch.setattr(parser, "extract_blocks", lambda _doc: blocks)
    return parser.extract(path)


def test_institution_and_single_name_do_not_become_metadata(tmp_path, monkeypatch):
    result = extract_blocks(tmp_path, monkeypatch, [
        block("FACULDADE DE TECNOLOGIA", size=30, centered=True),
        block("Ana Maria Silva", y=140),
        block("Trabalho apresentado como requisito parcial", y=250),
    ])
    assert "titulo" not in result and "autores" not in result and "curso" not in result
    assert not result["evidencias_metadados"]["autores"]["aceito"]


def test_advisor_is_excluded_from_unlabeled_authors():
    parser = MetadataExtractionService()
    result = parser.extract_authors([block("Orientador:"), block("Carlos Eduardo Lima", y=120), block("Carlos Eduardo Lima", page=1)])
    assert result.value == []


@pytest.mark.parametrize("text", ["A amostra foi coletada em 2020", "Estudo 1999", "Sorocaba, 2099", "Sorocaba, 1900", "Ano: 9999"])
def test_arbitrary_and_invalid_years_are_rejected(text):
    assert MetadataExtractionService().extract_year([block(text)]).value == ""


def test_conflicting_years_require_review():
    assert MetadataExtractionService().extract_year([block("Sorocaba, 2023"), block("Sorocaba, 2024", page=1)]).value == ""


def test_low_confidence_filled_field_cannot_activate():
    data = {"titulo": "Provisório", "autores": ["Ana"], "curso": "ADS", "ano": "2025",
            "evidencias_metadados": {"titulo": {"confianca": .6, "aceito": False}}}
    assert requires_review(data)
    extractor = Mock(); extractor.extract.return_value = data
    storage = Mock(); storage.list_tccs.return_value = []
    service = TccService(storage, Mock(), extractor)
    assert service.prepare_metadata("file.pdf")["status"] == "REVISAO"
