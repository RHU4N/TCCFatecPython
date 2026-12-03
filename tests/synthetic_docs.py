"""Documentos acadêmicos SINTÉTICOS para testes (nomes e textos fictícios).

Reproduzem padrões de layout observados nas amostras reais (capa, folha de
rosto, ficha, resumo depois da 6ª página, palavras-chave com variações...)
sem copiar nenhum conteúdo real.
"""
from pathlib import Path

import pymupdf

WIDTH, HEIGHT = 595, 842


def line(text, y, size=12, bold=False, center=True, x=72):
    return {"text": text, "y": y, "size": size, "bold": bold, "center": center, "x": x}


def make_pdf(path, pages):
    """pages: lista de páginas; cada página é uma lista de dicts de line()."""
    document = pymupdf.open()
    for page_lines in pages:
        page = document.new_page(width=WIDTH, height=HEIGHT)
        for item in page_lines:
            font = "hebo" if item["bold"] else "helv"
            width = pymupdf.get_text_length(item["text"], fontname=font, fontsize=item["size"])
            x = (WIDTH - width) / 2 if item["center"] else item["x"]
            page.insert_text((x, item["y"]), item["text"], fontname=font, fontsize=item["size"])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    document.save(path)
    document.close()
    return Path(path)


def paragraph(text, y, size=12, width=80, step=18, x=72):
    """Quebra um texto em linhas à esquerda (corpo do resumo)."""
    words, lines, current = text.split(), [], ""
    for word in words:
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        lines.append(current)
    return [line(text_line, y + index * step, size, center=False, x=x) for index, text_line in enumerate(lines)], y + len(lines) * step


RESUMO = ("Este trabalho apresenta o desenvolvimento de uma plataforma fictícia para organizar o empréstimo de equipamentos "
          "em laboratórios de informática. A pesquisa utilizou entrevistas com usuários simulados e testes de usabilidade "
          "para avaliar o sistema proposto, que reduziu o tempo de atendimento e melhorou o controle do inventário. "
          "Os resultados indicam que a solução é viável para instituições de pequeno porte.")
RESUMO_FIM = "viável para instituições de pequeno porte."


def cover_tcc(path, *, title=("SISTEMA FICTÍCIO PARA GESTÃO", "DE LABORATÓRIOS DIDÁTICOS"), authors=("ANA CLARA FICTÍCIA", "BRUNO TESTE DE SOUZA"),
              course="GESTÃO DA PRODUÇÃO INDUSTRIAL", city="COTIA/SP", date="2º SEMESTRE/2026", advisor_line="Orientador: Prof. Me. Carlos Exemplo Lima",
              filler_pages=4, keywords="Palavras-chave: Laboratório. Inventário. Empréstimo de equipamentos.", resumo=RESUMO,
              rosto_date=None, nature=True, extra_cover=()):
    """TCC com capa, folha de rosto, ficha, páginas pré-textuais e resumo tardio."""
    capa = [line("CENTRO ESTADUAL DE EDUCAÇÃO TECNOLÓGICA PAULA SOUZA", 80, 13, True),
            line("FACULDADE DE TECNOLOGIA DE COTIA", 100, 13, True),
            line(f"CURSO SUPERIOR DE TECNOLOGIA EM {course}", 122, 12, True)]
    capa += [line(name, 250 + 18 * index, 12, True) for index, name in enumerate(authors)]
    capa += [line(text, 420 + 20 * index, 15, True) for index, text in enumerate(title)]
    capa += [line(city, 740, 12, True), line(date, 758, 12, True)] + list(extra_cover)
    rosto = [line(name, 90 + 18 * index, 12, True) for index, name in enumerate(authors)]
    rosto += [line(text, 300 + 20 * index, 15, True) for index, text in enumerate(title)]
    if nature:
        rosto += [line("Trabalho de Conclusão de Curso apresentado à", 470, 11, center=False, x=300),
                  line("Faculdade de Tecnologia de Cotia como requisito", 485, 11, center=False, x=300),
                  line("parcial para obtenção do título de Tecnólogo.", 500, 11, center=False, x=300)]
    if advisor_line:
        rosto.append(line(advisor_line, 540, 11, center=False, x=300))
    rosto += [line(city, 740, 12, True), line(rosto_date or date, 758, 12, True)]
    ficha = [line("FICHA CATALOGRÁFICA", 400, 10, True), line("Elaborada pela biblioteca da unidade", 420, 10)]
    fillers = [[line("AGRADECIMENTOS", 90, 12, True), line("Agradecemos às pessoas fictícias que ajudaram neste trabalho.", 130, 12, center=False)]
               for _ in range(filler_pages)]
    body, end = paragraph(resumo, 130)
    resumo_page = [line("RESUMO", 90, 12, True)] + body
    if keywords:
        resumo_page.append(line(keywords, end + 30, 12, center=False))
    abstract = [line("ABSTRACT", 90, 12, True), line("This work presents a fictitious platform for laboratory equipment.", 130, 12, center=False),
                line("Keywords: Laboratory. Inventory.", 170, 12, center=False)]
    sumario = [line("SUMÁRIO", 90, 12, True), line("1 INTRODUÇÃO ........................................ 11", 130, 12, center=False)]
    intro = [line("1 INTRODUÇÃO", 90, 12, True), line("Texto do corpo do trabalho citando 1999 e 2015 em referências.", 130, 12, center=False)]
    return make_pdf(path, [capa, rosto, ficha, *fillers, resumo_page, abstract, sumario, intro])


def article(path, *, title=("Avaliação Fictícia de Desempenho em", "Aplicações Web Didáticas"),
            authors="Daniel Exemplo Ramos, Elisa Teste Moura", resumo=RESUMO, with_year=False):
    page = [line(title[0], 90, 15, True), line(title[1], 108, 15, True), line(authors, 140, 12, True),
            line("Faculdade de Tecnologia Fictícia", 158, 11)]
    page.append(line("Resumo. " + resumo[:90], 200, 11, center=False))
    body, end = paragraph(resumo[90:], 218, 11)
    page += body
    page.append(line("Palavras-chaves: desempenho; aplicações web; testes.", end + 20, 11, center=False))
    page.append(line("Abstract. This fictitious paper evaluates web performance.", end + 50, 11, center=False))
    page.append(line("1. Introdução", end + 90, 13, True))
    if with_year:
        page.append(line("Cotia, 2025", 800, 10))
    return make_pdf(path, [page, [line("Corpo do artigo.", 90, 11, center=False)]])


def chat_export(path, pages=30):
    """Exportação de conversa (não acadêmica) com rótulos genéricos vazios."""
    content = []
    for index in range(pages):
        content.append([line(f"segunda {10 + index % 12}:00", 40, 10, True),
                        line("Título:", 120, 9, center=False), line("Autor:", 135, 9, center=False),
                        line("Resumo:", 150, 9, center=False), line("Arquivo: exemplo.pdf", 165, 9, center=False),
                        line("Podemos montar uma prova de conceito com Python e uma pasta compartilhada.", 220, 12, center=False),
                        line("Google Drive", 260, 11, center=False), line("Servidor da Fatec", 280, 11, center=False)])
    return make_pdf(path, content)


def image_only_pdf(path):
    document = pymupdf.open()
    page = document.new_page(width=WIDTH, height=HEIGHT)
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pixmap.clear_with(200)
    page.insert_image(pymupdf.Rect(100, 100, 300, 300), pixmap=pixmap)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    document.save(path)
    document.close()
    return Path(path)


def docx_tcc(path, *, title="Aplicativo Fictício de Monitoramento Ambiental", authors=("Fernanda Exemplo Alves",),
             advisor="Orientadora: Profa. Dra. Helena Teste Costa", date=("Cotia", "2025"), resumo=RESUMO):
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Pt

    document = Document()

    def add(text, size=12, bold=False, center=True):
        paragraph = document.add_paragraph()
        run = paragraph.add_run(text)
        run.font.size = Pt(size)
        run.bold = bold
        if center:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        return paragraph

    def blank(count=3):
        for _ in range(count):
            document.add_paragraph()

    def page_break():
        document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    add("FACULDADE DE TECNOLOGIA DE COTIA", 13, True)
    add("Curso Superior de Tecnologia em Gestão Empresarial", 12, True)
    blank()
    for name in authors:
        add(name, 12, True)
    blank()
    add(title, 16, True)
    blank(6)
    add(date[0], 12, True); add(date[1], 12, True)
    page_break()
    for name in authors:
        add(name, 12, True)
    blank()
    add(title, 16, True)
    blank()
    add("Trabalho de Graduação apresentado à Faculdade de Tecnologia de Cotia como requisito parcial para obtenção do título de Tecnólogo.", 11, center=False)
    add(advisor, 11, center=False)
    blank(4)
    add(date[0], 12, True); add(date[1], 12, True)
    page_break()
    add("RESUMO", 12, True)
    add(resumo, 12, center=False)
    add("Palavras-chave: Monitoramento; Sensores; Aplicativo.", 12, center=False)
    page_break()
    add("ABSTRACT", 12, True)
    add("This fictitious work describes an environmental monitoring app.", 12, center=False)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    document.save(path)
    return Path(path)
