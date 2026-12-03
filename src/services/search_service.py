"""Pesquisa em memória, sem diferenciar acentos e caixa."""

from src.models.tcc import Tcc, course_label
from src.services.library_paths import normalize_text
from functools import lru_cache
import re


@lru_cache(maxsize=8192)
def normalize(value: str) -> str:
    return normalize_text(value)


@lru_cache(maxsize=12000)
def _searchable_text(fields):
    return normalize_text(" ".join(fields))


def _fields(tcc):
    return (str(tcc.id), tcc.titulo, " ".join(tcc.autores), course_label(tcc), tcc.orientador, str(tcc.ano), " ".join(tcc.palavras_chave), tcc.resumo, tcc.tipo_documental)


def warm_search(items):
    """Prepara o texto pesquisável na thread de carga, para a digitação não travar."""
    for tcc in items:
        _searchable_text(_fields(tcc))


def search(items: list[Tcc], text="", curso="", palavra_chave="", ano="", orientador="", tipo_documental="", status="", allowed_statuses=None) -> list[Tcc]:
    """Mantém a busca direta por código e aceita termos em ordem diferente."""
    query = normalize(text)
    terms = re.findall(r"\w+", query)
    allowed = {str(value).upper() for value in (allowed_statuses or {"ATIVO"})}
    found = []
    for tcc in items:
        item_status = str(tcc.status or "ATIVO").upper()
        if item_status not in allowed:
            continue
        if status and item_status != str(status).upper():
            continue
        if query:
            searchable = _searchable_text(_fields(tcc))
            if query not in searchable and not (terms and all(term in searchable for term in terms)):
                continue
        if curso and normalize(course_label(tcc)) != normalize(curso):
            continue
        if palavra_chave and not any(normalize(keyword) == normalize(palavra_chave) for keyword in tcc.palavras_chave):
            continue
        if ano and str(tcc.ano) != str(ano):
            continue
        if orientador and normalize(tcc.orientador) != normalize(orientador):
            continue
        if tipo_documental and normalize(tcc.tipo_documental) != normalize(tipo_documental):
            continue
        found.append(tcc)
    return found
