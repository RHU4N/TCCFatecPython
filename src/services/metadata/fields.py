"""Candidatos por campo e escolha por evidências.

Cada função recebe a ``Structure`` do documento e devolve um ``Candidate``.
``confidence`` é uma pontuação heurística (não uma probabilidade). Valores
abaixo do limiar de aceitação viram apenas sugestão para a revisão humana.

Regra geral: na dúvida, rebaixar a confiança ou devolver conflito. Um valor
errado aceito sozinho é pior que um trabalho a mais na revisão. Antes de
relaxar uma regra, meça o efeito com scripts/evaluate_metadata_extraction.py.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from src.services.metadata import classify as c
from src.services.metadata.layout import PageBlock
from src.services.metadata.structure import (ADVISOR_LABEL, AUTHOR_LABEL, COADVISOR_LABEL, TEACHER_LABEL, TITLE_LABEL,
                                             Group, Structure, line_role)
from src.services.metadata.text import display_case, join_lines, name_case, normalize_search, normalize_spaces, plain


@dataclass(frozen=True)
class Candidate:
    """Valor proposto para um campo, com a evidência que o sustenta.

    ``rule`` é gravada em metadata.json e define a mensagem da Central de Revisão:
    uma regra nova precisa de texto correspondente em src/ui/admin_common.py.
    """
    value: object
    confidence: float
    evidence: str = ""
    origin: str = "documento"
    page: int | None = None
    rule: str = ""
    status: str = ""          # aceito | nao_localizado | rejeitado | conflito (definido no serviço)
    present: bool = False      # há evidência de que o campo existe no documento
    extra: tuple = ()          # pares (chave, valor) adicionais para a evidência


NONE = Candidate("", 0, "Não localizado")


# ----------------------------------------------------------------- título
CONNECTOR_END = {"de", "da", "do", "das", "dos", "e", "em", "para", "a", "o", "as", "os", "na", "no", "com", "por", "ao", "à", "um", "uma"}

# Só preposições: letras soltas podem encerrar um título legítimo ("Turma A", "Vitamina E").
DANGLING_END = {"de", "da", "do", "das", "dos", "em", "para", "na", "no", "nas", "nos", "com", "por", "ao", "pela", "pelo"}


def title_text(lines: list[PageBlock]) -> str:
    """Une as linhas do título e trata "SIGLA" + explicação como título e subtítulo."""
    texts = [normalize_spaces(line.text) for line in lines if line.text.strip()]
    if len(texts) >= 2:
        first = texts[0]
        last_word = normalize_search(first.split()[-1]) if first.split() else ""
        second_word = normalize_search(texts[1].split()[0]) if texts[1].split() else ""
        if (len(first.split()) <= 3 and last_word not in CONNECTOR_END and second_word not in CONNECTOR_END
                and not first.endswith((":", "-", "–")) and texts[1][:1].isupper()):
            texts = [first.rstrip(".") + ":"] + texts[1:]  # "SIG OS" / "Sistema para..." -> título: subtítulo
    value = join_lines(texts).strip(" .;")
    return display_case(value)


def _labeled_title(structure: Structure):
    """Título precedido de rótulo explícito; é a evidência mais forte."""
    for group in structure.groups("rotulo_titulo"):
        for index, line in enumerate(group.lines):
            match = TITLE_LABEL.match(line.text)
            if not match:
                continue
            rest = [PageBlock(match.group(1), line.page, line.x0, line.y0, line.x1, line.y1, line.font_size, line.bold, line.centered,
                              line.page_width, line.page_height)] if match.group(1).strip() else []
            following = []
            if not rest:
                for other, role in zip(group.lines[index + 1:], group.roles[index + 1:]):
                    if role not in {"texto", "nome"}:
                        break
                    following.append(other)
            value = title_text(rest + following)
            if value and 4 <= len(value) <= 320 and not c.is_institution_line(value):
                return Candidate(value, .98, "Título explicitamente identificado: " + value[:200], page=line.page, rule="rotulo", present=True)
    return None


def extract_title(structure: Structure, filename="") -> Candidate:
    """Escolhe o bloco de título por posição, fonte, vizinhança e repetição na folha de rosto.

    Dois blocos com pontuação próxima viram conflito. O nome do arquivo é só
    sugestão. Título que termina em preposição é rebaixado: costuma estar cortado.
    """
    labeled = _labeled_title(structure)
    if labeled:
        return labeled
    candidates = []
    pages_by_text = defaultdict(set)
    for page, groups in structure.front.items():
        sizes = sorted(line.font_size for group in groups for line in group.lines) or [10]
        median = sizes[len(sizes) // 2]
        role = structure.page_roles.get(page)
        roles = [group.role for group in groups]
        title_groups = [group for group in groups if group.role == "titulo"]
        for position, group in enumerate(groups):
            if group.role != "titulo":
                continue
            value = title_text(group.lines)
            if not c.looks_like_title(value) and not (len(value.split()) >= 2 and len(group.lines) > 1):
                continue
            pages_by_text[plain(value)].add(page)
            neighbours = roles[max(0, position - 1):position] + roles[position + 1:position + 2]
            score = .40 + (.10 if group.bold else 0) + (.08 if group.size >= median * 1.1 else 0) + (.05 if group.centered else 0)
            score += .07 if role in {"capa", "artigo"} else 0
            score += .10 if "nomes" in neighbours else 0
            if role in {"capa", "rosto"} and group.rel_y < .12:
                score -= .25  # faixa de cabeçalho institucional
            if role in {"artigo", "resumo"} and group is title_groups[0] and roles[position + 1:position + 2] == ["nomes"]:
                score += .25  # artigo: título no topo seguido dos autores
            if role == "capa" and len(title_groups) == 1 and {"instituicao", "nomes", "local"} <= set(roles):
                score += .08  # capa completa com um único bloco de título
            if len(value.split()) > 30:
                score -= .2
            candidates.append((score, value, group))
    if not candidates:
        fallback = normalize_spaces(re.sub(r"[_\-]+", " ", filename.rsplit(".", 1)[0])) if filename else ""
        return Candidate(fallback, .25 if fallback else 0, "Nome do arquivo: apenas sugestão", "nome_arquivo")
    best = {}
    for score, value, group in candidates:
        key = plain(value)
        repeated = len(pages_by_text[key]) > 1
        total = score + (.30 if repeated else 0)
        if key not in best or total > best[key][0]:
            best[key] = (total, value, group, repeated)
    ranked = sorted(best.values(), key=lambda item: item[0], reverse=True)
    score, value, group, repeated = ranked[0]
    if len(ranked) > 1 and score - ranked[1][0] < .08:
        other = plain(ranked[1][1])
        if other not in plain(value) and plain(value) not in other:
            return Candidate("", .35, "Candidatos de título conflitantes", page=group.page, rule="conflito", present=True,
                             extra=(("valor_sugerido", value),))
    rule = "repetido_capa_rosto" if repeated else "layout"
    evidence = "Título repetido na capa e na folha de rosto" if repeated else "Posição, fonte e vizinhança na capa"
    if group.repaired:
        score = min(score, .7)
        evidence += "; texto do PDF reconstituído (versalete), conferir"
    if normalize_search(value.split()[-1]) in DANGLING_END:
        # "Gestão de estoque na" + linha com nome de instituição: título cortado.
        score = min(score, .6)
        evidence += "; título termina em conectivo e pode estar incompleto"
    return Candidate(value, min(score, .97), evidence, page=group.page, rule=rule, present=True)


# ---------------------------------------------------------------- pessoas
def _clean_person(value: str) -> str:
    """Retira titulação, papel entre parênteses e instituição de um nome."""
    value = re.sub(r"\((?:co-?autor[a]?|autor[a]?|orientador[a]?|org\.?)\)", "", value, flags=re.IGNORECASE)
    value = c.strip_academic_prefix(value)
    value = re.split(r"\s+[–—-]\s+|,\s*(?=(?:fatec|faculdade|departamento|universidade))|\(", value, flags=re.IGNORECASE)[0]
    return normalize_spaces(value).strip(" .,;:–-")


def _name_continuation(value: str, following: PageBlock | None, current: PageBlock) -> str:
    """Nome quebrado em duas linhas ("Maria Exemplo de" / "Souza Lima")."""
    if following is None or following.page != current.page or following.y0 - current.y1 > 1.6 * max(current.font_size, 1):
        return value
    nxt = normalize_spaces(following.text).strip(" .")
    words = nxt.split()
    if not 1 <= len(words) <= 3 or line_role(following.text) in {"instituicao", "local", "curso", "orientador", "banca", "natureza"}:
        return value
    if not all(re.fullmatch(r"[A-ZÀ-Ý][A-Za-zÀ-ÿ'’\-]*|d[aeo]s?|e", word) for word in words):
        return value
    ends_with_connector = normalize_search(value.split()[-1]) in {"de", "da", "do", "das", "dos", "e"} if value.split() else False
    combined = f"{value} {nxt}"
    if plain(nxt) in plain(value):
        return value
    if (ends_with_connector or words[0].casefold() in {"de", "da", "do", "das", "dos"} or normalize_search(words[-1]) in {"filho", "neto", "junior", "sobrinho"}
            or (len(words) == 1 and len(value.split()) <= 4)) and c.looks_like_person_name(combined) and len(combined.split()) <= 8:
        return combined
    return value


def _advisor_candidates(structure: Structure):
    """(prioridade, nome, página, regra). Prioridade maior = evidência mais forte."""
    found = []
    pages = sorted(structure.front)
    for page in pages:
        lines = [line for group in structure.front[page] for line in group.lines]
        for index, line in enumerate(lines):
            following = lines[index + 1] if index + 1 < len(lines) else None
            if COADVISOR_LABEL.match(line.text):
                continue
            match = ADVISOR_LABEL.match(line.text)
            teacher = TEACHER_LABEL.match(line.text)
            if match or teacher:
                rest = (match or teacher).group(1)
                if re.match(r"^\s*(?:prof\S*\s+)?orientador(?:es|as|\(es\))", line.text, re.IGNORECASE):
                    people = [_clean_person(person) for person in c.split_people(rest)]
                    if len(people) > 1:
                        # O cadastro guarda um orientador: mais de um nome vira conflito para
                        # revisão, e um par ilegível não é aceito como se fosse uma pessoa só.
                        names = [person for person in people if c.looks_like_person_name(person)]
                        found.extend((3, person, page, "rotulo") for person in names if len(names) > 1)
                        continue
                if rest.strip():
                    name = _name_continuation(_clean_person(rest), following, line)
                elif following is not None:
                    name = _clean_person(following.text)
                    after = lines[index + 2] if index + 2 < len(lines) else None
                    name = _name_continuation(name, after, following)
                else:
                    name = ""
                if not rest.strip() and not name and index and c.has_academic_prefix(lines[index - 1].text):
                    name = _clean_person(lines[index - 1].text)  # assinatura: nome acima do rótulo
                if name and not rest.strip() and index and c.has_academic_prefix(lines[index - 1].text) and not c.looks_like_person_name(name):
                    name = _clean_person(lines[index - 1].text)
                if re.match(r"^\s*orientador[a]?\s*[–—-]\s*\S", line.text, re.IGNORECASE) and index and c.has_academic_prefix(lines[index - 1].text):
                    name = _clean_person(lines[index - 1].text)  # "Prof. Dr. X" / "Orientador – Departamento"
                found.append((3 if match else 2, name, page, "rotulo" if match else "rotulo_professor"))
        for group in structure.front[page]:
            text = group.text
            inline = re.search(r"\bsob\s+(?:a\s+)?orienta[cç][aã]o\s+(?:d[oa]s?\s+)?(.+)$", text, re.IGNORECASE)
            if inline:
                name = re.split(r"\.\s", _clean_person(inline.group(1)))[0].strip(" .")
                found.append((3, name, page, "sob_orientacao"))
            if group.role == "nomes":
                for line in group.lines:
                    if line_role(line.text) == "titulado" and structure.page_roles.get(page) in {"artigo", "resumo"}:
                        found.append((1, _clean_person(line.text), page, "titulado_junto_aos_autores"))
    for index, line in enumerate(structure.ficha):
        match = ADVISOR_LABEL.match(line.text)
        if match and match.group(1).strip():
            found.append((0, _clean_person(match.group(1)), line.page, "ficha"))
    return [(priority, name, page, rule) for priority, name, page, rule in found if name and c.looks_like_person_name(name)]


def coadvisor(structure: Structure) -> str:
    """Nome do coorientador, guardado só como evidência (o cadastro não tem esse campo)."""
    for page in sorted(structure.front):
        lines = [line for group in structure.front[page] for line in group.lines]
        for index, line in enumerate(lines):
            match = COADVISOR_LABEL.match(line.text)
            if match:
                rest = match.group(1) or (lines[index + 1].text if index + 1 < len(lines) else "")
                name = _clean_person(rest)
                if c.looks_like_person_name(name):
                    return name_case(name)
    return ""


def extract_advisor(structure: Structure) -> Candidate:
    """Orientador pela evidência mais forte; nomes diferentes no mesmo nível são conflito."""
    found = _advisor_candidates(structure)
    if not found:
        labeled = any(ADVISOR_LABEL.match(line.text) for group in structure.groups() for line in group.lines)
        return Candidate("", 0, "Orientador não localizado", present=labeled, rule="rotulo_sem_nome" if labeled else "")
    top = max(priority for priority, *_ in found)
    best = [item for item in found if item[0] == top]
    names = {plain(name) for _priority, name, _page, _rule in best}
    priority, name, page, rule = best[0]
    extra = []
    co = coadvisor(structure)
    if co:
        extra.append(("coorientador", co))
    if len(names) > 1:
        return Candidate("", .4, "Orientadores diferentes no mesmo nível de evidência", page=page, rule="conflito", present=True,
                         extra=tuple(extra + [("valor_sugerido", name_case(name))]))
    others = {plain(other) for _p, other, _pg, _r in found} - names
    confidence = {3: .95, 2: .9, 1: .87, 0: .88}[priority]
    evidence = {"rotulo": "Rótulo Orientador(a)", "sob_orientacao": "Texto de apresentação: \"sob orientação de\"",
                "rotulo_professor": "Rótulo Professor(a) na folha de rosto", "titulado_junto_aos_autores": "Docente titulado junto aos autores (sem rótulo)",
                "ficha": "Ficha catalográfica"}[rule]
    if others:
        evidence += "; outra grafia em evidência mais fraca foi ignorada"
    return Candidate(name_case(name), confidence, evidence, page=page, rule=rule, present=True, extra=tuple(extra))


def _people_in_group(group: Group) -> list[str]:
    names = []
    for line, role in zip(group.lines, group.roles):
        if role != "nome":
            continue
        for person in c.split_people(line.text):
            person = _clean_person(person)
            if c.looks_like_person_name(person):
                names.append(person)
    return names


def extract_authors(structure: Structure, advisor: str = "", title_group_pages=None) -> Candidate:
    """Autores por rótulo, repetição entre páginas ou bloco junto ao título.

    Nunca aceita como autor um nome já identificado como orientador ou docente
    titulado; esse caso é conflito e vai para revisão.
    """
    advisor_key = plain(advisor)
    teachers = set()
    for group in structure.groups():
        for line, role in zip(group.lines, group.roles):
            if role == "titulado":
                teachers.add(plain(_clean_person(line.text)))
    for group in structure.groups():
        for index, line in enumerate(group.lines):
            match = AUTHOR_LABEL.match(line.text)
            if not match:
                continue
            following = []
            for other, role in zip(group.lines[index + 1:], group.roles[index + 1:]):
                if role != "nome":
                    break
                following.append(other.text)
            rest = match.group(1) or " ; ".join(following)
            names = [_clean_person(name) for name in c.split_people(rest)]
            names = [name_case(name) for name in names if c.looks_like_person_name(name)]
            if names and advisor_key and any(plain(name) == advisor_key for name in names):
                return Candidate([], .3, "Um nome foi identificado como autor e orientador; revisão necessária", page=line.page,
                                 rule="conflito", present=True)
            if names:
                return Candidate(names, .96, "Rótulo Autor(es)", page=line.page, rule="rotulo", present=True)
    pages_by_name = defaultdict(set)
    first_seen = {}
    groups_by_page = defaultdict(list)
    for page, groups in structure.front.items():
        for position, group in enumerate(groups):
            if group.role != "nomes":
                continue
            people = _people_in_group(group)
            groups_by_page[page].append((position, group, people))
            for person in people:
                key = plain(person)
                pages_by_name[key].add(page)
                first_seen.setdefault(key, (page, group.lines[0].y0, person))
    excluded = {advisor_key} | teachers
    if not pages_by_name:
        return Candidate([], 0, "Autores não localizados")
    repeated = [key for key, pages in pages_by_name.items() if len(pages) > 1 and key not in excluded]
    if repeated:
        ordered = sorted(repeated, key=lambda key: first_seen[key][:2])
        names = [name_case(first_seen[key][2]) for key in ordered][:8]
        return Candidate(names, .93, "Nomes repetidos na capa e na folha de rosto/aprovação", page=first_seen[ordered[0]][0],
                         rule="repetido", present=True)
    # Sem repetição: só um bloco de nomes junto ao título de uma capa/artigo.
    for page in sorted(groups_by_page):
        roles = [group.role for group in structure.front[page]]
        for position, group, people in groups_by_page[page]:
            neighbours = roles[max(0, position - 1):position] + roles[position + 1:position + 2]
            people = [person for person in people if plain(person) not in excluded]
            if not people or "titulo" not in neighbours and "rotulo_titulo" not in neighbours:
                continue
            article = structure.page_roles.get(page) in {"artigo", "resumo"} and roles[max(0, position - 1):position] == ["titulo"]
            cover = structure.page_roles.get(page) in {"capa", "rosto"} and len(groups_by_page[page]) == 1
            if article or cover:
                confidence = .9 if article else .88
                rule = "abaixo_do_titulo_artigo" if article else "bloco_de_nomes_da_capa"
                return Candidate([name_case(person) for person in people][:8], confidence, "Bloco de nomes junto ao título", page=page,
                                 rule=rule, present=True)
    one = [name_case(first_seen[key][2]) for key in pages_by_name if key not in excluded]
    return Candidate(one, .55 if one else 0, "Nome sem confirmação suficiente", rule="sem_confirmacao", present=bool(one))


def article_extra_lines(structure: Structure) -> list[PageBlock]:
    """Linhas de uma página de artigo fora do resumo/abstract e antes do corpo
    (ex.: natureza do trabalho e local/data depois das palavras-chave)."""
    result = []
    for page, role in structure.page_roles.items():
        if role != "artigo":
            continue
        inside = False
        for block in (b for b in structure.blocks if b.page == page):
            kind = c.heading_kind(block.text) or c.inline_heading(block.text)[0]
            if kind in {"introducao", "referencias"}:
                break
            if kind in {"resumo", "abstract"}:
                inside = True
                continue
            if inside and c.KEYWORD_LABEL.match(block.text):
                inside = False
                continue
            if not inside and block not in {line for g in structure.front.get(page, []) for line in g.lines}:
                result.append(block)
    return result


# --------------------------------------------------------------------- ano
def extract_year(structure: Structure) -> Candidate:
    """Ano pelas linhas de local e data da capa; anos de capa diferentes são conflito.

    Anos soltos no texto não são usados: podem ser de referências ou legislação.
    """
    by_role = defaultdict(Counter)
    places = defaultdict(list)
    for page, groups in structure.front.items():
        role = structure.page_roles.get(page)
        lines = [line for group in groups for line in group.lines]
        for index, line in enumerate(lines):
            year, kind = c.parse_place_date(line.text)
            if not year or not c.plausible(year):
                continue
            if kind == "ano":
                previous = lines[index - 1] if index else None
                near_place = previous is not None and (c.looks_like_place(previous.text) or line_role(previous.text) == "local") \
                    and line.y0 - previous.y1 < 3 * max(line.font_size, 1)
                if not (line.rel_y >= .55 or near_place):
                    continue
            weight = "aprovacao" if role == "aprovacao" else "frente"
            by_role[weight][year] += 1
            places[year].append(page)
    for line in article_extra_lines(structure):
        year, kind = c.parse_place_date(line.text)
        if year and kind != "ano" and c.plausible(year):
            by_role["frente"][year] += 1
            places[year].append(line.page)
    front = by_role["frente"]
    if len(front) > 1:
        return Candidate("", .3, "Anos de capa conflitantes", rule="conflito", present=True,
                         extra=(("anos_encontrados", ", ".join(sorted(front))),))
    if front:
        year, count = front.most_common(1)[0]
        approval = set(by_role["aprovacao"]) - {year}
        confidence = .96 if count >= 2 else .92
        evidence = "Linha de local/data na capa" + (" e na folha de rosto" if count >= 2 else "")
        if approval:
            confidence = min(confidence, .8)
            evidence += "; ano diferente na folha de aprovação"
        return Candidate(year, confidence, evidence, page=min(places[year]), rule="local_data", present=True)
    approval = by_role["aprovacao"]
    if len(approval) == 1:
        year = next(iter(approval))
        return Candidate(year, .88, "Data da folha de aprovação", page=min(places[year]), rule="aprovacao", present=True)
    if len(approval) > 1:
        return Candidate("", .3, "Anos conflitantes na folha de aprovação", rule="conflito", present=True)
    return Candidate("", 0, "Ano não localizado nas páginas iniciais")


# ------------------------------------------------------------------- curso
COURSE_PATTERNS = (
    (r"curso\s+superior\s+de\s+tecnologia\s+em\s+(.+)", .92),
    (r"\bcurso\s+(?:superior\s+)?de\s+(?:tecnologia\s+em\s+)?(.+)", .9),
    (r"^tecnologia\s+em\s+(.+)", .9),
    (r"tecn[oó]log[oa](?:\(a\))?\s+em\s+(.+)", .88),
)
COURSE_CUT = re.compile(r"[.,;:(]|\s+[–—-]\s+|\s+(?:da|na|pela|pelo)\s+(?:faculdade|fatec|universidade)\b|\s+sob\b|\s+como\b|"
                        r"\s+departamento\b|\s+fatec\b|\s+faculdade\b|\s+campus\b|\s+e\s+(?:a|o)\s+|\s+orienta|\s+prof(?:essor|essora|a)?\b", re.IGNORECASE)


def _course_value(text):
    """(curso, confiança) reconhecidos em uma linha, sem instituição nem números."""
    for pattern, confidence in COURSE_PATTERNS:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            value = COURSE_CUT.split(match.group(1))[0].strip(" .-–")
            words = value.split()
            if 1 <= len(words) <= 9 and not c.is_institution_line(value) and not re.search(r"\d", value):
                return display_case(value), confidence
    return "", 0


def extract_course(structure: Structure, explicit_label: str = "") -> Candidate:
    """Curso declarado no documento. Serve de evidência: prevalece o escolhido pelo operador."""
    if explicit_label and re.search(r"[A-Za-zÀ-ÿ]{2,}", explicit_label) and not c.looks_like_institution(explicit_label):
        return Candidate(display_case(explicit_label), .94, "Rótulo Curso", rule="rotulo", present=True)
    found = []
    for group in structure.groups("curso", "instituicao"):
        value, confidence = _course_value(group.text)
        if value:
            found.append((value, confidence, group.page, "cabecalho"))
    for group in structure.groups("natureza"):
        value, confidence = _course_value(group.text)
        if value:
            found.append((value, .88, group.page, "texto_de_apresentacao"))
    if not found:
        return Candidate("", 0, "Curso não declarado nas páginas iniciais")
    # "Escritório"/"Escritórios": variação de plural não é outro curso.
    values = {" ".join(word.rstrip("s") for word in plain(value).split()) for value, *_ in found}
    value, confidence, page, rule = found[0]
    if len(values) == 1 and len(found) > 1:
        confidence = .95
    elif len(values) > 1:
        confidence = min(confidence, .8)
        return Candidate(value, confidence, "Grafias diferentes do curso no documento", page=page, rule="divergente", present=True,
                         extra=(("variantes", "; ".join(sorted({v for v, *_ in found}))),))
    return Candidate(value, confidence, "Curso declarado na capa/folha de rosto", page=page, rule=rule, present=True)


# ------------------------------------------------------------ tipo documental
DOC_TYPES = (
    ("TCC", r"^(?:trabalho\s+de\s+conclus[aã]o\s+d[eo]\s+curso|trabalho\s+de\s+gradua[cç][aã]o|trabalho\s+final\s+de\s+gradua)"),
    ("Monografia", r"^monografia\b"),
    ("Artigo", r"^artigo\s+(?:apresentad|cient)"),
    ("Relatório", r"^relat[oó]rio\s+(?:t[eé]cnico|final|apresentad|de\s+est)"),
    ("Manual", r"^manual\b.{0,80}\bapresentad"),
    ("Projeto", r"^projeto\s+(?:apresentad|de\s+pesquisa|de\s+gradua)"),
    ("TCC", r"^(?:trabalho|projeto)\s+(?:apresentad|submetid).{0,200}(?:requisito|exig[eê]ncia|obten[cç][aã]o|conclus[aã]o)"),
)
JOURNAL = re.compile(r"\bv\.\s*\d+.{0,20}\bn\.\s*\d+|\brevista\b|\bp\.\s*\d+\s*-\s*\d+", re.IGNORECASE)


def extract_document_type(structure: Structure, explicit_label: str = "") -> Candidate:
    """Tipo declarado na natureza do trabalho ou no cabeçalho de periódico."""
    if explicit_label:
        return Candidate(display_case(explicit_label), .95, "Rótulo Tipo documental", rule="rotulo", present=True)
    groups = [group for group in structure.groups() if group.role == "natureza"]
    texts = [(normalize_spaces(group.text), group.page) for group in groups]
    texts += [(normalize_spaces(line.text), line.page) for line in article_extra_lines(structure)]
    for text, page in texts:
        for kind, pattern in DOC_TYPES:
            if re.search(pattern, text, re.IGNORECASE):
                return Candidate(kind, .92, "Natureza declarada: " + text[:120], page=page, rule="natureza", present=True)
    first_page = [block for block in structure.raw if block.page == min((b.page for b in structure.raw), default=0)]
    if any(JOURNAL.search(block.text) for block in first_page if block.rel_y < .1 or block.rel_y > .88):
        return Candidate("Artigo", .9, "Cabeçalho/rodapé de periódico na primeira página", rule="periodico", present=True)
    return Candidate("", 0, "Tipo documental não declarado")


# ------------------------------------------------------- resumo e palavras-chave
STOP_KINDS = {"abstract", "sumario", "introducao", "referencias", "agradecimentos"}


def _find_resumo(blocks: list[PageBlock]):
    for index, block in enumerate(blocks):
        if c.heading_kind(block.text) == "resumo":
            return index, ""
        kind, rest = c.inline_heading(block.text)
        if kind == "resumo":
            return index, rest
    return None, ""


def extract_abstract(structure: Structure, max_chars=6000) -> Candidate:
    """Texto da seção RESUMO até o próximo marco reconhecido.

    Sem fim identificado, muito curto, muito longo ou em outro idioma, o texto
    segue apenas como sugestão.
    """
    blocks = [block for block in structure.blocks if structure.page_roles.get(block.page) != "sumario"]
    index, inline = _find_resumo(blocks)
    if index is None:
        return Candidate("", 0, "Seção RESUMO não localizada")
    heading = blocks[index]
    paragraphs, current = [], [inline] if inline else []
    ended_by = ""
    previous = heading
    for block in blocks[index + 1:]:
        text = block.text
        if c.KEYWORD_LABEL.match(text):
            ended_by = "palavras-chave"; break
        kind = c.heading_kind(text) or c.inline_heading(text)[0]
        if kind in STOP_KINDS or kind == "resumo":
            ended_by = kind; break
        if block.page != previous.page and block.page - previous.page > 1:
            ended_by = "pagina"; break
        if block.page != previous.page and len(text.split()) <= 4 and (text.isupper() or block.bold):
            ended_by = "titulo_de_secao"; break
        if re.fullmatch(r"\d{1,4}", text):
            continue
        gap = block.y0 - previous.y1 if block.page == previous.page else 0
        if current and gap > 1.4 * max(block.font_size, 1):
            paragraphs.append(join_lines(current)); current = []
        current.append(text)
        previous = block
        if sum(len(p) for p in paragraphs) + sum(len(t) for t in current) > max_chars:
            ended_by = "limite"; break
    if current:
        paragraphs.append(join_lines(current))
    value = "\n".join(paragraph for paragraph in paragraphs if paragraph).strip()
    if not value:
        return Candidate("", .2, "Cabeçalho RESUMO sem texto", page=heading.page, rule="vazio", present=True)
    if c.language(value) == "en":
        return Candidate("", .2, "Texto após RESUMO está em inglês; não é o resumo em português", page=heading.page, rule="idioma", present=True)
    if len(value) < 80:
        return Candidate(value, .5, "Resumo muito curto", page=heading.page, rule="curto", present=True)
    if not ended_by:
        return Candidate(value[:max_chars], .7, "Fim do resumo não identificado (pode estar incompleto)", page=heading.page,
                         rule="sem_fim", present=True)
    if ended_by == "limite":
        return Candidate(value[:max_chars], .6, "Resumo excede o limite; possível contaminação", page=heading.page, rule="limite", present=True)
    confidence = .95 if ended_by in {"palavras-chave", "abstract", "introducao", "sumario", "titulo_de_secao"} else .88
    return Candidate(value, confidence, f"Seção RESUMO até {ended_by}", page=heading.page, rule="secao", present=True)


def _clean_keywords(parts) -> list[str]:
    """Remove numeração, pontuação das pontas e repetições, mantendo grafia e ordem."""
    items, seen = [], set()
    for part in parts:
        item = normalize_spaces(part).strip(" .;,:-–|/")
        item = re.sub(r"^\d+\s*[.)-]\s*", "", item)
        if not item or re.fullmatch(r"\d+", item):
            continue
        key = plain(item)
        if key in seen:
            continue
        seen.add(key)
        items.append(item)
    return items


def _split_keywords(lines: list[str]) -> tuple[list[str], str]:
    """Separa a lista como o autor a escreveu. Retorna (termos, dúvida).

    Um separador só é usado quando o contexto o confirma: expressões compostas
    (com espaço, hífen ou barra interna) ficam inteiras. Com dúvida, o valor
    segue para conferência humana em vez de ser aceito.
    """
    value = join_lines(lines).strip(" .;")
    inner_period = re.search(r"\.\s+\S", value)
    for separator in (";", "•", "·", " | "):
        if separator in value:
            return _clean_keywords(value.split(separator)), ""
    if "," in value:
        if inner_period and not re.search(r"^\d+\.\s", value):
            return _clean_keywords(re.split(r"\.\s+", value)), "vírgulas e pontos na mesma lista"
        return _clean_keywords(value.split(",")), ""
    for separator in (" - ", " – "):
        if separator in value:
            return _clean_keywords(value.split(separator)), ""
    if inner_period:
        return _clean_keywords(re.split(r"\.\s+|\.$", value)), ""
    if value.count(" / ") >= 2:
        return _clean_keywords(value.split(" / ")), ""
    if len(lines) > 1:
        def complete(line):
            words = line.split()
            return 1 <= len(words) <= 4 and line[:1].isupper() and normalize_search(words[-1]) not in CONNECTOR_END and not line.endswith("-")
        if len(lines) >= 3 and all(complete(line) for line in lines):
            return _clean_keywords(lines), ""
        return _clean_keywords([value]), "lista em mais de uma linha sem separador"
    return _clean_keywords([value]), ""


def _open_list(line: str) -> bool:
    """A linha termina no meio da lista (separador, hífen ou conectivo)."""
    line = line.rstrip()
    return line.endswith((";", ",", "-", "|", "/")) or bool(line.split()) and normalize_search(line.split()[-1]) in CONNECTOR_END


def extract_keywords(structure: Structure) -> Candidate:
    """Lista após o rótulo, com prioridade para o português; nunca mistura idiomas.

    Para na próxima seção, na troca de página ou num espaço vertical maior. Lista aberta
    ou de separação duvidosa vira sugestão (regra "incompleto").
    """
    blocks = [block for block in structure.blocks if structure.page_roles.get(block.page) not in {"sumario", "texto"}]
    found = {}
    for index, block in enumerate(blocks):
        match = c.KEYWORD_LABEL.match(block.text)
        if not match:
            continue
        language = "en" if plain(match.group("label")).startswith("key") else "pt"
        if language in found:
            continue
        lines = [match.group("rest")] if match.group("rest").strip() else []
        previous, doubt = block, ""
        for following in blocks[index + 1:index + 9]:
            if following.page != previous.page or following.y0 - previous.y1 > 1.5 * max(following.font_size, 1):
                break
            if c.KEYWORD_LABEL.match(following.text) or c.heading_kind(following.text) or c.inline_heading(following.text)[0]:
                break
            continues = bool(lines) and _open_list(lines[-1])
            if not continues and (line_role(following.text) not in {"texto", "nome"} or len(following.text.split()) > 14):
                # Uma linha com cara de curso ou instituição pode ser parte da lista.
                if lines and line_role(following.text) in {"curso", "instituicao"}:
                    doubt = "a lista pode continuar na linha seguinte"
                break
            lines.append(following.text)
            previous = following
        if lines and _open_list(lines[-1]):
            doubt = "a lista termina em separador e pode estar incompleta"
        items, split_doubt = _split_keywords(lines)
        found[language] = (items, block.page, split_doubt or doubt)
    chosen = "pt" if "pt" in found and found["pt"][0] else "en" if "en" in found and found["en"][0] else ""
    if not chosen:
        return Candidate([], .2 if found else 0, "Rótulo sem palavras" if found else "Palavras-chave não localizadas", present=bool(found))
    items, page, doubt = found[chosen]
    if len(items) > 15 or any(len(item.split()) > 10 or len(item) > 100 for item in items):
        return Candidate(items[:15], .5, "Palavras-chave muito longas: possível contaminação", page=page, rule="contaminado", present=True)
    if doubt:
        return Candidate(items, .6, "Palavras-chave possivelmente incompletas: " + doubt, page=page, rule="incompleto", present=True)
    confidence = .95 if chosen == "pt" else .86
    evidence = "Rótulo Palavras-chave" if chosen == "pt" else "Somente Keywords (inglês) no documento"
    return Candidate(items, confidence, evidence, page=page, rule="rotulo_" + chosen, present=True)
