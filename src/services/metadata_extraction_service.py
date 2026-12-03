"""Extração automática de metadados acadêmicos (PDF e DOCX).

Etapas (ver ``src/services/metadata``):
1. validar e ler o documento com leitura adaptativa de páginas;
2. montar linhas visuais (texto, posição, fonte, alinhamento);
3. identificar a estrutura acadêmica (capa, folha de rosto, aprovação, ficha,
   resumo, sumário...);
4. gerar candidatos por campo e escolher com base em evidências;
5. validar conflitos entre campos;
6. aceitar somente valores com evidência suficiente; o restante vira sugestão
   para a revisão humana, com o motivo registrado.

As pontuações são heurísticas (não probabilidades calibradas). Nada é
inventado: um campo sem evidência fica vazio.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

import pymupdf as fitz

from src.services.metadata import classify as _classify
from src.services.metadata import fields as _fields
from src.services.metadata.classify import (looks_like_city_year, looks_like_course, looks_like_institution,  # noqa: F401
                                            looks_like_person_name, looks_like_title)
from src.services.metadata.fields import Candidate  # noqa: F401  (API pública)
from src.services.metadata.layout import PageBlock, read_docx_lines, read_pdf_lines  # noqa: F401
from src.services.metadata.structure import Structure, analyse, line_role
from src.services.metadata.text import (display_case as _display_case, join_broken_lines, normalize_search,  # noqa: F401
                                        normalize_spaces, plain)

COMMON_CITIES = _classify.COMMON_CITIES
FIELDS = ("titulo", "autores", "curso", "orientador", "ano", "palavras_chave", "resumo", "tipo_documental")
CURSO_LABEL = re.compile(r"^\s*curso\s*:\s*(.+)$", re.IGNORECASE)
TIPO_LABEL = re.compile(r"^\s*tipo\s+(?:documental|de\s+documento)\s*:\s*(.+)$", re.IGNORECASE)


class MetadataExtractionService:
    """Fachada da extração: leitura, estrutura, candidatos, conflitos e aceitação.

    Não grava nada. Os limiares em ``THRESHOLDS`` são a fronteira entre aceitar
    sozinho e pedir conferência humana.
    """
    INITIAL_PAGES = 4      # capa, folha de rosto e, em geral, aprovação/ficha
    PAGE_STEP = 4          # amplia a leitura em blocos pequenos
    MAX_PAGES = 16         # nunca lê o PDF inteiro (resumo raramente passa da 12ª página)
    TIME_BUDGET = 4.0      # segundos de leitura de páginas por documento
    THRESHOLDS = {"titulo": .85, "autores": .85, "curso": .85, "orientador": .85,
                  "ano": .85, "palavras_chave": .85, "resumo": .85, "tipo_documental": .85}

    def __init__(self):
        self.last_confidence: dict[str, float] = {}
        self.last_pages_read = 0
        self._cache = (None, None)

    # ------------------------------------------------------------ entrada
    def extract(self, source, filename: str | None = None):
        """Extrai os metadados de um caminho ou dos bytes de um PDF.

        Fora da thread principal, o trabalho vai para o processo auxiliar, porque o
        MuPDF não admite threads. ``filename`` é o nome original, usado só como
        sugestão de título. O resultado traz apenas campos aceitos;
        ``evidencias_metadados`` explica todos, inclusive os recusados.
        """
        if threading.current_thread() is not threading.main_thread():
            from src.services.document_runtime import submit_document_job, extract_metadata
            result = submit_document_job(extract_metadata, source, filename).result()
            self.last_confidence = {field: evidence["confianca"] for field, evidence in result.get("evidencias_metadados", {}).items()
                                    if isinstance(evidence, dict) and "confianca" in evidence}
            return result
        path = Path(source) if isinstance(source, (str, Path)) else None
        from src.services.document_handlers import handler_for
        fallback_name = filename or (path.name if path else "")
        if path is not None and path.suffix.casefold() == ".docx":
            handler_for(path).validate(path)
            blocks, _pages = read_docx_lines(path, self.MAX_PAGES)
            self.last_pages_read = min(_pages, self.MAX_PAGES)
            return self.extract_from_blocks(blocks, fallback_name, "docx")
        document = handler_for(path).open(path) if path else fitz.open(stream=source, filetype="pdf")
        try:
            blocks = self.extract_blocks(document)
            repaired = bool(document.is_repaired)
        finally:
            document.close()
        result = self.extract_from_blocks(blocks, fallback_name, "pdf")
        # Cópia interrompida: o MuPDF recompõe o arquivo, mas páginas podem ficar em branco.
        result["evidencias_metadados"]["documento"]["reparado"] = repaired
        return result

    def extract_blocks(self, document) -> list[PageBlock]:
        """Leitura adaptativa: começa pelas páginas iniciais e só avança enquanto
        o resumo/palavras-chave não foram encontrados, há sinais acadêmicos e o
        corpo do trabalho (introdução) ainda não começou."""
        total = document.page_count
        read = min(self.INITIAL_PAGES, total)
        blocks = read_pdf_lines(document, range(read))
        started = time.perf_counter()
        while read < min(self.MAX_PAGES, total) and time.perf_counter() - started < self.TIME_BUDGET and self._needs_more(blocks):
            following = min(read + self.PAGE_STEP, total, self.MAX_PAGES)
            blocks += read_pdf_lines(document, range(read, following))
            read = following
        self.last_pages_read = read
        return blocks

    @staticmethod
    def _needs_more(blocks) -> bool:
        """Decide se vale ler mais páginas (resumo e palavras-chave ainda não vistos)."""
        resumo_seen = keywords_seen = body_seen = academic = False
        toc_pages = {block.page for block in blocks if _classify.heading_kind(block.text) == "sumario"}
        for block in blocks:
            text = block.text
            if block.page in toc_pages:
                continue  # entradas de sumário não são seções
            kind = _classify.heading_kind(text) or _classify.inline_heading(text)[0]
            if kind == "resumo":
                resumo_seen = True
            elif resumo_seen and (_classify.KEYWORD_LABEL.match(text) or kind in {"abstract", "introducao"}):
                keywords_seen = True
            if kind in {"introducao", "referencias"}:
                body_seen = True
            if not academic and line_role(text) in {"instituicao", "natureza", "orientador", "local"}:
                academic = True
        if body_seen or (resumo_seen and keywords_seen):
            return False
        return academic or resumo_seen

    # ----------------------------------------------------------- análise
    def _structure(self, blocks) -> Structure:
        """Estrutura das linhas, reaproveitada entre os campos do mesmo documento."""
        key, cached = self._cache
        if key is blocks and cached is not None:
            return cached
        structure = analyse(list(blocks))
        self._cache = (blocks, structure)
        return structure

    @staticmethod
    def _front_label(structure, pattern):
        """Valor após um rótulo explícito nas páginas pré-textuais."""
        for group in structure.groups():
            for line in group.lines:
                match = pattern.match(line.text)
                if match:
                    return normalize_spaces(match.group(1))
        return ""

    def extract_from_blocks(self, blocks, filename="", source_format="pdf"):
        """Candidatos, conflitos e decisão por campo a partir das linhas já lidas."""
        structure = self._structure(blocks)
        characters = sum(len(block.text) for block in blocks)
        advisor = self.extract_advisor(blocks)
        candidates = {
            "titulo": self.extract_title(blocks, filename),
            "autores": _fields.extract_authors(structure, advisor.value if advisor.confidence >= self.THRESHOLDS["orientador"] else ""),
            "curso": self.extract_course(blocks),
            "orientador": advisor,
            "ano": self.extract_year(blocks),
            "palavras_chave": self.extract_keywords(blocks),
            "resumo": self.extract_abstract(blocks),
            "tipo_documental": self.extract_document_type(blocks),
        }
        # Sinais de conteúdo: resumo e palavras-chave válidos e abstract.
        structure.signals["resumo"] = int(candidates["resumo"].confidence >= self.THRESHOLDS["resumo"])
        structure.signals["palavras_chave"] = int(candidates["palavras_chave"].confidence >= self.THRESHOLDS["palavras_chave"])
        structure.signals["orientador"] = int(advisor.confidence >= self.THRESHOLDS["orientador"])
        structure.signals["abstract"] = int(any((_classify.heading_kind(b.text) or _classify.inline_heading(b.text)[0]) == "abstract"
                                                for b in structure.blocks if structure.page_roles.get(b.page) != "sumario"))
        candidates = self._cross_validate(candidates, structure)
        result = {"tipo_documental": ""}
        evidences = {}
        self.last_confidence = {}
        for field, candidate in candidates.items():
            self.last_confidence[field] = candidate.confidence
            empty = candidate.value in (None, "", [])
            accepted = candidate.confidence >= self.THRESHOLDS[field] and not empty
            if accepted:
                status = "aceito"
            elif candidate.rule == "conflito":
                status = "conflito"
            elif empty and not candidate.present:
                status = "nao_localizado"
            else:
                status = "rejeitado"
            info = {"confianca": round(candidate.confidence, 3), "origem": candidate.origin, "aceito": accepted, "situacao": status,
                    "evidencia": (candidate.evidence or str(candidate.value))[:260]}
            if candidate.page is not None:
                info["pagina"] = candidate.page + 1
            if candidate.rule:
                info["regra"] = candidate.rule
            if not accepted and not empty:
                info["valor_sugerido"] = candidate.value if not isinstance(candidate.value, str) else candidate.value[:600]
            for key, value in candidate.extra:
                info[key] = value
            evidences[field] = info
            if accepted:
                result[field] = candidate.value
        evidences["documento"] = {
            "formato": source_format, "paginas_lidas": self.last_pages_read, "academico": structure.academic,
            "sem_texto": characters < 40, "sinais": {key: int(bool(value)) for key, value in structure.signals.items()},
        }
        result["evidencias_metadados"] = evidences
        return result

    def _cross_validate(self, candidates, structure):
        """Conflitos entre campos e documentos sem estrutura acadêmica.

        Remover estas conferências faz um orientador virar autor, ou a exportação de
        uma conversa entrar no acervo como trabalho.
        """
        title, authors, advisor = candidates["titulo"], candidates["autores"], candidates["orientador"]
        people = {plain(name) for name in (authors.value or [])}
        if title.value and plain(title.value) in people | {plain(advisor.value or "")}:
            candidates["titulo"] = Candidate("", .3, "O mesmo texto foi identificado como título e como pessoa", rule="conflito", present=True,
                                             extra=(("valor_sugerido", title.value),))
        if advisor.value and plain(advisor.value) in people:
            candidates["autores"] = Candidate([], .3, "Um nome foi identificado como autor e orientador; revisão necessária",
                                              rule="conflito", present=True, extra=(("valor_sugerido", authors.value),))
        resumo = candidates["resumo"]
        if resumo.value and re.search(r"(?i)\b(?:palavras[\s-]*chaves?|keywords)\s*:", resumo.value):
            candidates["resumo"] = Candidate(resumo.value, .5, "Resumo contaminado por palavras-chave", rule="contaminado", present=True)
        if not structure.academic:
            # Sem estrutura acadêmica (ex.: exportação de conversa), heurísticas
            # de layout não bastam; só rótulos explícitos continuam valendo.
            for field, candidate in list(candidates.items()):
                if candidate.rule not in {"rotulo", "local_data"} and candidate.confidence > .6:
                    candidates[field] = Candidate(candidate.value, .6, candidate.evidence + "; documento sem estrutura acadêmica reconhecida",
                                                  candidate.origin, candidate.page, candidate.rule, present=candidate.present)
        return candidates

    # ------------------------------------------ métodos por campo (API pública)
    def extract_title(self, blocks, filename="") -> Candidate:
        return _fields.extract_title(self._structure(blocks), filename)

    def extract_authors(self, blocks) -> Candidate:
        structure = self._structure(blocks)
        advisor = _fields.extract_advisor(structure)
        return _fields.extract_authors(structure, advisor.value if advisor.confidence >= self.THRESHOLDS["orientador"] else "")

    def extract_course(self, blocks) -> Candidate:
        structure = self._structure(blocks)
        return _fields.extract_course(structure, self._front_label(structure, CURSO_LABEL))

    def extract_advisor(self, blocks) -> Candidate:
        return _fields.extract_advisor(self._structure(blocks))

    def extract_year(self, blocks) -> Candidate:
        return _fields.extract_year(self._structure(blocks))

    def extract_keywords(self, blocks) -> Candidate:
        return _fields.extract_keywords(self._structure(blocks))

    def extract_abstract(self, blocks) -> Candidate:
        return _fields.extract_abstract(self._structure(blocks))

    def extract_document_type(self, blocks) -> Candidate:
        structure = self._structure(blocks)
        return _fields.extract_document_type(structure, self._front_label(structure, TIPO_LABEL))

    @staticmethod
    def merge_without_overwriting_manual(tcc, extracted):
        """Aplica uma nova extração sem tocar nos campos decididos por pessoas.

        Campos não manuais que a nova leitura não encontrou ficam vazios; a prévia do
        reprocessamento mostra isso antes de gravar.
        """
        protected = set(tcc.campos_editados_manual)
        for field in FIELDS:
            if field not in protected:
                setattr(tcc, field, extracted.get(field, [] if field in {"autores", "palavras_chave"} else ""))
        for field, value in extracted.items():
            if field not in protected and value not in (None, "", []):
                setattr(tcc, field, value)
        return tcc
