"""Etapas 05/06 — parser com documentos sintéticos que reproduzem falhas reais."""
import pytest

from src.models.tcc import Tcc
from src.services.metadata.classify import looks_like_person_name, parse_place_date
from src.services.metadata.layout import PageBlock
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.tcc_service import requires_review
from tests import synthetic_docs as sd


def block(text, page=0, y=100, size=12, bold=False, centered=True):
    return PageBlock(text, page, 60, y, 540, y + size + 2, size, bold, centered, 595, 842)


def extract(path):
    parser = MetadataExtractionService()
    return parser, parser.extract(path)


def test_full_tcc_with_late_abstract_is_integrated(tmp_path):
    parser, data = extract(sd.cover_tcc(tmp_path / "tcc.pdf", filler_pages=4))
    assert data["titulo"] == "Sistema Fictício para Gestão de Laboratórios Didáticos"
    assert data["autores"] == ["Ana Clara Fictícia", "Bruno Teste de Souza"]
    assert data["orientador"] == "Carlos Exemplo Lima"
    assert data["ano"] == "2026"
    assert data["resumo"].startswith("Este trabalho apresenta") and data["resumo"].endswith(sd.RESUMO_FIM)
    assert data["palavras_chave"] == ["Laboratório", "Inventário", "Empréstimo de equipamentos"]
    assert data["tipo_documental"] == "TCC"
    assert data["curso"] == "Gestão da Produção Industrial"
    assert 6 < parser.last_pages_read <= MetadataExtractionService.MAX_PAGES  # resumo depois da 6ª página
    evidence = data["evidencias_metadados"]
    assert evidence["resumo"]["pagina"] == 8 and evidence["documento"]["academico"] is True
    assert not requires_review({**data, "curso": "Curso escolhido", "campos_editados_manual": ["curso"]})


def test_reading_is_bounded_for_long_documents(tmp_path):
    parser, data = extract(sd.chat_export(tmp_path / "conversa.pdf", pages=60))
    assert parser.last_pages_read <= MetadataExtractionService.MAX_PAGES
    assert data["evidencias_metadados"]["documento"]["academico"] is False
    assert not data.get("titulo") and not data.get("autores") and not data.get("resumo")
    assert requires_review({**data, "curso": "X", "campos_editados_manual": ["curso"]})


@pytest.mark.parametrize("city,date", [("Cotia", "2026"), ("COTIA/SP", "1º Semestre/2026"), ("Cotia", "2º Semestre de 2026"),
                                       ("Santos, SP", "DEZEMBRO/2026")])
def test_cover_year_formats(tmp_path, city, date):
    _parser, data = extract(sd.cover_tcc(tmp_path / "ano.pdf", city=city, date=date, filler_pages=0))
    assert data["ano"] == "2026"


@pytest.mark.parametrize("text,year", [("Cotia, 2026", "2026"), ("São Paulo, novembro de 2026", "2026"), ("Cotia/SP 2º Semestre/2018", "2018"),
                                       ("Dezembro – 2012", "2012"), ("A amostra foi coletada em 2020", None), ("Estudo 1999", None)])
def test_place_date_parser(text, year):
    assert parse_place_date(text)[0] == year


def test_conflicting_cover_years_go_to_review(tmp_path):
    _parser, data = extract(sd.cover_tcc(tmp_path / "conflito.pdf", date="2025", rosto_date="2026", filler_pages=0))
    assert "ano" not in data and data["evidencias_metadados"]["ano"]["situacao"] == "conflito"


def test_institution_city_and_title_are_not_authors():
    for value in ("Centro Paula Souza", "Santos, SP", "Dispositivo Portátil de Medição",
                  "Flower Shop System", "Urso Uperior de", "Prof. Dr. Carlos Lima"):
        assert not looks_like_person_name(value), value
    for value in ("Ana Maria da Silva", "César Augusto N. de Prado", "Murilo Dos Santos Exemplo", "José Emanuel D’Ávila Prado"):
        assert looks_like_person_name(value), value


def test_title_case_title_is_not_rejected_as_person_and_labeled_title_wins():
    parser = MetadataExtractionService()
    blocks = [block("Título: Aplicativo de Monitoramento Ambiental", y=300), block("Autores: Ana Silva; Bruno Souza", y=330)]
    assert parser.extract_title(blocks).value == "Aplicativo de Monitoramento Ambiental"


def test_advisor_variants_broken_names_and_coadvisor():
    parser = MetadataExtractionService()
    cases = {
        "Orientadora: Profa. Ma. Glória Teste de": ("Oliveira Exemplo", "Glória Teste de Oliveira Exemplo"),
        "Orientador(a): Prof. Me. Rui Teste Nakata": (None, "Rui Teste Nakata"),
        "Orientador: Prof. Dr. Aristeu Exemplo": ("Filho.", "Aristeu Exemplo Filho"),
        "Professor Orientador: Profº Saulo Teste Bassani": (None, "Saulo Teste Bassani"),
    }
    for first, (second, expected) in cases.items():
        blocks = [block(first, y=500, size=11, centered=False)] + ([block(second, y=514, size=11, centered=False)] if second else [])
        assert parser.extract_advisor(blocks).value == expected, first
    blocks = [block("Orientador: Prof. Dr. Paulo Exemplo Reis", y=500), block("Coorientadora: Profa. Dra. Lívia Teste Prado", y=516)]
    candidate = parser.extract_advisor(blocks)
    assert candidate.value == "Paulo Exemplo Reis" and dict(candidate.extra)["coorientador"] == "Lívia Teste Prado"


def test_signature_style_advisor_and_banca_are_not_authors():
    parser = MetadataExtractionService()
    blocks = [block("RAMIRO TESTE DE OLIVEIRA", page=0, y=450), block("FOLHA DE APROVAÇÃO", page=1, y=70),
              block("RAMIRO TESTE DE OLIVEIRA", page=1, y=140), block("Prof. Dr. Leandro Exemplo Hernandez", page=1, y=445),
              block("Orientador – Departamento de Sistemas Eletrônicos – FATEC-SP", page=1, y=461),
              block("Prof. Dr. Victor Teste Sandoval", page=1, y=532), block("Banca examinadora", page=1, y=548)]
    assert parser.extract_advisor(blocks).value == "Leandro Exemplo Hernandez"
    assert parser.extract_authors(blocks).value == ["Ramiro Teste de Oliveira"]


@pytest.mark.parametrize("label", ["Palavras-chave:", "Palavras chave:", "Palavras-chaves:", "Descritores:"])
def test_keyword_labels_without_residue(tmp_path, label):
    _parser, data = extract(sd.cover_tcc(tmp_path / "kw.pdf", filler_pages=0, keywords=f"{label} Gestão de projetos; Software livre; 12"))
    assert data["palavras_chave"] == ["Gestão de projetos", "Software livre"]


def test_keywords_hyphenated_continuation_and_english_fallback():
    parser = MetadataExtractionService()
    blocks = [block("RESUMO", page=2, y=90), block("Texto suficientemente longo do resumo fictício para o teste de palavras-chave.", page=2, y=120),
              block("Palavras-chave: Desenvolvimento de software. Gestão de frotas. Manu-", page=2, y=150, centered=False),
              block("tenção de veículos. Python.", page=2, y=164, centered=False)]
    assert parser.extract_keywords(blocks).value == ["Desenvolvimento de software", "Gestão de frotas", "Manutenção de veículos", "Python"]
    only_english = MetadataExtractionService().extract_keywords([block("Keywords: education, software", page=3)])
    assert only_english.value == ["education", "software"] and only_english.confidence < .95


def test_english_text_is_not_portuguese_abstract_and_contamination_stops():
    parser = MetadataExtractionService()
    blocks = [block("RESUMO", page=2, y=90),
              block("This work presents a fictitious study and the results of the tests that were performed in the laboratory.", page=2, y=120)]
    candidate = parser.extract_abstract(blocks)
    assert candidate.value == "" and candidate.present
    blocks = [block("RESUMO", page=2, y=90), block(sd.RESUMO, page=2, y=120), block("ABSTRACT", page=2, y=200), block("This is not part.", page=2, y=220)]
    value = MetadataExtractionService().extract_abstract(blocks).value
    assert value.endswith(sd.RESUMO_FIM) and "This is not" not in value


def test_article_layout(tmp_path):
    _parser, data = extract(sd.article(tmp_path / "artigo.pdf"))
    assert data["titulo"] == "Avaliação Fictícia de Desempenho em Aplicações Web Didáticas"
    assert data["autores"] == ["Daniel Exemplo Ramos", "Elisa Teste Moura"]
    assert data["palavras_chave"] == ["desempenho", "aplicações web", "testes"]
    assert "ano" not in data  # artigo sem ano não recebe ano inventado
    assert requires_review({**data, "curso": "X", "campos_editados_manual": ["curso"]})


def test_pdf_without_text_and_corrupted_pdf(tmp_path):
    _parser, data = extract(sd.image_only_pdf(tmp_path / "scan.pdf"))
    assert data["evidencias_metadados"]["documento"]["sem_texto"] is True
    assert requires_review({**data, "titulo": "T", "autores": ["A B"], "curso": "C", "ano": "2024", "campos_editados_manual": ["curso"]})
    broken = tmp_path / "zerado.pdf"; broken.write_bytes(b"\0" * 2048)
    with pytest.raises(ValueError):
        MetadataExtractionService().extract(broken)


def test_docx_is_read_structurally(tmp_path):
    _parser, data = extract(sd.docx_tcc(tmp_path / "tcc.docx"))
    assert data["titulo"] == "Aplicativo Fictício de Monitoramento Ambiental"
    assert data["autores"] == ["Fernanda Exemplo Alves"]
    assert data["orientador"] == "Helena Teste Costa"
    assert data["ano"] == "2025"
    assert data["resumo"].endswith(sd.RESUMO_FIM)
    assert data["palavras_chave"] == ["Monitoramento", "Sensores", "Aplicativo"]
    assert data["evidencias_metadados"]["documento"]["formato"] == "docx"


def test_review_rule_distinguishes_essential_and_optional():
    base = {"titulo": "T", "autores": ["Ana Silva"], "curso": "C", "ano": "2024", "campos_editados_manual": ["curso"]}
    absent = {"evidencias_metadados": {"resumo": {"aceito": False, "confianca": 0, "situacao": "nao_localizado"}}}
    assert not requires_review({**base, **absent})
    rejected = {"evidencias_metadados": {"orientador": {"aceito": False, "confianca": .4, "situacao": "conflito"}}}
    assert requires_review({**base, **rejected})
    legacy = {"evidencias_metadados": {"resumo": {"aceito": False, "confianca": .3}}}
    assert requires_review({**base, **legacy})  # evidência antiga: regra conservadora anterior


def test_manual_fields_survive_reextraction():
    tcc = Tcc(id="1", titulo="Título corrigido", curso="Curso escolhido", orientador="Nome corrigido",
              campos_editados_manual=["titulo", "curso", "orientador"])
    MetadataExtractionService.merge_without_overwriting_manual(tcc, {"titulo": "Outro", "curso": "Outro", "orientador": "Outro", "ano": "2024"})
    assert (tcc.titulo, tcc.curso, tcc.orientador, tcc.ano) == ("Título corrigido", "Curso escolhido", "Nome corrigido", "2024")
