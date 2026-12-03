"""Proteção de texto compartilhada pelas exportações abertas em planilhas."""

import unicodedata


FORMULA_PREFIXES = frozenset("=+-@＝＋－＠")


def spreadsheet_text(value):
    """Mantém números e texto legítimo, prefixando células interpretáveis pelo Excel."""
    if not isinstance(value, str):
        return value
    for line in value.splitlines() or [value]:
        for character in line:
            if character in FORMULA_PREFIXES or unicodedata.category(character) in {"Cc", "Cf"}:
                return "'" + value
            if not character.isspace():
                break
    if value.startswith(("\r", "\n")):
        return "'" + value
    return value
