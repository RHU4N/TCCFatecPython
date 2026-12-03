"""Registro de um trabalho, no formato gravado em metadata.json.

Campos novos precisam de valor padrão: arquivos antigos não os têm e devem
continuar legíveis. Remover ou renomear um campo perde dados já gravados.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date

# Regra única de ano plausível (revisão, integridade e parser). O acervo analisado
# na Etapa 01 vai de 2012 a 2026; 1950 é o limite conservador já usado pelo parser.
MIN_PLAUSIBLE_YEAR = 1950


def plausible_year(value):
    """True para um ano de quatro dígitos entre 1950 e o próximo ano."""
    text = str(value or "").strip()
    return text.isdigit() and MIN_PLAUSIBLE_YEAR <= int(text) <= date.today().year + 1


def course_label(tcc):
    """Nome atual do curso (resolvido por apelidos) ou o texto gravado em metadata.json."""
    return getattr(tcc, "curso_exibicao", "") or tcc.curso


@dataclass
class Tcc:
    """Trabalho do acervo. ``status``: ATIVO, REVISAO ou ARQUIVADO.

    ``campos_editados_manual`` lista decisões humanas que a extração nunca
    sobrescreve. ``evidencias_metadados`` explica a origem de cada campo.
    """
    id: str
    titulo: str = ""
    autores: list[str] = field(default_factory=list)
    curso: str = ""
    orientador: str = ""
    ano: str = ""
    palavras_chave: list[str] = field(default_factory=list)
    resumo: str = ""
    tipo_documental: str = "TCC"
    referencia_documento: str = ""
    status: str = "ATIVO"
    sha256: str = ""
    nome_arquivo_original: str = ""
    origem_metadados: str = "AUTOMATICO"
    campos_editados_manual: list[str] = field(default_factory=list)
    status_anterior: str = "REVISAO"
    evidencias_metadados: dict = field(default_factory=dict)
    importado_em: str = ""
    atualizado_em: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict) -> "Tcc":
        """Lê metadata.json ignorando chaves desconhecidas e recusando tipos inválidos.

        Uma situação desconhecida vira REVISAO, para nunca publicar um registro por engano.
        """
        if not isinstance(value, dict):
            raise ValueError("Metadados devem conter um objeto JSON.")
        allowed = cls.__dataclass_fields__
        clean = {key: raw for key, raw in value.items() if key in allowed}
        clean.setdefault("id", "")
        status = str(clean.get("status", "ATIVO")).upper()
        clean["status"] = status if status in {"ATIVO", "REVISAO", "ARQUIVADO"} else "REVISAO"
        for field_name in ("autores", "palavras_chave", "campos_editados_manual"):
            clean[field_name] = clean.get(field_name) or []
            if not isinstance(clean[field_name], list) or any(not isinstance(item, str) for item in clean[field_name]):
                raise ValueError("Lista de metadados inválida.")
        for field_name in ("id", "titulo", "curso", "orientador", "resumo", "tipo_documental", "referencia_documento", "sha256", "nome_arquivo_original", "origem_metadados", "status_anterior", "importado_em", "atualizado_em"):
            if field_name in clean:
                if clean[field_name] is None: clean[field_name] = ""
                if not isinstance(clean[field_name], str): raise ValueError("Campo textual de metadados inválido.")
        if "ano" in clean:
            if not isinstance(clean["ano"], (str, int, type(None))): raise ValueError("Ano inválido.")
            clean["ano"] = str(clean["ano"]) if clean["ano"] is not None else ""
        if "evidencias_metadados" in clean:
            clean["evidencias_metadados"] = clean["evidencias_metadados"] or {}
            if not isinstance(clean["evidencias_metadados"], dict): raise ValueError("Evidências inválidas.")
        return cls(**clean)
