"""Central de Revisão: motivos específicos, só nos campos problemáticos, com autoridade da revisão manual."""

import pytest
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from src.models.tcc import Tcc
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.tcc_service import EDITABLE_FIELDS
from src.ui import admin_common as common
from tests import synthetic_docs as sd
from tests.test_etapa15_importacao_revisao import _make_blank_text_pdf, _make_env, wait


def record(evidence=None, document=None, **values):
    accepted = {"situacao": "aceito", "aceito": True, "confianca": .95}
    fields = {field: dict(accepted) for field in EDITABLE_FIELDS}
    fields.update(evidence or {})
    fields["documento"] = {"academico": True, **(document or {})}
    base = dict(titulo="Trabalho fictício", autores=["Ana Fictícia"], curso="ADS", ano="2024", orientador="Carla Lima",
                palavras_chave=["Redes"], resumo="Texto", campos_editados_manual=["curso"], status="REVISAO")
    return Tcc(id="x", evidencias_metadados=fields, **{**base, **values})


def rejected(rule="", page=None, **extra):
    info = {"situacao": "rejeitado", "aceito": False, "confianca": .6, "regra": rule, **extra}
    return {**info, "pagina": page} if page else info


@pytest.mark.parametrize("field, info, values, kind, text", [
    ("titulo", rejected("layout", 1), {}, common.LOW, "Título possivelmente incompleto. Confira a capa (página 1)"),
    ("titulo", {"situacao": "conflito", "aceito": False, "regra": "conflito", "pagina": 2}, {"titulo": ""}, common.AMBIGUOUS, "Há mais de um título possível"),
    ("titulo", rejected(origem="nome_arquivo"), {"titulo": ""}, common.ABSENT, "a sugestão é o nome do arquivo"),
    ("autores", {"situacao": "conflito", "aceito": False}, {"autores": []}, common.CONFLICT, "autor e orientador"),
    ("ano", {"situacao": "nao_localizado", "aceito": False}, {"ano": ""}, common.ABSENT, "Ano não encontrado no documento"),
    ("ano", {"situacao": "conflito", "aceito": False, "anos_encontrados": "2023, 2024"}, {"ano": ""}, common.CONFLICT, "anos diferentes: 2023, 2024"),
    ("orientador", rejected("rotulo_sem_nome"), {"orientador": ""}, common.LOW, "o nome não foi identificado com segurança"),
    ("orientador", {"situacao": "conflito", "aceito": False}, {"orientador": ""}, common.AMBIGUOUS, "mais de um orientador"),
    ("palavras_chave", rejected("incompleto", 5), {"palavras_chave": []}, common.LOW, "Palavras-chave possivelmente incompletas"),
    ("resumo", rejected("sem_fim"), {}, common.LOW, "pode estar incompleto"),
    ("curso", rejected("divergente"), {"campos_editados_manual": []}, common.CONFLICT, "Curso identificado com informações conflitantes"),
])
def test_each_problem_has_its_own_message_and_only_its_field_is_flagged(field, info, values, kind, text):
    notes = common.field_notes(record({field: info}, **values))
    assert list(notes) == [field] and notes[field][0] == kind and text in notes[field][1]


def test_optional_field_that_does_not_exist_is_not_a_problem():
    tcc = record({"orientador": {"situacao": "nao_localizado", "aceito": False}, "palavras_chave": {"situacao": "nao_localizado", "aceito": False},
                  "ano": {"situacao": "nao_localizado", "aceito": False}}, orientador="", palavras_chave=[], ano="")
    assert list(common.field_notes(tcc)) == ["ano"]
    assert common.review_fields(tcc) == "Ano" and common.review_category(tcc) == "Dados ausentes"
    assert common.review_reason(tcc) == "Ausente: Ano"
    assert "não foi localizado" in next(row["status"] for row in common.extraction_evidence_rows(tcc) if row["field"] == "orientador")


def test_document_level_reason_does_not_flag_every_field():
    weak = {field: rejected("layout") for field in ("orientador", "palavras_chave", "resumo", "tipo_documental")}
    tcc = record(weak, {"academico": False})
    assert common.field_notes(tcc) == {}
    assert common.review_details(tcc) == ["Documento não reconhecido como trabalho acadêmico"]
    assert common.review_category(tcc) == "Possivelmente não acadêmico"
    assert common.review_category(record(document={"reparado": True})) == "PDF recuperado"
    assert common.review_category(record()) == "Aguarda confirmação"


def test_manual_correction_clears_the_alert_and_course_warning_is_not_kept_when_solved():
    tcc = record({"titulo": rejected("layout")}, campos_editados_manual=["curso", "titulo"])
    assert common.field_notes(tcc) == {}
    divergence = {"situacao": "aceito", "aceito": True, "curso_no_documento": "Gestão Empresarial", "divergencia": "O documento menciona outro curso: Gestão Empresarial"}
    assert "curso" in common.field_notes(record({"curso": divergence}))
    assert common.field_notes(record({"curso": divergence}, curso="GESTAO EMPRESARIAL")) == {}


def test_real_extraction_produces_specific_reasons(tmp_path):
    path = sd.cover_tcc(tmp_path / "a.pdf", date=" ", advisor_line="Orientadores: Prof. Carlos Exemplo Lima e Prof. Davi Reis",
                        keywords="Palavras-chave: Gestão, planejamento e controle. Logística. Estoque.")
    data = MetadataExtractionService().extract(path)
    tcc = Tcc.from_dict({"id": "x", **data, "curso": "ADS", "campos_editados_manual": ["curso"]})
    notes = common.field_notes(tcc)
    assert set(notes) == {"ano", "orientador", "palavras_chave"}
    assert [notes[field][0] for field in ("ano", "orientador", "palavras_chave")] == [common.ABSENT, common.AMBIGUOUS, common.LOW]


@pytest.fixture
def queue(tmp_path):
    from src.ui.admin_console import AdminConsole
    from src.ui.main_window import MainWindow
    from tests.test_etapa15_importacao_revisao import ADMIN

    app = QApplication.instance() or QApplication([])
    env = _make_env(tmp_path)
    env.service.add(_make_blank_text_pdf(tmp_path / "sem_texto.pdf"), selected_course="Gestão Empresarial")
    env.service.add(sd.cover_tcc(tmp_path / "duvida.pdf", keywords="Palavras-chave: Gestão, planejamento e controle. Logística. Estoque."),
                    selected_course="Gestão Empresarial")
    window = MainWindow(env.service, env.logger, ADMIN, env.settings, env.config, env.users)
    console = AdminConsole(env.service, env.logger, env.users, env.settings, env.config, window)
    console.show()
    wait(app, lambda: not console._tasks)
    dialog = console.open_review_queue()
    app.processEvents()
    target = next(item for item in env.service.list() if item.nome_arquivo_original == "duvida.pdf")
    dialog.reload(select_id=target.id)
    yield app, env, console, dialog, target
    dialog.force_close()
    console.close()
    window.close()
    app.processEvents()


def test_queue_lists_situation_fields_and_reason_and_highlights_only_the_problem(queue):
    app, _env, _console, dialog, target = queue
    columns = [column.header for column in dialog.table.columns]
    assert columns == ["Título / Arquivo", "Situação", "Conferir", "Motivo"]
    assert common.review_fields(target) == "Curso, Palavras-chave"  # o modelo sintético cita outro curso
    assert "Palavras-chave — baixa confiança" in dialog.reason_box.text()
    assert dialog.fields["palavras_chave"].property("attention") == "true"
    assert all(dialog.fields[name].property("attention") == "false" for name in ("titulo", "autores", "ano", "orientador"))
    assert dialog.fields["titulo"].text() == target.titulo and dialog.open_doc_button.isEnabled()
    for size in ((1366, 700), (683, 460)):
        dialog.resize(*size)
        app.processEvents()
        assert dialog.approve_button.isVisible() and dialog.rect().contains(dialog.approve_button.geometry())


def test_empty_highlighted_field_needs_conscious_confirmation(queue, monkeypatch):
    app, env, console, dialog, target = queue
    asked = []
    monkeypatch.setattr("src.ui.admin_catalog.plain_question", lambda _p, title, text: asked.append(text) or QMessageBox.No)
    QTest.mouseClick(dialog.approve_button, Qt.LeftButton)
    app.processEvents()
    assert asked and "Palavras-chave" in asked[0] and "Autores" not in asked[0]
    assert env.storage.current_record(target).status == "REVISAO"
    monkeypatch.setattr("src.ui.admin_catalog.plain_question", lambda *_a: QMessageBox.Yes)
    QTest.mouseClick(dialog.approve_button, Qt.LeftButton)
    wait(app, lambda: not dialog._busy and not console._tasks)
    approved = env.storage.current_record(target)
    assert approved.status == "ATIVO" and approved.palavras_chave == [] and common.field_notes(approved) == {}
    # Reprocessar não desfaz a decisão nem recoloca alertas.
    working, changes = env.service.preview_reextract(approved)
    assert working.palavras_chave == [] and working.status == "ATIVO"
    assert all(change["situacao"] in {"manual", "igual"} for change in changes)


def test_correction_is_kept_after_reprocessing(queue):
    app, env, console, dialog, target = queue
    dialog.fields["palavras_chave"].setText("Gestão de estoque; Logística")
    QTest.mouseClick(dialog.save_later_button, Qt.LeftButton)
    wait(app, lambda: not dialog._busy and not console._tasks)
    saved = env.storage.current_record(target)
    assert saved.status == "REVISAO" and "palavras_chave" not in common.field_notes(saved)
    working, _changes = env.service.preview_reextract(saved)
    env.service.apply_reextract(saved, working)
    again = env.storage.current_record(target)
    assert again.palavras_chave == ["Gestão de estoque", "Logística"] and "palavras_chave" not in common.field_notes(again)
    assert again.status == "REVISAO"  # só a biblioteca encerra a revisão
