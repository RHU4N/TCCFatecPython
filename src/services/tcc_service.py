"""Regras do acervo entre a interface e o armazenamento.

Mantém em memória a última leitura do catálogo. O disco continua sendo a
fonte de verdade: consultas e gravações reconferem o registro.
"""

import tempfile
from pathlib import Path
from threading import RLock
from datetime import datetime, timezone
from copy import deepcopy

from src.models.tcc import course_label, plausible_year
from src.services.library_paths import normalize_text
from src.services.search_service import search, warm_search


EDITABLE_FIELDS = ("titulo", "autores", "curso", "orientador", "ano", "tipo_documental", "palavras_chave", "resumo")
ESSENTIAL_FIELDS = ("titulo", "autores", "curso", "ano")


def requires_review(tcc_or_metadata):
    """Regra única de completude usada por cadastro, lote, Entrada e restauração.

    - Campos essenciais (título, autores, curso, ano) precisam existir e, quando
      vieram do parser, ter sido aceitos com evidência suficiente.
    - Campos opcionais (orientador, resumo, palavras-chave, tipo) legitimamente
      ausentes não impedem a integração; vão para revisão somente quando há
      evidência de que existem mas foram extraídos de forma incerta ou conflitante.
    - Documento sem estrutura acadêmica reconhecida, sem texto ou recomposto na leitura vai para revisão.
    - Evidências antigas (sem "situacao") mantêm a regra conservadora anterior.
    """
    if isinstance(tcc_or_metadata, dict):
        value = tcc_or_metadata.get
    else:
        value = lambda field, default=None: getattr(tcc_or_metadata, field, default)
    if not all(value(field) for field in ESSENTIAL_FIELDS):
        return True
    if not plausible_year(value("ano")):
        return True
    evidence = value("evidencias_metadados", {})
    manual = set(value("campos_editados_manual", []))
    if not isinstance(evidence, dict):
        return False
    document = evidence.get("documento")
    if isinstance(document, dict) and (document.get("academico") is False or document.get("sem_texto")):
        return True
    # PDF recomposto pode estar incompleto; a conferência humana (todos os campos) encerra a dúvida.
    if isinstance(document, dict) and document.get("reparado") and not manual >= set(EDITABLE_FIELDS):
        return True
    for field in EDITABLE_FIELDS:
        info = evidence.get(field)
        if field in manual or not isinstance(info, dict):
            continue
        weak = not info.get("aceito", False) or info.get("confianca", 0) < .85
        situation = info.get("situacao")
        if field in ESSENTIAL_FIELDS or situation is None:
            if weak:
                return True
        elif situation in {"rejeitado", "conflito"}:
            return True
    return False


class TccService:
    """Consulta, importação, revisão, arquivamento e Lixeira.

    ``_cache_generation`` descarta leituras antigas quando outra operação alterou
    o cache. Não segure ``_cache_lock`` esperando o lock do catálogo: a
    importação os adquire na ordem inversa e haveria impasse.
    """
    def __init__(self, storage, logger, metadata_extractor=None):
        self.storage, self.logger, self.metadata_extractor = storage, logger, metadata_extractor
        self._cache_lock = RLock()
        self._cache_generation = 0
        try:
            loaded = storage.list_tccs()
            self._items = list(loaded or [])
        except TypeError:
            self._items = []
        # Uma leitura parcial na abertura aparece com aviso, nunca como completa.
        self.catalog_incomplete = bool(getattr(storage, "last_scan_incomplete", False))
        self.snapshot_stale = False
        self._apply_course_labels(self._items)
        warm_search(self._items)

    # ------------------------------------------------------------- courses
    @property
    def course_catalog(self):
        """Cadastro de cursos do armazenamento, ou None."""
        # Só um armazenamento real expõe o cadastro de cursos (propriedade); dublês de teste
        # e armazenamentos antigos simplesmente não têm.
        if isinstance(getattr(type(self.storage), "course_catalog", None), property):
            return self.storage.course_catalog
        return None

    def _apply_course_labels(self, items):
        """Mostra cursos renomeados com o nome atual, sem tocar em metadata.json ou pastas."""
        catalog = self.course_catalog
        try:
            mapping = catalog.display_map() if catalog is not None else {}
        except (OSError, ValueError):
            mapping = {}
        if not isinstance(mapping, dict):
            mapping = {}
        for tcc in items:
            label = mapping.get(normalize_text(tcc.curso), "")
            tcc.curso_exibicao = label if isinstance(label, str) and label and label != tcc.curso else ""

    def relabel_courses(self):
        with self._cache_lock:
            self._apply_course_labels(self._items)
            self._cache_generation += 1

    @property
    def invalid_records(self):
        """metadata.json que a última varredura não pôde usar (exibido ao ADMIN)."""
        value = getattr(self.storage, "last_scan_invalid", None)
        return list(value) if isinstance(value, (list, tuple)) else []

    def list(self):
        with self._cache_lock:
            return list(self._items)

    def refresh(self):
        """Relê o acervo. Em falha, mantém o catálogo anterior e marca que pode estar desatualizado."""
        # Não segurar o lock de memória esperando o do catálogo: a importação os adquire na
        # ordem inversa a cada gravação.
        for _attempt in range(2):
            with self._cache_lock:
                generation = self._cache_generation
            try:
                loaded = self.storage.refresh() if hasattr(self.storage, "refresh") else self.storage.list_tccs()
            except Exception:
                # Mantém o último catálogo válido; quem chamou avisa que pode estar desatualizado.
                self.snapshot_stale = True
                raise
            self._apply_course_labels(loaded or [])
            warm_search(loaded or [])
            with self._cache_lock:
                if generation == self._cache_generation:
                    self._items = list(loaded or [])
                    self._cache_generation += 1
                    self.snapshot_stale = self.catalog_incomplete = False
                    return list(self._items)
        raise RuntimeError("O acervo mudou durante a atualização. Tente atualizar novamente.")

    def search(self, **filters):
        return search(self.list(), **filters)

    def add(self, source, selected_course="", **data):
        """Importa um documento avulso."""
        extracted = self.prepare_metadata(source, selected_course, **data)
        tcc = self.storage.add_tcc(source, **extracted)
        self._upsert_cache(tcc)
        self.logger.event("TCC_ADDED", tcc)
        if getattr(tcc, "same_name_warning", False):
            self.logger.event("TCC_IMPORT_WARNING", tcc, details="Mesmo nome original com hash diferente.")
        return tcc

    def add_prevalidated(self, source, digest, selected_course="", ident=None, **data):
        extracted = self.prepare_metadata(source, selected_course, **data)
        return self.commit_prevalidated(source, digest, extracted, ident=ident)

    def prepare_metadata(self, source, selected_course="", **data):
        """Extrai e decide a situação (ATIVO ou REVISAO) sem gravar.

        Curso não cadastrado nunca vira curso novo: o texto é mantido e o registro
        vai para revisão.
        """
        extracted = self._extract_metadata(source, selected_course, data)
        extracted["status"] = "REVISAO" if requires_review(extracted) else "ATIVO"
        extracted.setdefault("importado_em", datetime.now(timezone.utc).isoformat())
        catalog = self.course_catalog
        curso = str(extracted.get("curso") or "")
        try:
            rows = catalog.list() if catalog is not None and curso else []
            unknown = bool(rows) and catalog.resolve(curso, rows) is None
        except (OSError, ValueError):
            unknown = False
        if unknown:
            # Texto de curso histórico ou desconhecido é mantido e nunca vira curso novo em
            # silêncio: o registro vai para revisão.
            extracted["status"] = "REVISAO"
            evidences = dict(extracted.get("evidencias_metadados") or {})
            info = dict(evidences.get("curso") or {})
            info.update(aceito=False, motivo="Curso não cadastrado em Administração > Cursos")
            evidences["curso"] = info
            extracted["evidencias_metadados"] = evidences
        return extracted

    def commit_prevalidated(self, source, digest, extracted, ident=None, validated=False):
        """Grava um documento já conferido e atualiza o catálogo em memória."""
        try:
            import inspect
            accepts_validated = "validated" in inspect.signature(self.storage.import_prevalidated).parameters
        except (TypeError, ValueError):
            accepts_validated = False
        if accepts_validated:
            tcc = self.storage.import_prevalidated(source, digest, extracted, ident=ident, validated=validated)
        else:
            tcc = self.storage.import_prevalidated(source, digest, extracted, ident=ident)
        self._upsert_cache(tcc)
        self.logger.event("TCC_ADDED", tcc)
        return tcc

    def _extract_metadata(self, source, selected_course, data):
        """Extração mais os dados informados pelo operador, que sempre prevalecem."""
        self.logger.event("METADATA_EXTRACTION_STARTED", source_name=getattr(source, "name", str(source)))
        try:
            extracted = dict(self.metadata_extractor.extract(source) if self.metadata_extractor else {})
            self.logger.event("METADATA_EXTRACTION_FINISHED", source_name=getattr(source, "name", str(source)))
        except Exception as error:
            if str(source).casefold().endswith(".doc"):
                self.logger.event("UNSUPPORTED_DOCUMENT", source_name=getattr(source, "name", str(source)), details=str(error))
            self.logger.event("METADATA_EXTRACTION_FAILED", source_name=getattr(source, "name", str(source)), detail=str(error))
            raise
        extracted.update({key: value for key, value in data.items() if value not in (None, "", [])})
        if selected_course:
            # O curso escolhido pelo operador SEMPRE prevalece e fica protegido
            # (reprocessamento não o substitui). O curso lido no documento vira
            # apenas evidência/aviso de divergência.
            evidences = dict(extracted.get("evidencias_metadados") or {})
            parsed = dict(evidences.get("curso") or {})
            suggestion = extracted.get("curso") or parsed.get("valor_sugerido") or ""
            info = {"confianca": 1.0, "origem": "operador", "aceito": True, "situacao": "aceito",
                    "evidencia": "Curso escolhido na importação"}
            if suggestion:
                info["curso_no_documento"] = suggestion
                if self._course_differs(selected_course, suggestion):
                    info["divergencia"] = f"O documento menciona outro curso: {suggestion}"
            evidences["curso"] = info
            extracted["evidencias_metadados"] = evidences
            extracted["curso"] = selected_course
            manually_edited = set(extracted.get("campos_editados_manual", []))
            manually_edited.add("curso")
            extracted["campos_editados_manual"] = sorted(manually_edited)
        extracted["origem_metadados"] = "AUTOMATICO"
        return extracted

    def _course_differs(self, selected, mentioned):
        """True quando o texto do documento não corresponde ao curso escolhido
        (nem por nome, nem por apelido cadastrado)."""
        def key(value):
            return " ".join(word.rstrip("s") for word in normalize_text(value).split())
        if key(selected) == key(mentioned) or key(mentioned) in key(selected) or key(selected) in key(mentioned):
            return False
        catalog = self.course_catalog
        try:
            rows = catalog.list() if catalog is not None else []
            chosen, found = (catalog.resolve(selected, rows), catalog.resolve(mentioned, rows)) if rows else (None, None)
        except (OSError, ValueError):
            chosen = found = None
        if chosen is not None and found is not None:
            return chosen.get("id") != found.get("id")
        return True

    def update(self, tcc, changes, mark_reviewed=False):
        """Grava uma edição humana; os campos alterados ficam protegidos da extração.

        ``mark_reviewed=True`` aprova: exige os campos essenciais e torna TODOS os
        campos decisão humana, inclusive ausências confirmadas. Em falha, o objeto
        volta ao estado anterior.
        """
        previous = {field: getattr(tcc, field) for field in EDITABLE_FIELDS}
        previous_manual = list(tcc.campos_editados_manual)
        previous_origin = tcc.origem_metadados
        previous_status = tcc.status
        changed = set(tcc.campos_editados_manual)
        for field in EDITABLE_FIELDS:
            if field in changes and getattr(tcc, field) != changes[field]:
                setattr(tcc, field, changes[field])
                changed.add(field)
        tcc.campos_editados_manual = sorted(changed)
        tcc.origem_metadados = "MANUAL" if len(changed) == len(EDITABLE_FIELDS) else "MISTO"
        if mark_reviewed:
            if not tcc.titulo or not tcc.autores or not tcc.curso or not plausible_year(tcc.ano):
                self._restore_update(tcc, previous, previous_manual, previous_origin, previous_status)
                raise ValueError("Este documento ainda possui informações obrigatórias pendentes.")
            tcc.campos_editados_manual = sorted(set(tcc.campos_editados_manual) | set(EDITABLE_FIELDS))
            tcc.origem_metadados = "MANUAL"
            if previous_status != "ARQUIVADO":
                tcc.status = "ATIVO"
        elif tcc.status != "ARQUIVADO" and requires_review(tcc):
            tcc.status = "REVISAO"
        try:
            self.storage.update_tcc(tcc)
        except Exception:
            self._restore_update(tcc, previous, previous_manual, previous_origin, previous_status)
            raise
        self._upsert_cache(tcc)
        try:
            self.logger.event("TCC_UPDATED", tcc)
        except Exception:
            pass
        tcc.review_audit_succeeded = True
        if mark_reviewed and previous_status == "REVISAO":
            try:
                tcc.review_audit_succeeded = self.logger.event("TCC_REVIEWED", tcc) is not False
            except Exception:
                tcc.review_audit_succeeded = False
        return tcc

    @staticmethod
    def _restore_update(tcc, previous, previous_manual, previous_origin, previous_status):
        for field, value in previous.items():
            setattr(tcc, field, value)
        tcc.campos_editados_manual = previous_manual
        tcc.origem_metadados = previous_origin
        tcc.status = previous_status

    def preview_reextract(self, tcc):
        """Extrai de novo SEM gravar. Devolve (cópia de trabalho, mudanças).

        Cada mudança é {campo, atual, sugerido, situacao}, com situacao manual
        (preservado), altera, esvazia, preenche ou igual, para o ADMIN confirmar.
        """
        if not self.metadata_extractor:
            raise ValueError("Reprocessamento indisponível.")
        self.logger.event("METADATA_EXTRACTION_STARTED", tcc)
        try:
            source = self.storage.get_document_source(tcc)
            extracted = self.metadata_extractor.extract(source, filename=tcc.nome_arquivo_original)
        except Exception as error:
            self.logger.event("METADATA_EXTRACTION_FAILED", tcc, detail=str(error))
            raise
        working = deepcopy(tcc)
        if hasattr(tcc, "_metadata_revision"):
            working._metadata_revision = tcc._metadata_revision
        self.metadata_extractor.merge_without_overwriting_manual(working, extracted)
        if working.status != "ARQUIVADO" and requires_review(working):
            working.status = "REVISAO"
        manual = set(tcc.campos_editados_manual)
        changes = []
        for field in EDITABLE_FIELDS:
            before, after = getattr(tcc, field), getattr(working, field)
            if field in manual:
                situation = "manual"
            elif before == after:
                situation = "igual"
            elif after in ("", [], None):
                situation = "esvazia"
            elif before in ("", [], None):
                situation = "preenche"
            else:
                situation = "altera"
            changes.append({"campo": field, "atual": before, "sugerido": after, "situacao": situation})
        return working, changes

    def apply_reextract(self, tcc, working):
        """Grava um reprocessamento já visto pelo ADMIN (o documento não é alterado)."""
        try:
            self.storage.update_tcc(working)
            with self._cache_lock:
                for field in tcc.__dataclass_fields__:
                    setattr(tcc, field, getattr(working, field))
                if hasattr(working, "_metadata_revision"):
                    tcc._metadata_revision = working._metadata_revision
            self._apply_course_labels([tcc])
            self._upsert_cache(tcc)
            self.logger.event("METADATA_EXTRACTION_FINISHED", tcc)
            self.logger.event("TCC_REEXTRACTED", tcc)
            self.ensure_preview(tcc)
            return tcc
        except Exception as error:
            self.logger.event("METADATA_EXTRACTION_FAILED", tcc, detail=str(error))
            raise

    def ensure_preview(self, tcc):
        """Gera o PDF de consulta de um DOCX, se possível. Retorna um aviso ou "".

        Nunca impede a importação: sem conversor ou em falha, a consulta usa o
        leitor interno.
        """
        if not hasattr(self.storage, "save_preview") or not str(tcc.referencia_documento or "").casefold().endswith(".docx"):
            return ""
        from src.services.docx_preview import ConverterUnavailable, convert
        try:
            if self.storage.preview_source(tcc):
                return ""
            with tempfile.TemporaryDirectory(prefix="biblioteca-derivado-") as folder:
                pdf = Path(folder) / "consulta.pdf"
                convert(self.storage.get_document_source(tcc), pdf)
                from src.services.document_runtime import submit_document_job, validate_document
                submit_document_job(validate_document, str(pdf)).result()
                self.storage.save_preview(tcc, pdf)
        except ConverterUnavailable:
            return "Consulta em apresentação simplificada, sem imagens (LibreOffice não encontrado nesta estação)."
        except Exception as error:
            self.logger.event("DOCX_PREVIEW_FAILED", tcc, details=type(error).__name__)
            return "Consulta em apresentação simplificada: não foi possível gerar a visualização fiel."
        self.logger.event("DOCX_PREVIEW_CREATED", tcc)
        return ""

    def reextract(self, tcc):
        """Reprocessamento sem confirmação (compatibilidade e uso em lote)."""
        if not self.metadata_extractor:
            return tcc
        working, _changes = self.preview_reextract(tcc)
        return self.apply_reextract(tcc, working)

    def open(self, tcc):
        document = self.storage.open_document(tcc)
        self.logger.event("TCC_OPEN", tcc)
        return document

    def open_for_viewer(self, tcc, session=None):
        """Reconfere o registro no disco antes de abrir: o catálogo pode estar desatualizado.

        Para STUDENT, só documentos ATIVOS são abertos.
        """
        current = tcc
        if hasattr(self.storage, "current_record"):
            try:
                current = self.storage.current_record(tcc)
            except (FileNotFoundError, ValueError):
                raise FileNotFoundError("Este documento não está mais disponível neste local. Atualize o catálogo.") from None
            role = getattr(session, "role", None)
            if session is not None and role != "ADMIN" and str(current.status or "ATIVO").upper() != "ATIVO":
                self.logger.event("BLOCKED_ACTION", tcc, action="TCC_OPEN_NOT_ACTIVE")
                raise PermissionError("Este documento não está disponível para consulta. Atualize o catálogo.")
        descriptor = self.storage.open_for_viewer(current)
        self.logger.event("TCC_OPEN", tcc)
        return descriptor

    def courses(self):
        return self.storage.list_courses(self.list()) if self.course_catalog is not None else self.storage.list_courses()

    def active_courses(self):
        catalog = self.course_catalog
        if catalog is None or not hasattr(catalog, "active_names"):
            return self.storage.list_courses()
        return catalog.active_names()

    def _require_admin(self, session, tcc, action):
        if not session or session.role != "ADMIN":
            self.logger.event("BLOCKED_ACTION", tcc, action=action)
            raise PermissionError("Esta ação exige perfil de administrador.")

    def archive(self, tcc, session):
        """Oculta o trabalho dos alunos, preservando documento e dados (somente ADMIN)."""
        self._require_admin(session, tcc, "TCC_ARCHIVE")
        if tcc.status == "ARQUIVADO":
            return tcc
        old = tcc.status
        old_previous = tcc.status_anterior
        tcc.status_anterior, tcc.status = old, "ARQUIVADO"
        try:
            self.storage.update_tcc(tcc)
        except Exception:
            tcc.status = old
            tcc.status_anterior = old_previous
            raise
        self._upsert_cache(tcc)
        tcc.audit_succeeded = self.logger.event("TCC_ARCHIVED", tcc) is not False
        return tcc

    def restore(self, tcc, session):
        """Desarquiva; volta a ATIVO só se os dados permitirem, senão para REVISAO."""
        self._require_admin(session, tcc, "TCC_RESTORE")
        if tcc.status != "ARQUIVADO":
            return tcc
        tcc.status = "ATIVO" if tcc.status_anterior == "ATIVO" and not requires_review(tcc) else "REVISAO"
        try:
            self.storage.update_tcc(tcc)
        except Exception:
            tcc.status = "ARQUIVADO"
            raise
        self._upsert_cache(tcc)
        tcc.audit_succeeded = self.logger.event("TCC_RESTORED", tcc) is not False
        return tcc

    # Não existe exclusão permanente pelo aplicativo: somente Lixeira.
    def trash(self, tcc, session, reason=""):
        """Envia à Lixeira (somente ADMIN) e registra SHA-256 e motivo no histórico."""
        self._require_admin(session, tcc, "TCC_TRASH")
        info = self.storage.move_to_trash(tcc, session, reason)
        with self._cache_lock:
            self._items = [item for item in self._items if item.id != tcc.id]
            self._cache_generation += 1
        details = (f"sha256={tcc.sha256}; reference={info.get('referencia_original')}; status={info.get('status_original')}; "
                   f"original={tcc.nome_arquivo_original}" + (f"; motivo={info['motivo']}" if info.get("motivo") else ""))
        tcc.audit_succeeded = self.logger.event("TCC_TRASHED", tcc, details=details) is not False
        return info

    def _require_admin_action(self, session, action):
        if not session or session.role != "ADMIN":
            self.logger.event("BLOCKED_ACTION", action=action)
            raise PermissionError("Esta ação exige perfil de administrador.")

    def list_trash(self, session):
        """Lista a Lixeira; antes conclui/descarta operações interrompidas seguras."""
        self._require_admin_action(session, "TRASH_LIST")
        self.recover_trash_operations(session)
        return self.storage.list_trash()

    def trash_operations(self, session):
        self._require_admin_action(session, "TRASH_OPERATIONS")
        return self.storage.pending_operations() if hasattr(self.storage, "pending_operations") else []

    def recover_trash_operations(self, session):
        self._require_admin_action(session, "TRASH_RECOVERY")
        if not hasattr(self.storage, "recover_operations"):
            return []
        results = self.storage.recover_operations(session)
        for item in results:
            event = "TRASH_OPERATION_RECOVERED" if item.get("resultado") in {"concluida", "descartada"} else "TRASH_OPERATION_PENDING"
            try:
                self.logger.event(event, details=f"operacao={item.get('operacao', '')}; id={item.get('id', '')}; "
                                                 f"resultado={item.get('resultado')}; {item.get('diagnostico', '')}")
            except Exception:
                pass
        if any(item.get("resultado") == "concluida" for item in results):
            try:
                self.refresh()
            except Exception:
                pass
        return results

    def rebuild_trash_info(self, trash_id, session):
        self._require_admin_action(session, "TRASH_REBUILD_INFO")
        info = self.storage.rebuild_trash_info(trash_id, session)
        try:
            self.logger.event("TRASH_INFO_REBUILT", details=f"id={trash_id}; sha256={info.get('sha256')}")
        except Exception:
            pass
        return info

    def restore_from_trash(self, trash_id, session):
        self._require_admin_action(session, "TCC_RESTORE_FROM_TRASH")
        tcc = self.storage.restore_from_trash(trash_id, session)
        self._upsert_cache(tcc)
        tcc.audit_succeeded = self.logger.event("TCC_RESTORED_FROM_TRASH", tcc, details=f"sha256={tcc.sha256}; reference={tcc.referencia_documento}; status={tcc.status}") is not False
        return tcc

    def add_course(self, name):
        return self.storage.add_course(name)

    def _upsert_cache(self, tcc):
        """Atualiza o registro em memória depois de uma gravação confirmada."""
        self._apply_course_labels([tcc])
        with self._cache_lock:
            self._cache_generation += 1
            index = next((index for index, item in enumerate(self._items) if item.id == tcc.id), None)
            if index is None:
                self._items.append(tcc)
            else:
                self._items[index] = tcc
