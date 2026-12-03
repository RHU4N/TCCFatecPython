"""Rótulos, motivos de revisão e auxiliares comuns às abas administrativas."""
from datetime import datetime, timezone

from src.models.tcc import course_label, plausible_year
from src.services.library_paths import normalize_text

ROLE_LABELS = {"STUDENT": "Aluno", "ADMIN": "Administrador"}
STATUS_LABELS = {"ATIVO": "Ativo", "REVISAO": "Revisão pendente", "ARQUIVADO": "Arquivado"}
FIELD_LABELS = {"titulo": "Título", "autores": "Autores", "curso": "Curso", "orientador": "Orientador", "ano": "Ano",
                "tipo_documental": "Tipo documental", "palavras_chave": "Palavras-chave", "resumo": "Resumo"}


def local_datetime(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone()


def format_day(value, empty="—"):
    parsed = local_datetime(value)
    return parsed.strftime("%d/%m/%Y") if parsed else empty


def format_moment(value, empty="—"):
    parsed = local_datetime(value)
    return parsed.strftime("%d/%m/%Y %H:%M") if parsed else empty


def iso_day(value):
    parsed = local_datetime(value)
    return parsed.date().isoformat() if parsed else ""


def as_text(value):
    if isinstance(value, (list, tuple)):
        return "; ".join(str(item) for item in value)
    return "" if value is None else str(value)


def document_format(tcc):
    reference = str(tcc.referencia_documento or "").casefold()
    return "DOCX" if reference.endswith(".docx") else "PDF" if reference.endswith(".pdf") else "—"


# Motivos de revisão. Usa só o que a extração já grava (situação, regra, página):
# cada campo tem no máximo um motivo e um campo opcional inexistente não é problema.
ABSENT, AMBIGUOUS, CONFLICT, LOW = "Ausente", "Ambíguo", "Conflitante", "Baixa confiança"
REQUIRED = ("titulo", "autores", "curso", "ano")
_ABSENT_TEXT = {
    "titulo": "Título não encontrado no documento. Confira a capa",
    "autores": "Autores não encontrados no documento. Confira a capa",
    "curso": "Curso não informado. Escolha um curso cadastrado",
    "ano": "Ano não encontrado no documento. Confira a capa ou a folha de aprovação",
}
_CONFLICT_TEXT = {
    "titulo": (AMBIGUOUS, "Há mais de um título possível. Confira a capa"),
    "autores": (CONFLICT, "O mesmo nome aparece como autor e orientador. Confira a folha de rosto"),
    "orientador": (AMBIGUOUS, "Há mais de um orientador possível. Confira a folha de rosto"),
    "ano": (CONFLICT, "O documento traz anos diferentes. Confira a capa"),
    "curso": (CONFLICT, "Curso identificado com informações conflitantes. Confira a capa"),
}
_RULE_TEXT = {
    ("titulo", "nome_arquivo"): (ABSENT, "Título não encontrado no documento; a sugestão é o nome do arquivo"),
    ("autores", "sem_confirmacao"): (LOW, "Autores não identificados com segurança. Confira a capa"),
    ("orientador", "rotulo_sem_nome"): (LOW, "O documento cita um orientador, mas o nome não foi identificado com segurança"),
    ("curso", "divergente"): (CONFLICT, "Curso identificado com informações conflitantes. Confira a capa"),
    ("palavras_chave", "incompleto"): (LOW, "Palavras-chave possivelmente incompletas. Confira após o resumo"),
    ("palavras_chave", "contaminado"): (LOW, "A lista de palavras-chave pode conter texto de outra parte do trabalho"),
    ("resumo", "vazio"): (ABSENT, "Há um título RESUMO, mas o texto não foi lido"),
    ("resumo", "idioma"): (LOW, "O texto após RESUMO está em outro idioma"),
    ("resumo", "curto"): (LOW, "Resumo muito curto; pode estar incompleto"),
    ("resumo", "sem_fim"): (LOW, "O fim do resumo não foi identificado; pode estar incompleto"),
    ("resumo", "limite"): (LOW, "Resumo muito longo; pode conter outra parte do trabalho"),
    ("resumo", "contaminado"): (LOW, "O resumo parece conter as palavras-chave"),
}
_LOW_TEXT = {
    "titulo": "Título possivelmente incompleto. Confira a capa",
    "autores": "Autores não identificados com segurança. Confira a capa",
    "curso": "Curso não identificado com segurança",
    "orientador": "Orientador não identificado com segurança. Confira a folha de rosto",
    "ano": "Ano não identificado com segurança. Confira a capa",
    "tipo_documental": "Tipo de trabalho não identificado com segurança",
    "palavras_chave": "O documento cita palavras-chave, mas a lista não foi lida com segurança",
    "resumo": "Resumo não identificado com segurança",
}


def _evidence(tcc):
    evidence = getattr(tcc, "evidencias_metadados", None)
    return evidence if isinstance(evidence, dict) else {}


def _document_info(tcc):
    document = _evidence(tcc).get("documento")
    return document if isinstance(document, dict) else {}


def field_notes(tcc):
    """{campo: (natureza, mensagem)} somente dos campos que exigem conferência.

    A correção manual tem autoridade: um campo editado por pessoa só volta a ser
    apontado se for obrigatório e estiver vazio. Campo opcional inexistente não é
    problema. Toda regra nova do parser precisa de mensagem em ``_RULE_TEXT``.
    """
    manual = set(getattr(tcc, "campos_editados_manual", []) or [])
    confirmed = manual >= set(FIELD_LABELS)  # aprovado: todos os campos são decisão humana
    academic = _document_info(tcc).get("academico") is not False
    notes = {}
    for field in FIELD_LABELS:
        info = _evidence(tcc).get(field)
        info = info if isinstance(info, dict) else {}
        value = getattr(tcc, field, None)
        empty = not plausible_year(value) if field == "ano" else not value
        situation, rule = info.get("situacao"), info.get("regra")
        if field in manual and not (field in REQUIRED and empty):
            if confirmed:
                continue
            if field == "curso" and info.get("divergencia") and normalize_text(info.get("curso_no_documento")) != normalize_text(value):
                notes[field] = (CONFLICT, f"{info['divergencia']}. Prevalece o curso escolhido na importação")
            elif field == "curso" and info.get("motivo"):
                notes[field] = (CONFLICT, str(info["motivo"]))
            continue  # a correção manual tem autoridade
        note = None
        if field == "curso" and info.get("divergencia"):
            note = (CONFLICT, f"{info['divergencia']}. Prevalece o curso cadastrado")
        elif situation == "conflito":
            note = _CONFLICT_TEXT.get(field, (CONFLICT, info.get("motivo") or "Informações conflitantes no documento"))
            if field == "ano" and info.get("anos_encontrados"):
                note = (note[0], f"O documento traz anos diferentes: {info['anos_encontrados']}. Confira a capa")
        elif info.get("motivo") and not info.get("aceito", False):
            note = (LOW, str(info["motivo"]))
        elif situation == "rejeitado" and (academic or field in REQUIRED):
            key = "nome_arquivo" if info.get("origem") == "nome_arquivo" else rule
            note = _RULE_TEXT.get((field, key)) or (LOW, _LOW_TEXT[field])
        elif info and situation is None and not info.get("aceito", False):
            note = (LOW, _LOW_TEXT[field])  # registro antigo, sem situação
        if note is None and field in REQUIRED and empty:
            note = (ABSENT, _ABSENT_TEXT[field])
        if note is None:
            continue
        kind, text = note
        page = info.get("pagina")
        if page and situation in {"conflito", "rejeitado"}:
            text = f"{text} (página {page})"
        notes[field] = (kind, text)
    return notes


def document_warnings(tcc):
    """Avisos do documento inteiro: sem texto, não acadêmico, recuperado."""
    document = _document_info(tcc)
    warnings = []
    if document.get("sem_texto"):
        warnings.append("PDF sem camada de texto (digitalizado): preencha os dados manualmente")
    elif document.get("academico") is False:
        warnings.append("Documento não reconhecido como trabalho acadêmico")
    if document.get("reparado"):
        warnings.append("PDF danificado ou incompleto: confira se todas as páginas aparecem")
    return warnings


def review_fields(tcc):
    """Campos que exigem atenção, em forma curta para a listagem."""
    return ", ".join(FIELD_LABELS[field] for field in field_notes(tcc)) or "—"


def review_reason(tcc):
    """Resumo de uma linha: avisos do documento e motivos agrupados por natureza."""
    reasons = document_warnings(tcc)
    grouped = {}
    for field, (kind, _text) in field_notes(tcc).items():
        grouped.setdefault(kind, []).append(FIELD_LABELS[field])
    reasons += [f"{kind}: {', '.join(labels)}" for kind, labels in grouped.items()]
    return "; ".join(reasons) or "Aguarda confirmação humana"


def review_details(tcc):
    """Motivos completos, um por linha."""
    lines = document_warnings(tcc)
    lines += [f"{FIELD_LABELS[field]} — {kind.lower()}: {text}" for field, (kind, text) in field_notes(tcc).items()]
    return lines or ["Todos os campos foram identificados; falta a confirmação da biblioteca"]


def review_category(tcc):
    """Situação da revisão: o motivo dominante."""
    document = _document_info(tcc)
    if document.get("sem_texto"):
        return "Sem texto pesquisável"
    if document.get("academico") is False:
        return "Possivelmente não acadêmico"
    if document.get("reparado"):
        return "PDF recuperado"
    kinds = {kind for kind, _text in field_notes(tcc).values()}
    for kind, label in ((ABSENT, "Dados ausentes"), (CONFLICT, "Informações conflitantes"), (AMBIGUOUS, "Dados ambíguos"), (LOW, "Baixa confiança")):
        if kind in kinds:
            return label
    return "Aguarda confirmação"


def field_attention(tcc):
    """Mensagem de conferência por campo, para o formulário."""
    return {field: f"{kind}: {text}." for field, (kind, text) in field_notes(tcc).items()}


def origin_summary(tcc):
    manual = set(tcc.campos_editados_manual)
    return [(FIELD_LABELS[field], "Manual" if field in manual else "Automático") for field in FIELD_LABELS]


EVIDENCE_STATUS_LABELS = {
    "aceito": "Confirmado",
    "rejeitado": "Sugestão para conferência",
    "conflito": "Conflito entre campos",
    "nao_localizado": "Não existe no documento ou não foi localizado",
}


def extraction_evidence_rows(tcc):
    """Retorna lista estruturada e legível das evidências de extração por campo."""
    manual = set(getattr(tcc, "campos_editados_manual", []) or [])
    evidence = tcc.evidencias_metadados if isinstance(getattr(tcc, "evidencias_metadados", None), dict) else {}
    rows = []
    for field, label in FIELD_LABELS.items():
        info = evidence.get(field) if isinstance(evidence.get(field), dict) else {}
        if field in manual:
            status_text = "Confirmado / editado manualmente"
        else:
            status_text = EVIDENCE_STATUS_LABELS.get(info.get("situacao"), "Automático" if info else "Não informado")
        page = info.get("pagina")
        excerpt = str(info.get("evidencia") or "").strip()
        suggested = info.get("valor_sugerido")
        reason = str(info.get("motivo") or info.get("divergencia") or "").strip()
        if info or field in manual or getattr(tcc, field, None):
            rows.append({
                "field": field,
                "label": label,
                "status": status_text,
                "page": f"Página {page}" if page else "",
                "excerpt": excerpt,
                "suggested": suggested,
                "reason": reason,
                "accepted": bool(info.get("aceito", False)) or field in manual,
            })
    return rows


__all__ = ["ROLE_LABELS", "STATUS_LABELS", "FIELD_LABELS", "course_label", "format_day", "format_moment", "iso_day",
           "as_text", "document_format", "field_notes", "document_warnings", "review_reason", "review_details",
           "review_fields", "review_category", "origin_summary", "field_attention", "extraction_evidence_rows"]
