"""Formatos aceitos. O DOCX é recomposto internamente, nunca aberto em outro programa."""
from html import escape
from io import BytesIO
from pathlib import Path
from abc import ABC, abstractmethod

import pymupdf as fitz

LEGACY_DOC_MESSAGE = "Formato .doc legado ainda não suportado. Converta para PDF ou DOCX."
SUPPORTED_EXTENSIONS = {".pdf", ".docx"}


def docx_blocks(container):
    """Parágrafos e tabelas na ordem do texto, entrando nos invólucros do Word.

    Sumário automático e controles de conteúdo ficam em w:sdt; marcadores ficam
    soltos no corpo e não têm texto. Nenhum deles pode impedir a leitura.
    """
    for element in container:
        kind = element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""
        if kind in {"p", "tbl"}:
            yield element
        elif kind in {"sdt", "sdtContent", "customXml", "ins", "smartTag"}:
            yield from docx_blocks(element)


def docx_text(paragraph):
    """Texto do parágrafo, inclusive o digitado em campos de modelos do Word."""
    if not paragraph._p.xpath("./w:sdt | ./w:ins | ./w:smartTag | ./w:customXml"):
        return paragraph.text
    parts = []
    for node in paragraph._p.xpath(".//w:t | .//w:tab[not(ancestor::w:pPr)] | .//w:br"):
        parts.append({"tab": "\t", "br": "\n"}.get(node.tag.rsplit("}", 1)[-1], node.text or ""))
    return "".join(parts)


class DocumentHandler(ABC):
    """Abre e valida um formato. Um formato novo é uma nova subclasse em ``handler_for``."""
    @abstractmethod
    def open(self, source):
        """Documento paginado interno, para extração e consulta protegida."""

    def validate(self, source):
        """Gera ValueError se o documento não puder ser consultado."""
        with self.open(source) as document:
            if document.page_count < 1:
                raise ValueError("Documento sem páginas.")


class PdfDocumentHandler(DocumentHandler):
    def open(self, source):
        try:
            document = fitz.open(source)
            if not document.is_pdf or document.needs_pass or document.page_count < 1:
                document.close()
                raise ValueError("PDF vazio ou protegido por senha.")
            return document
        except Exception as error:
            raise ValueError("PDF inválido, protegido por senha ou corrompido.") from error


class DocxDocumentHandler(DocumentHandler):
    def validate(self, source):
        from docx import Document
        try:
            document = Document(source)
            if next(docx_blocks(document.element.body), None) is None:
                raise ValueError("DOCX sem parágrafos ou tabelas para consulta.")
        except Exception as error:
            raise ValueError("DOCX inválido ou corrompido.") from error

    def open(self, source):
        """Recompõe textos e tabelas com as fontes do MuPDF. Não reproduz o leiaute do Word.

        Todo texto é escapado e links, scripts, OLE, imagens e relações externas são
        omitidos: o renderizador nunca busca conteúdo fora do arquivo. As páginas
        usam o mesmo leitor protegido e rasterizado do PDF.
        """
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        try:
            docx = Document(source)
            parts = []
            for element in docx_blocks(docx.element.body):
                if element.tag.endswith("}p"):
                    paragraph = Paragraph(element, docx)
                    text = escape(docx_text(paragraph)).replace("\n", "<br>")
                    style = paragraph.style.name if paragraph.style else ""
                    tag = "h2" if style.startswith("Heading") or style == "Title" else "p"
                    parts.append(f"<{tag}>{text or '&#160;'}</{tag}>")
                elif element.tag.endswith("}tbl"):
                    table = Table(element, docx)
                    parts.append("<table>" + "".join("<tr>" + "".join(f"<td>{escape(cell.text)}</td>" for cell in row.cells) + "</tr>" for row in table.rows) + "</table>")
            html = "<html><body>" + "".join(parts) + "</body></html>"
            story = fitz.Story(html=html, user_css="body {font-family: sans-serif; font-size: 11pt;} p {margin: 0 0 8pt;} td {border: 1px solid #ccc; padding: 4pt;}")
            output = BytesIO()
            writer = fitz.DocumentWriter(output)
            page_rect = fitz.Rect(0, 0, 595, 842)
            try:
                more = True
                while more:
                    device = writer.begin_page(page_rect)
                    more, _filled = story.place(fitz.Rect(48, 48, 547, 794))
                    story.draw(device)
                    writer.end_page()
            finally:
                writer.close()
            return fitz.open(stream=output.getvalue(), filetype="pdf")
        except Exception as error:
            raise ValueError("DOCX inválido ou corrompido. Converta para PDF se o problema persistir.") from error


def handler_for(source):
    """Leitor do formato pela extensão; formatos não aceitos geram ValueError."""
    extension = Path(source).suffix.casefold()
    if extension == ".doc":
        raise ValueError(LEGACY_DOC_MESSAGE)
    if extension == ".pdf":
        return PdfDocumentHandler()
    if extension == ".docx":
        return DocxDocumentHandler()
    raise ValueError("Formato não suportado. Selecione PDF ou DOCX.")
