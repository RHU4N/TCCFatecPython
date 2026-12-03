import pymupdf
import pytest
from src.services.metadata_extraction_service import MetadataExtractionService, PageBlock


def block(text, page=0, y=100, size=12, centered=False, bold=False):
    return PageBlock(text, page, 50, y, 550, y + 20, size, bold, centered, 600, 800)


def extract(tmp_path, monkeypatch, blocks):
    path = tmp_path / "2024GE_Titulo_falso_ADS.pdf"
    doc = pymupdf.open(); doc.new_page(); doc.save(path); doc.close()
    parser = MetadataExtractionService()
    monkeypatch.setattr(parser, "extract_blocks", lambda _doc: blocks)
    return parser.extract(path)


def test_huge_institution_footer_course_and_misleading_filename_are_not_title(tmp_path, monkeypatch):
    data = extract(tmp_path, monkeypatch, [
        block("FACULDADE DE TECNOLOGIA DE SOROCABA", size=40, centered=True, bold=True),
        block("CENTRO PAULA SOUZA", y=140, size=35, centered=True),
        block("Gestão Empresarial", y=740, size=10),
    ])
    assert not data.get("titulo") and not data.get("curso") and not data.get("ano")
    assert data["evidencias_metadados"]["titulo"]["aceito"] is False


def test_multiple_explicit_authors_near_advisor_are_kept_separate():
    parser = MetadataExtractionService()
    blocks = [block("Autores: Ana Maria Silva; Bruno Souza"),
              block("Orientador: Prof. Dr. Carlos Eduardo Lima", y=125),
              block("Carlos Eduardo Lima", y=150), block("Carlos Eduardo Lima", page=1)]
    assert parser.extract_advisor(blocks).value == "Carlos Eduardo Lima"
    assert parser.extract_authors(blocks).value == ["Ana Maria Silva", "Bruno Souza"]


def test_conflicting_author_advisor_requires_review(tmp_path, monkeypatch):
    data = extract(tmp_path, monkeypatch, [block("Autores: Carlos Eduardo Lima"), block("Orientador: Prof. Dr. Carlos Eduardo Lima", y=125)])
    assert not data.get("autores")


def test_advisor_with_multiple_honorifics_is_not_implicit_author():
    blocks = [block("Orientador: Prof. Dr. Carlos Eduardo Lima"), block("Carlos Eduardo Lima", y=130), block("Carlos Eduardo Lima", page=1)]
    assert MetadataExtractionService().extract_authors(blocks).value == []


def test_standalone_year_in_early_references_is_not_publication_year():
    parser = MetadataExtractionService()
    refs = [block("Referências bibliográficas", page=1), block("1999", page=1, y=140)]
    assert parser.extract_year(refs).value == ""
    assert parser.extract_year([block("Sorocaba, 2025", y=740)] + refs).value == "2025"


def test_multiple_cover_years_remain_empty_and_thresholds_are_not_lowered():
    parser = MetadataExtractionService()
    assert parser.extract_year([block("Sorocaba, 2022"), block("Sorocaba, 2024", page=1)]).value == ""
    assert all(threshold >= .85 for threshold in parser.THRESHOLDS.values())


def test_simple_cover_without_reliable_title_stays_incomplete(tmp_path, monkeypatch):
    data = extract(tmp_path, monkeypatch, [block("Ana Maria Silva"), block("Sorocaba, 2025", y=740)])
    assert not data.get("titulo") and not data.get("autores") and data["ano"] == "2025"
