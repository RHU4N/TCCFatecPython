"""Normalização de texto extraído de PDF/DOCX."""
from __future__ import annotations

import re
import unicodedata

LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st",
             "­": "", "​": "", "﻿": ""}
# Palavras de uma letra válidas em português (não são restos de versalete).
SINGLE_LETTER_WORDS = {"A", "E", "O", "À", "É", "Á", "Ó", "Y", "I"}
CONNECTORS = {"de", "da", "do", "das", "dos", "e", "d'", "d’", "del", "di", "du", "van", "von"}


def normalize_spaces(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def strip_accents(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", value or "") if unicodedata.category(c) != "Mn")


def normalize_search(value: str) -> str:
    return normalize_spaces(strip_accents(value)).casefold()


def plain(value: str) -> str:
    """Sem acentos, minúsculas, sem pontuação — para comparar textos."""
    return " ".join(re.sub(r"[^\w]+", " ", normalize_search(value)).split())


def fix_ligatures(value: str) -> str:
    for source, target in LIGATURES.items():
        value = value.replace(source, target)
    return value


def fix_small_caps(value: str) -> tuple[str, bool]:
    """Junta letras isoladas que um PDF em versalete separa ("T ECNOLÓGICA").

    Só junta uma letra que não é palavra válida sozinha com a palavra seguinte
    em maiúsculas. Retorna (texto, houve_correção) para que o chamador possa
    tratar o resultado como evidência mais fraca.
    """
    tokens = value.split(" ")
    result, changed, index = [], False, 0
    while index < len(tokens):
        token = tokens[index]
        nxt = tokens[index + 1] if index + 1 < len(tokens) else ""
        if (len(token) == 1 and token.isalpha() and token.isupper() and token not in SINGLE_LETTER_WORDS
                and len(nxt) >= 2 and nxt[0].isalpha() and nxt.replace("-", "").isupper()):
            result.append(token + nxt)
            index += 2
            changed = True
            continue
        result.append(token)
        index += 1
    return " ".join(result), changed


def join_lines(lines) -> str:
    """Une linhas de um parágrafo desfazendo hifenização de fim de linha."""
    text = ""
    for raw in lines:
        line = normalize_spaces(raw)
        if not line:
            continue
        if text.endswith("-") and len(text) > 1 and text[-2].isalpha() and line[:1].isalpha():
            previous_upper = text[-2].isupper()
            # "desenvolvi-" + "mento" ou "MANU-" + "TENÇÃO"; "COVID-" + "19" fica.
            if line[0].islower() or (previous_upper and line[0].isupper()):
                text = text[:-1] + line
                continue
        text = f"{text} {line}" if text else line
    return text


def join_broken_lines(value: str) -> str:
    return join_lines((value or "").split("\n"))


def display_case(value: str) -> str:
    """Converte textos em CAIXA ALTA para uma forma legível, preservando siglas.

    Textos já em caixa mista são mantidos como estão no documento.
    """
    value = normalize_spaces(value)
    letters = [char for char in value if char.isalpha()]
    if not letters or sum(char.isupper() for char in letters) / len(letters) < .75:
        return value
    small = {"a", "as", "o", "os", "de", "da", "do", "das", "dos", "e", "em", "para", "por", "com", "na", "no", "nas", "nos", "um", "uma", "ao", "aos", "à", "às"}
    words = []
    for index, original in enumerate(value.split()):
        core = re.sub(r"[^\wÀ-ÿ]", "", original)
        lower = original.lower()
        vowels = set(strip_accents(core).lower()) & set("aeiou")
        if core and (len(core) >= 2 and not vowels or re.fullmatch(r"[IVXLC]{2,}", core) or core in {"TI", "TCC", "API", "IOT", "ADS", "DSM", "SQL", "LGPD", "UV", "PCR", "ERP", "CRM", "PHP", "IA"}):
            words.append(original)
        elif index and lower in small:
            words.append(lower)
        else:
            words.append(_capitalize(lower))
    return " ".join(words)


def _capitalize(word: str) -> str:
    for index, char in enumerate(word):
        if char.isalpha():
            return word[:index] + char.upper() + word[index + 1:]
    return word


def name_case(value: str) -> str:
    """Nome de pessoa: capitaliza palavras, mantém conectivos em minúsculas."""
    value = normalize_spaces(value)
    words = []
    for index, word in enumerate(value.split()):
        lower = word.lower()
        if index and lower in CONNECTORS:
            words.append(lower)
        elif word.isupper() or word.islower():
            words.append("-".join(_capitalize(part) for part in lower.split("-")))
        else:
            words.append(word)
    return " ".join(words)
