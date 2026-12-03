"""Reconhecimento do tipo de uma linha (sem contexto de página).

Os critérios usam forma (capitalização, tamanho, separadores) e vocabulário
acadêmico genérico. Não há lista de nomes próprios nem valores das amostras.
"""
from __future__ import annotations

import re
from datetime import date

from src.models.tcc import MIN_PLAUSIBLE_YEAR
from src.services.metadata.text import CONNECTORS, normalize_search, normalize_spaces, plain

INSTITUTION_WORDS = ("fatec", "faculdade", "centro paula souza", "centro estadual", "paula souza", "governo do estado",
                     "departamento", "coordenadoria", "campus", "secretaria de", "educacao tecnologica", "universidade",
                     "instituto federal", "escola tecnica", "ceeteps")
INSTITUTION_START = ("faculdade", "fatec", "centro estadual", "centro paula", "universidade", "instituto", "departamento",
                     "coordenadoria", "governo", "secretaria", "escola", "ceeteps", "campus")
ACADEMIC_PREFIX = r"(?:prof(?:essor|essora|a|ª|º|°)?|dr|dra|doutor|doutora|me|ma|msc|ms|mestre|mestra|esp|especialista|eng|engº)"
# Aceita a terminação feminina/ordinal: "Prof.ª Dr.ª", "Drª.", "Prof.a" (minúsculo, para não consumir inicial de nome).
ACADEMIC_PREFIX_RE = re.compile(rf"^(?:{ACADEMIC_PREFIX}(?:\.?[ªº°]|\.(?-i:a)(?=[\s.]))?(?:\.\s*|\s+))+", re.IGNORECASE)
MONTHS = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro",
          "dezembro", "jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")
STATES = {"ac", "al", "ap", "am", "ba", "ce", "df", "es", "go", "ma", "mt", "ms", "mg", "pa", "pb", "pr", "pe", "pi", "rj",
          "rn", "rs", "ro", "rr", "sc", "sp", "se", "to"}
COMMON_CITIES = {"sao paulo", "sorocaba", "jundiai", "americana", "campinas", "itapetininga", "tatui", "itu", "bauru",
                 "franca", "maua", "cotia", "carapicuiba", "santos", "botucatu", "barueri", "osasco"}
# Vocabulário típico de títulos/seções que não forma nomes de pessoas.
NOT_NAME_WORDS = {
    "sistema", "sistemas", "system", "gestao", "desenvolvimento", "analise", "projeto", "projetos", "tecnologia",
    "tecnologias", "aplicativo", "software", "automacao", "dispositivo", "controle", "plataforma", "estudo", "proposta",
    "uso", "impacto", "impactos", "realidade", "virtual", "digital", "web", "app", "aplicacao", "solucao", "implantacao",
    "roteiro", "processo", "processos", "qualidade", "seguranca", "rede", "redes", "dados", "banco", "ensaio", "maquinas",
    "ferramenta", "ferramentas", "modelo", "avaliacao", "pesquisa", "metodo", "empresa", "empresas", "servico", "servicos",
    "curso", "trabalho", "faculdade", "universidade", "centro", "escola", "instituto", "departamento", "resumo",
    "abstract", "sumario", "introducao", "conclusao", "referencias", "agradecimentos", "dedicatoria", "palavras", "chave",
    "keywords", "capitulo", "figura", "tabela", "anexo", "apendice", "banca", "examinadora", "examinador", "orientador",
    "orientadora", "orientacao", "professor", "professora", "coordenador", "coordenadora", "aprovado", "aprovacao", "sao",
    "cidade", "estado", "para", "com", "uma", "um", "sobre", "entre", "pela", "pelo", "como", "industrial", "empresarial",
    "graduacao", "tecnologo", "titulo", "autor", "autores", "autora", "data", "nome", "semestre", "ano", "versao",
    "manual", "relatorio", "monografia", "artigo", "home", "office", "shop", "the", "of", "and", "in", "for", "on",
}
NOT_NAME_SUFFIX = ("cao", "coes", "dade", "dades", "mento", "mentos", "encia", "encias", "ancia", "agem", "ismo", "logia",
                   "grafia", "tica", "ticas", "tico", "ticos", "avel", "ivel", "oes")
NAME_SUFFIX_EXCEPTIONS = {"conceicao", "assuncao", "ascencao", "encarnacao", "purificacao", "piedade", "trindade", "sarmento",
                          "nascimento", "sacramento", "camoes", "soledade", "caridade", "simoes", "guimaraes", "magalhaes",
                          "goncalves"}


def _words(value: str) -> list[str]:
    return normalize_spaces(value).split()


def looks_like_institution(value: str) -> bool:
    text = normalize_search(value)
    return any(word in text for word in INSTITUTION_WORDS)


def is_institution_line(value: str) -> bool:
    text = normalize_search(value).strip(" -–“”\"")
    if re.search(r"https?:|www\.|@|`|\.br\b|\.com\b", text):
        return False  # endereço, e-mail ou código não é cabeçalho institucional
    if len(text.split()) > 14:
        return False
    if text.startswith(INSTITUTION_START):
        return True
    # Contém "Fatec"/"Faculdade" no meio: só vale como cabeçalho (palavras capitalizadas).
    words = [word for word in normalize_spaces(value).split() if word.casefold() not in CONNECTORS and word[:1].isalpha()]
    capitalized = sum(word[:1].isupper() for word in words)
    return len(text.split()) <= 8 and looks_like_institution(text) and words and capitalized / len(words) >= .75


def strip_academic_prefix(value: str) -> str:
    value = normalize_spaces(value).strip(" ,;:-–")
    previous = None
    while previous != value:
        previous = value
        value = ACADEMIC_PREFIX_RE.sub("", value).strip(" ,;:-–")
    return value


def has_academic_prefix(value: str) -> bool:
    return bool(ACADEMIC_PREFIX_RE.match(normalize_spaces(value)))


def _name_word_ok(word: str) -> bool:
    core = word.strip(".,;:()\"“”")
    if not core:
        return False
    if re.fullmatch(r"[A-ZÀ-Ý]\.", word.strip(",;")):  # inicial abreviada: "N."
        return True
    if not re.fullmatch(r"[A-Za-zÀ-ÿ’'\-]+", core) or not core[0].isupper():
        return False
    simple = plain(core)
    if simple in NOT_NAME_WORDS:
        return False
    if simple.endswith(NOT_NAME_SUFFIX) and simple not in NAME_SUFFIX_EXCEPTIONS and len(simple) > 5:
        return False
    return True


def looks_like_person_name(value: str) -> bool:
    value = normalize_spaces(value).strip(" ,;:-")
    if not value or len(value) > 80 or any(char.isdigit() for char in value):
        return False
    if looks_like_institution(value) or looks_like_city_year(value) or has_academic_prefix(value):
        return False
    words = value.split()
    if not 2 <= len(words) <= 8:
        return False
    if words[0].casefold() in CONNECTORS or words[-1].casefold() in CONNECTORS:
        return False  # "URSO UPERIOR DE": nome não começa nem termina em conectivo
    meaningful = [word for word in words if word.casefold() not in CONNECTORS]
    if len(meaningful) < 2 or not all(_name_word_ok(word) for word in meaningful):
        return False
    lowered_connectors = [word for word in words if word.casefold() in CONNECTORS]
    if any(word.casefold() not in CONNECTORS and word.islower() for word in words):
        return False
    # Pelo menos duas palavras "cheias" (não só iniciais).
    return sum(len(word.strip(".")) >= 2 for word in meaningful) >= 2 and len(lowered_connectors) <= 4


def split_people(value: str) -> list[str]:
    """Separa nomes de uma linha ("A; B", "A, B", "A e B")."""
    value = re.sub(r"\((?:co-?autor[a]?|autor[a]?|orientador[a]?)\)", "", value, flags=re.IGNORECASE)
    parts = re.split(r";|,(?=\s*[A-ZÀ-Ý])|\s+e\s+(?=[A-ZÀ-Ý])|\s+&\s+", value)
    return [normalize_spaces(part).strip(" ,;:.") for part in parts if normalize_spaces(part).strip(" ,;:.")]


YEAR = r"((?:19|20)\d{2})"


def plausible(year: str) -> bool:
    return year.isdigit() and MIN_PLAUSIBLE_YEAR <= int(year) <= date.today().year + 1


def _place_ok(original: str) -> bool:
    """Parte de lugar: até 4 palavras iniciadas por maiúscula (cidade), UF opcional."""
    original = normalize_spaces(original).strip(" ,.-–/")
    if not original:
        return False
    words = [word for word in re.split(r"[\s/,\-–]+", original) if word]
    if not 1 <= len(words) <= 5:
        return False
    for word in words:
        lower = normalize_search(word)
        if lower in {"de", "do", "da", "dos", "das"} or lower in STATES:
            continue
        if not word[:1].isupper() or not re.fullmatch(r"[A-Za-zÀ-ÿ'’\.]+", word):
            return False
    return True


def parse_place_date(value: str):
    """Ano de linhas de local/data da capa. Retorna (ano, forma) ou (None, "")."""
    original = normalize_spaces(value).strip(" .")
    text = normalize_search(original).strip(" .")
    if not text or len(text) > 70:
        return None, ""
    match = re.fullmatch(YEAR, text)
    if match:
        return match.group(1), "ano"
    match = re.fullmatch(r"(?:ano|ano de publicacao|publicacao|data)\s*[:\-]\s*" + YEAR, text)
    if match:
        return match.group(1), "rotulo"
    semester = r"(?:[12]\s*[º°o]?\.?\s*)?semestre\s*(?:/|de|-|–)?\s*" + YEAR
    month = r"(?:" + "|".join(MONTHS) + r")\.?\s*(?:/|-|–|de)?\s*" + YEAR
    date_part = r"(?:(?:\d{1,2}|_+)\s+de\s+)?(?:(?:" + "|".join(MONTHS) + r"|_+)\.?\s*(?:/|-|–|de)\s*)?" + YEAR
    for pattern, kind in ((semester, "semestre"), (month, "mes")):
        match = re.fullmatch(pattern, text)
        if match:
            return match.group(1), kind
    # "Cotia, 2026", "São Paulo, novembro de 2026", "Cotia/SP 2º Semestre/2018"
    match = re.fullmatch(r"(.+?)\s*[,/\-–]\s*(?:[a-z]{2}\s*[,/\-–]?\s*)?(" + semester + "|" + date_part + r")", text)
    if match:
        place = original[:len(match.group(1))]
        year = re.search(YEAR + r"$", match.group(2))
        if year and _place_ok(place):
            return year.group(1), "local"
    return None, ""


def looks_like_place(value: str) -> bool:
    text = normalize_search(value)
    if text in COMMON_CITIES:
        return True
    if not re.search(r"[,/\-–]\s*[a-z]{2}$", text):
        return False
    return _place_ok(value)


def looks_like_city_year(value: str) -> bool:
    year, _kind = parse_place_date(value)
    return bool(year) or normalize_search(value).strip(" ,.-") in COMMON_CITIES or looks_like_place(value)


def looks_like_course(value: str) -> bool:
    text = normalize_search(value)
    return "curso superior" in text or text.startswith(("curso de ", "tecnologia em ")) or any(name in text for name in (
        "analise e desenvolvimento de sistemas", "desenvolvimento de software multiplataforma",
        "gestao empresarial", "eletronica industrial", "automacao industrial",
    ))


NATURE_START = re.compile(
    r"^(?:trabalho\s+de\s+conclus[aã]o|trabalho\s+de\s+gradua[cç][aã]o|trabalho\s+final|trabalho\s+(?:apresentad|submetid)|"
    r"monografia|projeto\s+(?:apresentad|de\s+pesquisa|de\s+gradua)|relat[oó]rio\s+(?:t[eé]cnico|final|apresentad|de\s+est)|"
    r"artigo\s+(?:apresentad|cient)|manual\s+.{0,60}apresentad|disserta[cç][aã]o|tese\s+apresentad)", re.IGNORECASE)
NATURE_TERMS = ("requisito parcial", "obtencao do titulo", "obtencao do grau", "obtencao do diploma", "como exigencia",
                "como requisito", "apresentado a faculdade", "apresentada a faculdade", "apresentado ao", "apresentada ao")


def is_nature_line(value: str) -> bool:
    text = normalize_search(value)
    return bool(NATURE_START.match(normalize_spaces(value))) or any(term in text for term in NATURE_TERMS)


def looks_like_title(value: str) -> bool:
    text = normalize_spaces(value)
    plain_text = normalize_search(text)
    words = text.split()
    if not 2 <= len(words) <= 40 or not 6 <= len(text) <= 320:
        return False
    if is_institution_line(text) or looks_like_city_year(text) or looks_like_course(text) or is_nature_line(text):
        return False
    if len(words) <= 6 and looks_like_person_name(text):
        return False
    if any(term in plain_text for term in ("orientador", "orientacao", "banca examinadora", "direitos reservados",
                                           "palavras-chave", "ficha catalografica")):
        return False
    return True


HEADING_ALIASES = {
    "resumo": ("resumo", "r e s u m o"),
    "abstract": ("abstract", "a b s t r a c t", "resumen"),
    "sumario": ("sumario", "indice", "lista de figuras", "lista de tabelas", "lista de ilustracoes", "lista de abreviaturas"),
    "agradecimentos": ("agradecimentos", "agradecimento", "dedicatoria", "epigrafe"),
    "introducao": ("introducao",),
    "referencias": ("referencias", "referencias bibliograficas", "bibliografia"),
}
KEYWORD_LABEL = re.compile(
    r"^\s*(?P<label>palavras?[\s\-‐–]*chaves?|termos?[\s\-‐–]*chaves?|descritores|key[\s\-]*words?)\s*(?:[:.\-–—]\s*|\s+(?=\S)|$)(?P<rest>.*)$",
    re.IGNORECASE)


def heading_kind(value: str) -> str:
    """Tipo de título de seção ("resumo", "abstract"...) ou "" se a linha não é um."""
    text = normalize_search(value).strip(" :.-–")
    text = re.sub(r"^(?:cap[ií]tulo\s+)?\d+(?:\.\d+)*\s*[.\-–)]?\s*", "", text)  # "1 INTRODUÇÃO", "1. Introdução"
    if re.search(r"\.{4,}|…{2,}", value) or re.search(r"\s\d{1,3}$", text):
        return ""  # entrada de sumário
    for kind, aliases in HEADING_ALIASES.items():
        if text in aliases:
            return kind
    return ""


def inline_heading(value: str):
    """"Resumo. Este trabalho..." ou "ABSTRACT: This paper..." -> (tipo, resto)."""
    match = re.match(r"^\s*(resumo|r\s?e\s?s\s?u\s?m\s?o|abstract|resumen)\s*[:.\-–—]\s*(\S.*)$", normalize_spaces(value), re.IGNORECASE)
    if not match:
        return "", ""
    kind = "resumo" if normalize_search(match.group(1)).replace(" ", "") == "resumo" else "abstract"
    return kind, match.group(2)


PT_WORDS = {"de", "que", "o", "a", "os", "as", "para", "com", "uma", "um", "nao", "em", "do", "da", "dos", "das", "se", "por",
            "foi", "sao", "este", "esta", "como", "mais", "trabalho"}
EN_WORDS = {"the", "and", "of", "to", "is", "in", "this", "that", "with", "for", "are", "was", "by", "an", "be", "which", "it"}


def language(value: str) -> str:
    words = plain(value).split()
    pt = sum(word in PT_WORDS for word in words)
    en = sum(word in EN_WORDS for word in words)
    if not words or pt == en:
        return ""
    return "pt" if pt > en else "en"
