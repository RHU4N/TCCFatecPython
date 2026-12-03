"""Regressões da validação final: estruturas do Word e rótulos acadêmicos (documentos sintéticos)."""

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from src.services.document_handlers import handler_for
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.tcc_service import requires_review
from tests import synthetic_docs as sd

W = nsdecls("w")


def paragraph(text):
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def control(text):
    return f"<w:sdt {W}><w:sdtContent>{paragraph(text)}</w:sdtContent></w:sdt>"


def word_document(path, *extra):
    """Resumo comum precedido pelos elementos que o Word grava direto no corpo."""
    document = Document()
    document.add_paragraph("RESUMO")
    document.add_paragraph(sd.RESUMO)
    document.add_paragraph("Palavras-chave: Laboratório. Inventário.")
    for xml in extra:
        document.element.body.insert(0, parse_xml(xml))
    document.save(path)
    return path


@pytest.mark.parametrize("xml", [
    f'<w:bookmarkStart {W} w:id="7" w:name="inicio"/>',
    f'<w:sdt {W}><w:sdtPr><w:docPartObj><w:docPartGallery w:val="Table of Contents"/></w:docPartObj></w:sdtPr>'
    f"<w:sdtContent>{paragraph('LISTA FICTÍCIA')}</w:sdtContent></w:sdt>",
], ids=["marcador", "sumario-automatico"])
def test_docx_body_elements_written_by_word_do_not_break_extraction(tmp_path, xml):
    result = MetadataExtractionService().extract(word_document(tmp_path / "word.docx", xml))
    assert result["resumo"].endswith(sd.RESUMO_FIM)
    assert result["palavras_chave"] == ["Laboratório", "Inventário"]


def test_docx_content_controls_are_read_by_parser_and_viewer(tmp_path):
    inline = (f"<w:p {W}><w:r><w:t>Título: </w:t></w:r><w:sdt><w:sdtContent><w:r><w:t>Estudo fictício de controles</w:t></w:r>"
              f"</w:sdtContent></w:sdt></w:p>")
    nested = f"<w:sdt {W}><w:sdtContent>{control('Bloco aninhado fictício')}</w:sdtContent></w:sdt>"
    path = word_document(tmp_path / "controles.docx", nested, inline)
    with handler_for(path).open(path) as opened:
        text = "".join(page.get_text() for page in opened).replace("\ufb01", "fi")
    assert "Estudo fictício de controles" in text and "Bloco aninhado fictício" in text
    assert MetadataExtractionService().extract(path)["titulo"] == "Estudo fictício de controles"


def test_word_document_with_automatic_contents_keeps_front_matter(tmp_path):
    """Capa, folha de rosto, resumo e sumário automático, cada um em sua página."""
    document = Document()
    pages = [["FACULDADE DE TECNOLOGIA DE COTIA", "ANA CLARA FICTÍCIA", "AVALIAÇÃO FICTÍCIA DE DESEMPENHO EM APLICAÇÕES", "COTIA/SP", "2026"],
             ["ANA CLARA FICTÍCIA", "AVALIAÇÃO FICTÍCIA DE DESEMPENHO EM APLICAÇÕES",
              "Trabalho de Conclusão de Curso apresentado à Faculdade de Tecnologia de Cotia como requisito parcial.",
              "Orientador: Prof. Me. Carlos Exemplo Lima", "COTIA/SP", "2026"],
             ["RESUMO", sd.RESUMO, "Palavras-chave: Laboratório. Inventário."]]
    for lines in pages:
        for text in lines:
            document.add_paragraph(text)
        document.add_page_break()
    contents = f"<w:sdt {W}><w:sdtContent>{paragraph('SUMÁRIO')}{paragraph('1 INTRODUÇÃO 11')}</w:sdtContent></w:sdt>"
    document.element.body.insert(len(document.element.body) - 1, parse_xml(contents))
    document.add_paragraph("1 INTRODUÇÃO")
    path = tmp_path / "completo.docx"
    document.save(path)
    result = MetadataExtractionService().extract(path)
    assert result["orientador"] == "Carlos Exemplo Lima" and result["ano"] == "2026"
    assert result["resumo"].endswith(sd.RESUMO_FIM) and result["palavras_chave"] == ["Laboratório", "Inventário"]


def test_title_cut_before_an_institution_line_goes_to_review(tmp_path):
    path = sd.cover_tcc(tmp_path / "titulo.pdf", title=("GESTÃO DE ESTOQUE NA", "FACULDADE DE TECNOLOGIA FICTÍCIA"))
    result = MetadataExtractionService().extract(path)
    assert "titulo" not in result
    assert result["evidencias_metadados"]["titulo"]["valor_sugerido"]
    assert requires_review(dict(result, curso="ADS", campos_editados_manual=["curso"]))


@pytest.mark.parametrize("label", ["Orientadores: Prof. Carlos Exemplo Lima e Prof. Davi Reis", "Orientadores: Prof. Carlos Lima e Prof. Dav",
                                   "Orientadores: Profa. Carla Lima; Prof. Davi Reis"])
def test_plural_advisor_label_goes_to_review(tmp_path, label):
    path = sd.cover_tcc(tmp_path / "plural.pdf", advisor_line=label)
    result = MetadataExtractionService().extract(path)
    assert "orientador" not in result
    assert requires_review(dict(result, curso="ADS", campos_editados_manual=["curso"]))


@pytest.mark.parametrize("label", ["Orientadora: Prof.ª Dr.ª Carla Exemplo Lima", "Orientadora: Profª. Drª. Carla Exemplo Lima",
                                   "Orientadora: Prof.a Dr.a Carla Exemplo Lima"])
def test_feminine_ordinal_titles_are_removed_from_advisor(tmp_path, label):
    path = sd.cover_tcc(tmp_path / "ordinal.pdf", advisor_line=label)
    assert MetadataExtractionService().extract(path)["orientador"] == "Carla Exemplo Lima"


def test_truncated_pdf_is_not_published_without_human_review(tmp_path):
    """Cópia interrompida mantém a capa e perde páginas; não pode ser aprovada sozinha."""
    import pymupdf
    from src.models.tcc import Tcc
    from src.services.tcc_service import EDITABLE_FIELDS
    from src.ui.admin_common import review_reason

    complete = sd.cover_tcc(tmp_path / "completo.pdf")
    with pymupdf.open(complete) as document:
        for index in range(20):
            document.new_page().insert_text((72, 72), f"Capítulo fictício {index}")
        document.save(tmp_path / "longo.pdf")
    data = (tmp_path / "longo.pdf").read_bytes()
    cut = tmp_path / "cortado.pdf"
    cut.write_bytes(data[:len(data) * 8 // 10])
    extract = MetadataExtractionService().extract
    course = dict(curso="ADS", campos_editados_manual=["curso"])
    assert not requires_review({**extract(tmp_path / "longo.pdf"), **course})
    partial = {**extract(cut), **course}
    assert requires_review(partial)
    assert "incompleto" in review_reason(Tcc.from_dict({"id": "x", **partial}))
    assert not requires_review({**partial, "campos_editados_manual": list(EDITABLE_FIELDS)})


@pytest.mark.parametrize("ending", ["TURMA A", "VITAMINA E", "PROCESSO O"])
def test_title_ending_in_a_single_letter_is_not_treated_as_cut(tmp_path, ending):
    path = sd.cover_tcc(tmp_path / "letra.pdf", title=("SISTEMA FICTÍCIO PARA", ending))
    assert MetadataExtractionService().extract(path)["titulo"].split()[-1].upper() == ending[-1]
