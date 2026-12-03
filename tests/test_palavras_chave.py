"""Palavras-chave: rótulos, separadores, expressões compostas, dúvidas e PDF sem largura de fonte."""

from types import SimpleNamespace

import pymupdf
import pytest

from src.models.tcc import Tcc
from src.services.metadata.fields import _split_keywords
from src.services.metadata.classify import KEYWORD_LABEL
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.tcc_service import requires_review
from tests import synthetic_docs as sd

LIST = ["Laboratório", "Inventário", "Banco de Dados"]


def extract(tmp_path, lines, after=()):
    body, end = sd.paragraph(sd.RESUMO, 130)
    page = [sd.line("RESUMO", 90, 12, True)] + body
    page += [sd.line(text, end + 30 + 18 * number, 12, center=False) for number, text in enumerate([*lines, *after])]
    base, extra, path = (tmp_path / name for name in ("base.pdf", "kw.pdf", "final.pdf"))
    sd.cover_tcc(base, filler_pages=0, keywords="")
    sd.make_pdf(extra, [page])
    with pymupdf.open(base) as document, pymupdf.open(extra) as keywords:
        document.delete_page(3)
        document.insert_pdf(keywords, start_at=3)
        document.save(path)
    result = MetadataExtractionService().extract(path)
    return result, requires_review(dict(result, curso="ADS", campos_editados_manual=["curso"]))


@pytest.mark.parametrize("label", ["Palavras-chave:", "Palavras chave:", "Palavras-Chave:", "PALAVRAS-CHAVE:", "Palavra-chave:", "Palavras–chave:",
                                   "Palavras-chave", "Descritores:", "Termos-chave:", "Termos chave:", "Keywords:", "Key words:"])
def test_label_variants_are_recognized(label):
    match = KEYWORD_LABEL.match(f"{label} {'. '.join(LIST)}.")
    assert match and _split_keywords([match.group("rest")]) == (LIST, "")


@pytest.mark.parametrize("lines, expected", [
    (["Laboratório. Inventário. Banco de Dados."], LIST),
    (["Laboratório; Inventário; Banco de Dados."], LIST),
    (["Laboratório, Inventário, Banco de Dados."], LIST),
    (["Laboratório | Inventário | Banco de Dados"], LIST),
    (["Laboratório / Inventário / Banco de Dados"], LIST),
    (["• Laboratório", "• Inventário", "• Banco de Dados"], LIST),
    (["- Laboratório", "- Inventário", "- Banco de Dados"], LIST),
    (["Laboratório", "Inventário", "Banco de Dados"], LIST),
    (["1. Laboratório. 2. Inventário. 3. Banco de Dados."], LIST),
    (["Inteligência Artificial; Engenharia de Software; Desenvolvimento de", "Software Multiplataforma; Internet das Coisas;", "Interface Humano-Computador; Cliente-servidor."],
     ["Inteligência Artificial", "Engenharia de Software", "Desenvolvimento de Software Multiplataforma", "Internet das Coisas", "Interface Humano-Computador", "Cliente-servidor"]),
    (["Desenvolvi-", "mento Web; Redes."], ["Desenvolvimento Web", "Redes"]),
    (["TCP/IP; Cliente/servidor."], ["TCP/IP", "Cliente/servidor"]),
    (["Entrada / Saída de dados. Redes."], ["Entrada / Saída de dados", "Redes"]),
    (["Node.js. ASP.NET. Indústria 4.0."], ["Node.js", "ASP.NET", "Indústria 4.0"]),
    (["Educação. EDUCAÇÃO. educacao. Ação."], ["Educação", "Ação"]),
])
def test_terms_keep_spelling_order_and_compound_expressions(lines, expected):
    assert _split_keywords(lines) == (expected, "")


@pytest.mark.parametrize("lines", [
    ["Gestão, planejamento e controle. Logística. Estoque."],
    ["Laboratório didático", "Inventário"],
])
def test_unclear_separator_is_flagged(lines):
    assert _split_keywords(lines)[1]


@pytest.mark.parametrize("second", ["Tecnologia em Saúde; Banco de Dados.", "Faculdade de Tecnologia; Banco de Dados."])
def test_list_continues_on_a_line_that_looks_like_course_or_institution(tmp_path, second):
    result, _review = extract(tmp_path, ["Palavras-chave: Laboratório; Inventário;", second])
    assert result["palavras_chave"] == ["Laboratório", "Inventário", second.split(";")[0], "Banco de Dados"]


@pytest.mark.parametrize("lines", [
    ["Palavras-chave: Gestão, planejamento e controle. Logística. Estoque."],
    ["Palavras-chave: Laboratório. Inventário.", "Tecnologia em Saúde. Banco de Dados."],
    ["Palavras-chave: Laboratório; Inventário;"],
])
def test_doubtful_list_goes_to_review_with_a_suggestion(tmp_path, lines):
    result, review = extract(tmp_path, lines)
    info = result["evidencias_metadados"]["palavras_chave"]
    assert review and "palavras_chave" not in result and info["valor_sugerido"] and info["regra"] == "incompleto"


def test_following_sections_are_not_captured(tmp_path):
    result, _review = extract(tmp_path, ["Palavras-chave: Laboratório. Inventário. Banco de Dados."],
                              after=["1 INTRODUÇÃO", "Texto do corpo que não pertence à lista de palavras do trabalho."])
    assert result["palavras_chave"] == LIST


def test_portuguese_list_has_priority_and_is_never_mixed(tmp_path):
    result, _review = extract(tmp_path, ["Palavras-chave: Laboratório. Inventário. Banco de Dados.", "Keywords: Laboratory. Inventory. Database."])
    assert result["palavras_chave"] == LIST


def width_less_pdf(path, pages):
    """Fonte com larguras quase nulas: o MuPDF parte palavras e inventa espaços."""
    with pymupdf.open() as document:
        for fragments in pages:
            page = document.new_page()
            for x, y, size, text in fragments:
                page.insert_text((x, y), text, fontsize=size, fontname="helv")
        for xref in range(1, document.xref_length()):
            if document.xref_get_key(xref, "Subtype")[1] == "/Type1":
                document.xref_set_key(xref, "FirstChar", "32")
                document.xref_set_key(xref, "LastChar", "255")
                document.xref_set_key(xref, "Widths", "[" + "3 " * 224 + "]")
        document.save(path)
    return path


def test_pdf_without_glyph_widths_is_rebuilt_from_recorded_spaces(tmp_path):
    from src.services.metadata.layout import read_pdf_lines

    def width(text, size=12):
        return pymupdf.get_text_length(text, fontname="helv", fontsize=size)

    x = 72
    second = x + width("Palavras-chave: Econo")
    path = width_less_pdf(tmp_path / "sem_larguras.pdf", [[
        (x, 100, 12, "Palavras-chave: Econo"), (second, 100, 12, "mia Circular, Logística")]])
    with pymupdf.open(path) as document:
        lines = [block.text for block in read_pdf_lines(document, [0])]
    assert lines == ["Palavras-chave: Economia Circular, Logística"]
    path = width_less_pdf(tmp_path / "com_espaco.pdf", [[
        (x, 100, 12, "Palavras-chave: Economia "), (x + width("Palavras-chave: Economia "), 100, 12, "Circular")]])
    with pymupdf.open(path) as document:
        assert [block.text for block in read_pdf_lines(document, [0])] == ["Palavras-chave: Economia Circular"]


def test_catalog_filter_merges_spelling_variants_but_storage_keeps_the_original():
    from PySide6.QtWidgets import QApplication
    from src.services.search_service import search
    from src.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    records = [Tcc("1", titulo="Um", palavras_chave=["Educação", "Internet das Coisas"]), Tcc("2", titulo="Dois", palavras_chave=["EDUCACAO", "internet  das coisas"])]
    service = SimpleNamespace(list=lambda: records, search=lambda **k: search(records, **k), storage=None, course_catalog=None, catalog_available=True)
    window = MainWindow(service, SimpleNamespace(event=lambda *a, **k: True, session=None))
    combo = window.combos["palavra_chave"]
    assert [combo.itemText(index) for index in range(combo.count())] == ["Todos", "Educação", "Internet das Coisas"] or combo.count() == 3
    assert [row.id for row in search(records, palavra_chave="educação")] == ["1", "2"]
    assert [row.id for row in search(records, text="internet das coisas")] == ["1", "2"]
    assert records[1].palavras_chave == ["EDUCACAO", "internet  das coisas"]
    window.close()
    window.deleteLater()
    app.processEvents()
