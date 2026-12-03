from unittest.mock import Mock

from src.models.tcc import Tcc
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.tcc_service import TccService


def test_selected_course_has_priority_and_manual_update_is_tracked():
    storage=Mock(); storage.add_tcc.side_effect=lambda source,**data:Tcc(id="1",**data)
    extractor=Mock(); extractor.extract.return_value={"titulo":"Extraído","curso":"Curso incorreto"}
    service=TccService(storage,Mock(),extractor)
    tcc=service.add("doc.pdf",selected_course="DSM")
    assert tcc.curso == "DSM"
    assert "curso" in tcc.campos_editados_manual
    storage.get_document_source.return_value = "doc.pdf"
    storage.update_tcc.return_value = tcc
    extractor.extract.return_value = {"titulo":"ExtraÃ­do novamente","curso":"ADS"}
    extractor.merge_without_overwriting_manual.side_effect = MetadataExtractionService.merge_without_overwriting_manual
    service.reextract(tcc)
    assert tcc.curso == "DSM"
    storage.update_tcc.reset_mock()
    service.update(tcc,{"titulo":"Corrigido"})
    assert tcc.titulo == "Corrigido" and "titulo" in tcc.campos_editados_manual
    storage.update_tcc.assert_called_once_with(tcc)


def test_reextract_preserves_every_manually_edited_field():
    fields = {"titulo":"Manual", "autores":["Ana"], "curso":"ADS", "orientador":"José", "ano":"2024", "tipo_documental":"Artigo", "palavras_chave":["teste"], "resumo":"Manual"}
    tcc = Tcc(id="1", nome_arquivo_original="doc.pdf", campos_editados_manual=list(fields), **fields)
    storage = Mock(); storage.get_document_source.return_value = b"pdf"; storage.update_tcc.return_value = tcc
    extractor = Mock(); extractor.extract.return_value = {key: "Automático" for key in fields}
    extractor.merge_without_overwriting_manual.side_effect = lambda item, extracted: item
    logger = Mock(); service = TccService(storage, logger, extractor)
    assert service.reextract(tcc) is tcc
    for key, value in fields.items(): assert getattr(tcc, key) == value
    logger.event.assert_any_call("TCC_REEXTRACTED", tcc)


def test_search_large_catalog_is_functional():
    items = [Tcc(id=str(i), titulo=f"Documento {i}", curso="ADS" if i % 2 else "DSM", ano=str(2020 + i % 5)) for i in range(5000)]
    storage = Mock(); storage.list_tccs.return_value = items
    service = TccService(storage, Mock())
    assert len(service.search(text="Documento", curso="ADS")) == 2500
    assert service.search(text="Documento 4999")[0].id == "4999"


def test_open_is_logged_only_after_document_opens():
    tcc = Tcc(id="1", titulo="Teste")
    storage, logger = Mock(), Mock()
    document = object(); storage.open_document.return_value = document
    service = TccService(storage, logger)
    assert service.open(tcc) is document
    logger.event.assert_called_once_with("TCC_OPEN", tcc)

    storage.open_document.side_effect = OSError("offline")
    logger.reset_mock()
    try: service.open(tcc)
    except OSError: pass
    logger.event.assert_not_called()


def test_catalog_cache_avoids_storage_during_search_and_refreshes_explicitly():
    first = Tcc(id="1", titulo="Biblioteca", curso="DSM")
    second = Tcc(id="2", titulo="Software", curso="ADS")
    storage = Mock()
    storage.list_tccs.return_value = [first]
    storage.refresh.return_value = [first, second]
    service = TccService(storage, Mock())

    assert service.search(text="biblioteca") == [first]
    assert service.search(curso="DSM") == [first]
    assert service.search(text="biblioteca", curso="DSM") == [first]
    storage.list_tccs.assert_called_once_with()
    storage.refresh.assert_not_called()

    assert service.refresh() == [first, second]
    storage.refresh.assert_called_once_with()
    assert service.search(curso="ADS") == [second]


def test_add_update_and_reextract_keep_memory_cache_current():
    storage = Mock()
    storage.list_tccs.return_value = []
    storage.add_tcc.side_effect = lambda _source, **data: Tcc(id="1", **data)
    storage.get_document_source.return_value = "doc.pdf"
    extractor = Mock()
    extractor.extract.side_effect = [
        {"titulo": "Inicial", "autores": ["Ana"], "curso": "ADS", "ano": "2026"},
        {"titulo": "Reextraído", "autores": ["Ana"], "curso": "ADS", "ano": "2026"},
    ]
    extractor.merge_without_overwriting_manual.side_effect = MetadataExtractionService.merge_without_overwriting_manual
    service = TccService(storage, Mock(), extractor)

    item = service.add("doc.pdf")
    assert service.list() == [item]
    service.update(item, {"titulo": "Manual"})
    assert service.search(text="Manual") == [item]
    service.reextract(item)
    assert service.search(text="Manual") == [item]
    assert service.search(text="Reextraído") == []


def test_status_visibility_is_selected_by_caller():
    active = Tcc(id="1", titulo="Ativo")
    review = Tcc(id="2", titulo="Pendente", status="REVISAO")
    storage = Mock(); storage.list_tccs.return_value = [active, review]
    service = TccService(storage, Mock())
    assert service.search() == [active]
    assert service.search(allowed_statuses={"ATIVO"}) == [active]
    assert service.search(allowed_statuses={"ATIVO", "REVISAO"}) == [active, review]
    assert service.search(status="REVISAO", allowed_statuses={"ATIVO", "REVISAO"}) == [review]


def test_normal_add_uses_required_metadata_rule_and_student_visibility():
    storage = Mock()
    storage.list_tccs.return_value = []
    storage.add_tcc.side_effect = lambda _source, **data: Tcc(id=str(len(storage.add_tcc.mock_calls)), **data)
    extractor = Mock()
    extractor.extract.side_effect = [
        {"titulo": "Incompleto", "autores": [], "curso": "DSM", "ano": "2026"},
        {"titulo": "Completo", "autores": ["Ana"], "curso": "DSM", "ano": "2026"},
    ]
    service = TccService(storage, Mock(), extractor)

    incomplete = service.add("incomplete.pdf")
    complete = service.add("complete.pdf")

    assert incomplete.status == "REVISAO"
    assert complete.status == "ATIVO"
    assert service.search(allowed_statuses={"ATIVO"}) == [complete]
    assert service.search(allowed_statuses={"ATIVO", "REVISAO"}) == [incomplete, complete]


def test_review_remains_active_when_audit_fails():
    item = Tcc(id="1", titulo="Completo", autores=["Ana"], curso="DSM", ano="2026", status="REVISAO")
    storage = Mock()
    storage.list_tccs.return_value = [item]
    logger = Mock()
    logger.event.side_effect = lambda event, *_args, **_kwargs: False if event == "TCC_REVIEWED" else True
    service = TccService(storage, logger)

    updated = service.update(item, {}, mark_reviewed=True)

    assert updated.status == "ATIVO"
    assert updated.review_audit_succeeded is False
    storage.update_tcc.assert_called_once_with(item)
