import pymupdf as fitz

from src.models.tcc import Tcc
from src.services.metadata_extraction_service import (
    MetadataExtractionService, PageBlock, join_broken_lines,
    looks_like_city_year, looks_like_institution, looks_like_person_name,
    looks_like_title, normalize_search, normalize_spaces,
)


def block(text, page=0, y=100, size=12, centered=False, bold=False):
    return PageBlock(text, page, 100, y, 500, y + 20, size, bold, centered, 600, 800)


def make_labeled_pdf(path):
    doc = fitz.open(); page = doc.new_page()
    page.insert_textbox((50, 50, 550, 780), """TITULO: Sistema de Gestao
AUTORES: Ana Silva; Bruno Souza
CURSO: ADS
ORIENTADOR: Prof. Jose Lima
RESUMO: Uma solucao suficientemente detalhada para gestao academica e controle de atividades.
PALAVRAS-CHAVE: Gestao; Educacao
Trabalho de Conclusao de Curso
Sorocaba, 2025""", fontsize=11)
    doc.save(path); doc.close()


def test_extract_labeled_metadata(tmp_path):
    pdf = tmp_path / "fallback.pdf"; make_labeled_pdf(pdf)
    data = MetadataExtractionService().extract(pdf)
    assert data["titulo"] == "Sistema de Gestao"
    assert data["ano"] == "2025"
    assert data["autores"] == ["Ana Silva", "Bruno Souza"]
    assert data["curso"] == "ADS"
    assert data["orientador"] == "Jose Lima"
    assert data["palavras_chave"] == ["Gestao", "Educacao"]
    assert "materia" not in data
    assert "gestao academica" in data["resumo"].lower()
    assert data["tipo_documental"] == "TCC"


def test_layout_title_multiline_and_institution_penalty():
    parser = MetadataExtractionService()
    blocks = [
        block("FACULDADE DE TECNOLOGIA DE SOROCABA", y=40, size=15, centered=True, bold=True),
        block("Ana Maria da Silva", y=150, size=12, centered=True),
        block("SISTEMA PARA CONTROLE", y=280, size=20, centered=True, bold=True),
        block("DE EMPRÉSTIMO DE LIVROS", y=310, size=20, centered=True, bold=True),
        block("Sorocaba, 2024", y=720, centered=True),
    ]
    title = parser.extract_title(blocks)
    assert title.value == "Sistema para Controle de Empréstimo de Livros"
    assert title.confidence >= .8
    assert "Faculdade" not in title.value


def test_authors_course_and_advisor_without_simple_labels():
    parser = MetadataExtractionService()
    authors = parser.extract_authors([block("Ana Maria da Silva", y=120), block("Ana Maria da Silva", page=1, y=100)])
    course = parser.extract_course([block("Curso Superior de Tecnologia em Desenvolvimento de Software Multiplataforma")])
    advisor = parser.extract_advisor([block("Professor Orientador:"), block("Dr. Carlos Eduardo Lima", y=125)])
    assert authors.value == ["Ana Maria da Silva"] and authors.confidence >= .8
    assert course.value == "Desenvolvimento de Software Multiplataforma"
    assert advisor.value == "Carlos Eduardo Lima"


def test_cover_year_beats_reference_year():
    parser = MetadataExtractionService()
    blocks = [
        block("Sorocaba, 2024", page=0, y=740),
        block("Sorocaba, 2024", page=1, y=730),
        block("Referências", page=4, y=100),
        block("AUTOR. Livro. 2025. https://example.test", page=4, y=130),
    ]
    assert parser.extract_year(blocks).value == "2024"


def test_keywords_abstract_type_and_missing_fields():
    parser = MetadataExtractionService()
    blocks = [
        block("RESUMO", page=2),
        block("Este trabalho descreve o desenvolvi-", page=2, y=130),
        block("mento de uma plataforma acadêmica para estudantes.", page=2, y=150),
        block("Palavras-chave: gestão de projetos; software livre.", page=2, y=180),
        block("ABSTRACT", page=3),
        block("Artigo apresentado como requisito de graduação", page=1),
    ]
    assert "desenvolvimento" in parser.extract_abstract(blocks).value
    assert parser.extract_keywords(blocks).value == ["gestão de projetos", "software livre"]
    assert parser.extract_keywords([block("Keywords: education, software", page=3)]).value == ["education", "software"]
    assert parser.extract_document_type(blocks).value == "Artigo"


def test_helpers_and_manual_values_are_preserved():
    assert normalize_spaces(" a  b\n c ") == "a b c"
    assert normalize_search("GESTÃO") == "gestao"
    assert join_broken_lines("desenvolvi-\nmento") == "desenvolvimento"
    assert looks_like_person_name("Ana Maria da Silva")
    assert looks_like_city_year("Sorocaba, 2024")
    assert looks_like_institution("Centro Paula Souza")
    assert looks_like_title("Sistema inteligente para controle de manutenção")
    tcc = Tcc(id="1", curso="Curso corrigido", titulo="Título corrigido", campos_editados_manual=["curso", "titulo"])
    MetadataExtractionService.merge_without_overwriting_manual(tcc, {"curso":"Curso errado", "titulo":"Errado", "ano":"2024"})
    assert tcc.curso == "Curso corrigido" and tcc.titulo == "Título corrigido" and tcc.ano == "2024"


def test_filename_is_only_fallback(tmp_path):
    pdf = tmp_path / "Somente_nome.pdf"; doc = fitz.open(); doc.new_page(); doc.save(pdf); doc.close()
    parser = MetadataExtractionService(); data = parser.extract(pdf)
    assert "titulo" not in data
    assert data["tipo_documental"] == ""
    assert data["evidencias_metadados"]["titulo"]["aceito"] is False
    assert "orientador" not in data
