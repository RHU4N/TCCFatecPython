"""Leitura de linhas visuais de PDF (PyMuPDF) e DOCX (python-docx)."""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.services.metadata.text import fix_ligatures, fix_small_caps, normalize_spaces


@dataclass(frozen=True)
class PageBlock:
    """Uma linha visual: texto, página (0-based), caixa, fonte e alinhamento."""
    text: str
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    font_size: float
    bold: bool
    centered: bool
    page_width: float
    page_height: float
    repaired: bool = False  # texto reconstituído (versalete); evidência mais fraca

    @property
    def height(self):
        return max(1.0, self.y1 - self.y0)

    @property
    def rel_y(self):
        return self.y0 / self.page_height if self.page_height else 0


def _span_text(spans):
    """Texto da linha sem índices sobrescritos de nota de rodapé ("Silva¹")."""
    sizes = [float(span.get("size", 0)) for span in spans if span.get("text", "").strip()]
    biggest = max(sizes, default=0)
    parts = []
    for span in spans:
        text = span.get("text", "")
        size = float(span.get("size", 0))
        superscript = int(span.get("flags", 0)) & 1
        if text.strip() and re.fullmatch(r"\s*\d{1,2}(?:[,\-]\d{1,2})*\s*", text) and (superscript or (biggest and size <= biggest * .75)):
            continue
        parts.append(text)
    return "".join(parts)


def _estimated_width(text, span):
    """Largura aproximada do texto com as fontes básicas do MuPDF."""
    import pymupdf
    name = span.get("font", "").casefold()
    bold = "bold" in name or int(span.get("flags", 0)) & 16
    font = ("tibo" if bold else "tiro") if "times" in name else ("hebo" if bold else "helv")
    return pymupdf.get_text_length(text, fontname=font, fontsize=float(span.get("size", 0)) or 1)


def _line_without_widths(spans):
    """(texto, x final, termina em espaço, começa com espaço) quando faltam as larguras no PDF, ou None.

    Nesses arquivos todas as letras de um trecho ocupam a mesma posição: o MuPDF
    parte palavras e inventa trechos só com espaço. Vale o espaço gravado junto
    do texto; o fim do trecho é estimado pela fonte, para medir distâncias.
    """
    visible = [span for span in spans if span.get("text", "").strip()]
    if not visible:
        return None
    real = sum(span["bbox"][2] - span["bbox"][0] for span in visible)
    if real > .12 * sum(len(span["text"]) * float(span.get("size", 0)) for span in visible):
        return None  # caso comum: larguras presentes (cerca de meio corpo por letra)
    estimated = sum(_estimated_width(span["text"], span) for span in visible)
    if real > .2 * estimated:
        return None
    text, end, spaced = "", None, False
    opens = visible[0]["text"][:1].isspace()
    for span in visible:
        piece, start = span["text"].strip(), span["bbox"][0]
        size = float(span.get("size", 0))
        if text and (spaced or span["text"][:1].isspace() or start - end > .6 * size):
            text += " "
        text += piece
        end = start + _estimated_width(span["text"].rstrip(), span)
        spaced = span["text"][-1:].isspace()
    return text, end, spaced, opens


def read_pdf_lines(document, pages) -> list[PageBlock]:
    """Linhas de PDF em ordem de leitura, unindo fragmentos na mesma altura.

    Texto justificado costuma chegar palavra a palavra; fragmentos com
    sobreposição vertical e pequena distância horizontal formam uma linha.
    """
    result = []
    for page_number in pages:
        page = document[page_number]
        width, height = float(page.rect.width), float(page.rect.height)
        fragments = []
        for block in page.get_text("dict").get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                spans = line.get("spans", [])
                text = normalize_spaces(fix_ligatures(_span_text(spans)))
                if not text:
                    continue
                x0, y0, x1, y1 = map(float, line.get("bbox") or block.get("bbox"))
                rebuilt = _line_without_widths(spans)
                if rebuilt:
                    text, x1 = normalize_spaces(fix_ligatures(rebuilt[0])), rebuilt[1]
                size = max((float(span.get("size", 0)) for span in spans if span.get("text", "").strip()), default=0)
                bold = any(span.get("text", "").strip() and ("bold" in span.get("font", "").casefold() or int(span.get("flags", 0)) & 16) for span in spans)
                fragments.append([x0, y0, x1, y1, size, bold, text, bool(rebuilt), bool(rebuilt) and not rebuilt[2], bool(rebuilt) and rebuilt[3]])
        fragments.sort(key=lambda item: ((item[1] + item[3]) / 2, item[0]))
        merged = []
        for fragment in fragments:
            target = None
            for candidate in merged[-6:]:
                overlap = min(candidate[3], fragment[3]) - max(candidate[1], fragment[1])
                smaller = min(candidate[3] - candidate[1], fragment[3] - fragment[1]) or 1
                gap = fragment[0] - candidate[2]
                if overlap >= .5 * smaller and -2 <= gap <= width * .3:
                    target = candidate
                    break
            if target is None:
                merged.append(fragment)
            else:
                target[2] = max(target[2], fragment[2]); target[1] = min(target[1], fragment[1]); target[3] = max(target[3], fragment[3])
                target[4] = max(target[4], fragment[4]); target[5] = target[5] or fragment[5]
                # Palavra partida em dois fragmentos ("Automaçã" + "o"): sem espaço.
                glued = gap < .12 * max(fragment[4], 1) and target[6][-1:].isalpha() and (
                    fragment[6][:1].islower())
                if target[7] and fragment[7]:  # sem larguras: vale o espaço gravado no texto
                    glued = target[8] and not fragment[9] and gap < .6 * max(fragment[4], 1)
                    target[8] = fragment[8]
                target[6] = target[6] + ("" if glued else " ") + fragment[6]
        for x0, y0, x1, y1, size, bold, text, *_flags in merged:
            fixed, repaired = fix_small_caps(text)
            centered = abs((x0 + x1) / 2 - width / 2) <= width * .16
            result.append(PageBlock(fixed, page_number, x0, y0, x1, y1, size, bold, centered, width, height, repaired))
    result.sort(key=lambda block: (block.page, block.y0, block.x0))
    return result


# --------------------------------------------------------------------- DOCX
DOCX_PAGE = (595.0, 842.0)


def _docx_font_size(paragraph, default=12.0):
    sizes = [run.font.size.pt for run in paragraph.runs if run.text.strip() and run.font.size is not None]
    if sizes:
        return max(sizes)
    style = paragraph.style
    while style is not None:
        if style.font is not None and style.font.size is not None:
            return style.font.size.pt
        style = style.base_style
    return default


def _docx_bold(paragraph):
    runs = [run for run in paragraph.runs if run.text.strip()]
    if runs and all(run.bold or (run.bold is None and run.style is not None and run.style.font.bold) for run in runs):
        return True
    style = paragraph.style
    while style is not None:
        if style.font is not None and style.font.bold is not None:
            return bool(style.font.bold) and not any(run.bold is False for run in runs)
        style = style.base_style
    return False


def _docx_alignment(paragraph):
    alignment = paragraph.alignment
    style = paragraph.style
    while alignment is None and style is not None:
        alignment = style.paragraph_format.alignment if style.paragraph_format is not None else None
        style = style.base_style
    return int(alignment) if alignment is not None else 0


def _page_breaks(element):
    """Quebras de página explícitas ou registradas pelo Word num parágrafo."""
    xml = element.xml
    after = xml.count('w:type="page"')
    # lastRenderedPageBreak marca onde o Word começou uma nova página: antes do texto.
    before = ("<w:pageBreakBefore" in xml and 'w:pageBreakBefore w:val="0"' not in xml) or "<w:lastRenderedPageBreak" in xml
    section = "<w:sectPr" in xml
    return after, before, section


def read_docx_lines(source, max_pages=16) -> tuple[list[PageBlock], int]:
    """Parágrafos do DOCX como linhas, com página estimada por quebras do Word.

    Sem nenhuma quebra registrada, estima uma página a cada ~40 parágrafos.
    Não pretende reproduzir o layout do Word; só a ordem e os sinais de estilo.
    """
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    from src.services.document_handlers import docx_blocks, docx_text

    document = Document(source)
    body = list(docx_blocks(document.element.body))
    has_markers = any(_page_breaks(element)[0] or _page_breaks(element)[1] for element in body)
    width, height = DOCX_PAGE
    blocks, page, y, count = [], 0, 56.0, 0

    def add(paragraph):
        nonlocal page, y, count
        breaks, before, section = _page_breaks(paragraph._p)
        if before and count:
            page, y = page + 1, 56.0
        text = normalize_spaces(fix_ligatures(docx_text(paragraph)))
        size = _docx_font_size(paragraph)
        if text:
            alignment = _docx_alignment(paragraph)
            centered = alignment == 1
            x0, x1 = ((width - 320) / 2, (width + 320) / 2) if centered else ((300.0, width - 56) if alignment == 2 else (56.0, width - 56))
            fixed, repaired = fix_small_caps(text)
            blocks.append(PageBlock(fixed, page, x0, y, x1, y + size * 1.2, size, _docx_bold(paragraph), centered, width, height, repaired))
            count += 1
        y += size * 1.6
        if breaks or section or (not has_markers and count and count % 40 == 0 and text):
            page, y = page + max(1, breaks), 56.0

    for element in body:
        if page >= max_pages:
            break
        if element.tag.endswith("}p"):
            add(Paragraph(element, document))
        elif element.tag.endswith("}tbl"):
            for row in Table(element, document).rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        add(paragraph)
    return blocks, page + 1
