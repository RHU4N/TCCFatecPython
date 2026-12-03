"""Estrutura acadêmica: papel de cada página e grupos de linhas próximas.

Papéis de página: capa, rosto (folha de rosto), aprovacao, ficha, artigo
(primeira página de artigo, com título e resumo juntos), resumo, abstract,
sumario, pretextual (dedicatória/agradecimentos), texto (corpo).

Regiões pré-textuais ("front") são as partes de capa, folha de rosto,
aprovação e cabeçalho de artigo onde ficam título, autores, orientador e ano.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from src.services.metadata import classify as c
from src.services.metadata.layout import PageBlock
from src.services.metadata.text import join_lines, normalize_search, normalize_spaces, plain

TITLE_LABEL = re.compile(r"^\s*t[ií]tulo(?:\s+do\s+trabalho)?\s*:\s*(.*)$", re.IGNORECASE)
AUTHOR_LABEL = re.compile(r"^\s*autor(?:es|a|as|\(es\)|\(a\))?\s*:\s*(.*)$", re.IGNORECASE)
COADVISOR_LABEL = re.compile(r"^\s*co[\s\-]?orienta(?:dora|dor\(a\)|dor|ção|cao)(?![a-z])\s*[:\-–]?\s*(.*)$", re.IGNORECASE)
ADVISOR_LABEL = re.compile(
    r"^\s*(?:(?:professor|professora|prof\.?|profa\.?|profº|prof\(a\)\.?)\s+)?"
    r"orienta(?:dor\(a\)|dor\(es\)|dores|doras|dora|dor|ção|cao)(?![a-z])\.?\s*[:\-–]?\s*(.*)$", re.IGNORECASE)
TEACHER_LABEL = re.compile(r"^\s*(?:professor|professora|professor\(a\))\s*:\s*(.*)$", re.IGNORECASE)
SIGNATURE = re.compile(r"^[_\-\s.]{6,}$")


@dataclass
class Group:
    """Linhas próximas com a mesma formatação e o papel deduzido do conjunto."""
    lines: list[PageBlock]
    roles: list[str]
    role: str = ""

    @property
    def page(self):
        return self.lines[0].page

    @property
    def text(self):
        return join_lines(line.text for line in self.lines)

    @property
    def size(self):
        return max(line.font_size for line in self.lines)

    @property
    def bold(self):
        return all(line.bold for line in self.lines)

    @property
    def centered(self):
        return all(line.centered for line in self.lines)

    @property
    def rel_y(self):
        return self.lines[0].rel_y

    @property
    def repaired(self):
        return any(line.repaired for line in self.lines)


@dataclass
class Structure:
    """Documento analisado: papéis das páginas, grupos pré-textuais e sinais acadêmicos."""
    blocks: list[PageBlock]
    raw: list[PageBlock]
    page_roles: dict[int, str] = field(default_factory=dict)
    front: dict[int, list[Group]] = field(default_factory=dict)  # página -> grupos pré-textuais
    ficha: list[PageBlock] = field(default_factory=list)
    resumo_page: int | None = None
    signals: dict[str, int] = field(default_factory=dict)

    @property
    def academic(self):
        """Pelo menos dois sinais independentes; um só não basta para aceitar heurísticas de leiaute."""
        return sum(1 for value in self.signals.values() if value) >= 2

    def groups(self, *roles):
        """Grupos pré-textuais em ordem de página, opcionalmente filtrados por papel."""
        return [group for page in sorted(self.front) for group in self.front[page] if not roles or group.role in roles]


def line_role(text: str) -> str:
    """Papel de uma linha isolada. A ordem dos testes é significativa."""
    stripped = normalize_spaces(text)
    lower = normalize_search(stripped)
    if not stripped or SIGNATURE.match(stripped) or re.fullmatch(r"[\d\W]+", stripped):
        return "vazio"
    if TITLE_LABEL.match(stripped):
        return "rotulo_titulo"
    if AUTHOR_LABEL.match(stripped):
        return "rotulo_autor"
    if COADVISOR_LABEL.match(stripped):
        return "coorientador"
    if ADVISOR_LABEL.match(stripped) or TEACHER_LABEL.match(stripped):
        return "orientador"
    if c.is_institution_line(stripped):
        return "instituicao"
    if lower.startswith(("curso superior", "curso de ", "tecnologia em ")) or lower == "curso":
        return "curso"
    if c.parse_place_date(stripped)[0] or (len(stripped.split()) <= 6 and c.looks_like_place(stripped)):
        return "local"
    if c.is_nature_line(stripped):
        return "natureza"
    if any(term in lower for term in ("banca examinadora", "examinador", "data de aprovacao", "data da aprovacao", "aprovado em")):
        return "banca"
    if c.has_academic_prefix(stripped) and c.looks_like_person_name(c.strip_academic_prefix(stripped)):
        return "titulado"
    people = c.split_people(stripped)
    if people and all(c.looks_like_person_name(person) for person in people):
        return "nome"
    return "texto"


def _group_lines(lines: list[PageBlock]) -> list[list[PageBlock]]:
    """Agrupa linhas vizinhas por distância, tamanho de fonte e negrito."""
    groups = []
    for line in lines:
        if groups:
            previous = groups[-1][-1]
            size = max(previous.font_size, line.font_size, 1)
            gap = line.y0 - previous.y1
            if gap <= 1.25 * size and abs(previous.font_size - line.font_size) <= 1.5 and not (
                    previous.bold != line.bold and gap > .6 * size) and line.page == previous.page:
                groups[-1].append(line)
                continue
        groups.append([line])
    return groups


def _group_role(roles: list[str]) -> str:
    """Papel do grupo. "titulo" é o resíduo: o que não é nenhum outro papel."""
    present = set(roles) - {"vazio"}
    if not present:
        return "vazio"
    if "rotulo_titulo" in present:
        return "rotulo_titulo"
    if "rotulo_autor" in present:
        return "rotulo_autor"
    if "natureza" in present:
        return "natureza"
    first = next(role for role in roles if role != "vazio")
    if first == "instituicao":
        return "instituicao"
    if "curso" in present and present <= {"curso", "texto", "instituicao", "nome"}:
        return "curso"
    if present <= {"local", "nome"} and "local" in present and roles.count("nome") <= 1:
        return "local"
    if present <= {"nome", "titulado"} and "nome" in present:
        return "nomes"
    if "orientador" in present or "coorientador" in present:
        return "orientador"
    if present & {"banca", "titulado"}:
        return "banca"
    if present <= {"texto", "nome"} and "texto" in present:
        return "titulo"
    return "outro"


def _split_institution_course(group: Group) -> list[Group]:
    """Um bloco de cabeçalho pode trazer instituição e curso juntos; um bloco
    misto (ex.: autores seguidos da instituição no artigo) é separado por papel."""
    if group.role == "outro" and len(set(group.roles)) > 1:
        parts, start = [], 0
        for index in range(1, len(group.roles) + 1):
            if index == len(group.roles) or group.roles[index] != group.roles[start]:
                roles = group.roles[start:index]
                parts.append(Group(group.lines[start:index], roles, _group_role(roles)))
                start = index
        return parts
    if group.role != "instituicao" or "curso" not in group.roles:
        return [group]
    index = group.roles.index("curso")
    return [Group(group.lines[:index], group.roles[:index], "instituicao"), Group(group.lines[index:], group.roles[index:], "curso")]


def remove_running_lines(blocks: list[PageBlock]) -> list[PageBlock]:
    """Remove cabeçalhos/rodapés repetidos e números de página."""
    pages = {block.page for block in blocks}
    if len(pages) < 2:
        return [block for block in blocks if not (re.fullmatch(r"\d{1,3}", block.text) and (block.rel_y < .1 or block.rel_y > .9))]
    band = lambda block: block.rel_y < .07 or block.rel_y > .9
    keys = Counter()
    for block in blocks:
        if band(block):
            keys[(re.sub(r"\d+", "#", normalize_search(block.text)), block.page)] += 1
    repeated = Counter(key for key, _page in keys)
    result = []
    for block in blocks:
        key = re.sub(r"\d+", "#", normalize_search(block.text))
        if band(block) and (repeated[key] >= 3 or re.fullmatch(r"\d{1,3}", block.text)):
            continue
        result.append(block)
    return result


def _page_role(lines: list[PageBlock], index: int) -> str:
    """Papel da página pelos cabeçalhos e termos presentes."""
    texts = [line.text for line in lines]
    kinds = [c.heading_kind(text) for text in texts]
    inline = [c.inline_heading(text)[0] for text in texts]
    joined = normalize_search(" ".join(texts))
    leaders = sum(bool(re.search(r"\.{4,}|…{2,}", text)) for text in texts)
    if "sumario" in kinds or leaders >= 4:
        return "sumario"
    if "resumo" in kinds or "resumo" in inline:
        return "artigo" if index == 0 or _has_front_above(lines, kinds, inline) else "resumo"
    if "abstract" in kinds or "abstract" in inline:
        return "artigo" if index == 0 else "abstract"
    if "ficha catalografica" in joined or "dados internacionais de catalogacao" in joined or re.search(r"\b(?:cdd|cdu)\b", joined) \
            or ("elaborada" in joined and "biblioteca" in joined) or "ficha elaborada" in joined:
        return "ficha"
    if any(term in joined for term in ("banca examinadora", "folha de aprovacao", "data de aprovacao", "data da aprovacao", "aprovado em", "examinador")):
        return "aprovacao"
    if "agradecimentos" in kinds:
        return "pretextual"
    if "introducao" in kinds or "referencias" in kinds:
        return "texto"
    return "capa" if index == 0 else "rosto"


def _has_front_above(lines, kinds, inline):
    """Página de resumo com título/autor acima do cabeçalho (artigo)."""
    for position, line in enumerate(lines):
        if kinds[position] in {"resumo", "abstract"} or inline[position]:
            above = [other for other in lines[:position] if line_role(other.text) not in {"vazio"}]
            return len(above) >= 2
    return False


def analyse(blocks: list[PageBlock], max_front_page: int = 6) -> Structure:
    """Monta a Structure a partir das linhas em ordem de leitura.

    Depois de resumo, sumário, agradecimentos ou corpo, páginas não são mais capa
    ou rosto: é o que evita tirar autores e títulos do meio do trabalho.
    """
    ordered = sorted(blocks, key=lambda block: (block.page, block.y0, block.x0))
    cleaned = remove_running_lines(ordered)
    structure = Structure(cleaned, ordered)
    by_page = defaultdict(list)
    for block in cleaned:
        by_page[block.page].append(block)
    closed = False        # depois de resumo/sumário/agradecimentos/corpo
    after_ficha = False   # depois da ficha só a folha de aprovação ainda é pré-textual
    for index, page in enumerate(sorted(by_page)):
        lines = by_page[page]
        role = _page_role(lines, index)
        if role == "rosto" and index > 2:
            role = "texto"  # sem marcadores, só as 3 primeiras páginas podem ser capa/rosto
        if role in {"capa", "rosto"} and (closed or after_ficha):
            role = "texto" if closed else "pretextual"
        structure.page_roles[page] = role
        selected = []
        if role == "ficha":
            structure.ficha.extend(lines)
            after_ficha = True
        elif page < max_front_page and ((role in {"capa", "rosto"}) or (role == "aprovacao" and not closed)):
            selected = lines
        elif role in {"artigo", "resumo"} and page < max_front_page and not closed:
            # Só o que está acima do primeiro cabeçalho de resumo/abstract.
            for line in lines:
                if c.heading_kind(line.text) in {"resumo", "abstract"} or c.inline_heading(line.text)[0]:
                    break
                selected.append(line)
        # Números soltos (página, nota) não separam linhas de um mesmo bloco.
        selected = [line for line in selected if not re.fullmatch(r"\d{1,3}", line.text.strip())]
        if selected:
            groups = []
            for chunk in _group_lines(selected):
                roles = [line_role(line.text) for line in chunk]
                group = Group(chunk, roles)
                group.role = _group_role(roles)
                groups.extend(_split_institution_course(group))
            structure.front[page] = groups
        if role in {"resumo", "artigo"} and structure.resumo_page is None:
            structure.resumo_page = page
        if role in {"resumo", "artigo", "abstract", "sumario", "texto", "pretextual"}:
            closed = True
    structure.signals = _signals(structure)
    return structure


def _signals(structure: Structure) -> dict[str, int]:
    """Indícios de trabalho acadêmico usados por Structure.academic."""
    groups = structure.groups()
    roles = Counter(group.role for group in groups)
    resumo = any(c.heading_kind(block.text) == "resumo" or c.inline_heading(block.text)[0] == "resumo" for block in structure.blocks)
    return {
        "instituicao": sum(1 for group in groups if group.role == "instituicao" and group.rel_y < .35),
        "natureza": sum(1 for group in groups if group.role == "natureza" and re.search(
            r"apresentad|submetid|requisito|exigencia|obtencao", normalize_search(group.text))),
        "local_data": sum(1 for group in groups if group.role == "local" and any(c.parse_place_date(line.text)[0] for line in group.lines)),
        "orientador": 0,  # definido pelo serviço quando o nome é aceito
        "resumo": int(resumo),
        "sumario_ou_ficha": int(any(role in {"sumario", "ficha", "aprovacao"} for role in structure.page_roles.values())),
    }


def same_text(first: str, second: str) -> bool:
    return plain(first) == plain(second)
