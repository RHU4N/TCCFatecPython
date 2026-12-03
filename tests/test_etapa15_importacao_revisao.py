"""Etapa 15 — Aceite prático, importação assíncrona e revisão contínua (100% sintético, offscreen)."""
import os
import threading
import time
from types import SimpleNamespace

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from src.services.batch_import_service import CANCELADO, INTEGRADO, INVALIDO, REVISAO  # noqa: E402
from src.services.hash_service import compute_sha256  # noqa: E402
from src.services.library_paths import LibraryPaths  # noqa: E402
from src.services.log_service import LogService  # noqa: E402
from src.services.metadata_extraction_service import MetadataExtractionService  # noqa: E402
from src.services.settings_service import AppSettings, SettingsService  # noqa: E402
from src.services.tcc_service import TccService  # noqa: E402
from src.services.user_repository import UserRepository  # noqa: E402
from src.storage.local_storage import LocalFolderStorage  # noqa: E402
from src.ui.admin_console import AdminConsole  # noqa: E402
from src.ui.main_window import MainWindow  # noqa: E402
from tests import synthetic_docs as sd  # noqa: E402

ADMIN = SimpleNamespace(role="ADMIN", user_id="adm-15", ra="", nome="Equipe Biblioteca", email="bib@example.invalid")
STUDENT = SimpleNamespace(role="STUDENT", user_id="alu-15", ra="260150", nome="Aluno Sintético", email="alu@aluno.cps.sp.gov.br")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait(app, predicate, seconds=40):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        QTest.qWait(15)
    assert predicate(), "Operação assíncrona excedeu o tempo esperado"


def _make_blank_text_pdf(path):
    doc = pymupdf.open()
    doc.new_page()
    doc.save(path)
    doc.close()
    return path


def _make_env(tmp_path):
    paths = LibraryPaths(tmp_path / "Library")
    paths.ensure_structure()
    settings = AppSettings(str(paths.library_root))
    config = SettingsService(tmp_path / "App" / "Data" / "settings.json", paths.library_root)
    config.save(settings)
    users = UserRepository(paths.users_path, paths.courses_path)
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    storage.add_course("Gestão Empresarial")
    storage.add_course("Análise e Desenvolvimento de Sistemas")
    logger = LogService(paths.logs_root, ADMIN)
    service = TccService(storage, logger, MetadataExtractionService())
    return SimpleNamespace(paths=paths, settings=settings, config=config, users=users,
                           storage=storage, logger=logger, service=service, tmp=tmp_path)


def test_review_while_importing_concurrently_without_duplicates_or_lost_edits(app, tmp_path, monkeypatch):
    env = _make_env(tmp_path)
    # 1 documento para revisão logo no início + 2 completos com barreira controlada após o item 1
    rev1 = _make_blank_text_pdf(tmp_path / "doc_revisao_1.pdf")
    ok1 = sd.cover_tcc(tmp_path / "doc_ok_1.pdf", title=("SISTEMA SINTÉTICO", "CONCORRENTE A"), date="2025", filler_pages=0)
    rev2 = _make_blank_text_pdf(tmp_path / "doc_revisao_2.pdf")
    ok2 = sd.cover_tcc(tmp_path / "doc_ok_2.pdf", title=("SISTEMA SINTÉTICO", "CONCORRENTE B"), date="2025", filler_pages=0)

    first_committed = threading.Event()
    release_batch = threading.Event()
    original_commit = env.service.commit_prevalidated
    original_prepare = env.service.prepare_metadata

    def tracked_commit(source, digest, extracted, ident=None):
        result = original_commit(source, digest, extracted, ident=ident)
        if result.status == "REVISAO":
            first_committed.set()
        return result

    def paced_prepare(source, selected_course="", **data):
        if str(source).endswith("doc_ok_1.pdf"):
            assert release_batch.wait(timeout=15), "Lote não foi liberado a tempo"
        return original_prepare(source, selected_course, **data)

    monkeypatch.setattr(env.service, "commit_prevalidated", tracked_commit)
    monkeypatch.setattr(env.service, "prepare_metadata", paced_prepare)

    window = MainWindow(env.service, env.logger, ADMIN, env.settings, env.config, env.users)
    opened_viewer_ids = []
    monkeypatch.setattr(window, "open", lambda tcc, details=None: opened_viewer_ids.append(tcc.id))
    console = AdminConsole(env.service, env.logger, env.users, env.settings, env.config, window)
    console.show()
    wait(app, lambda: not console._tasks)

    dialog = console.open_import()
    wait(app, lambda: dialog.course.count() == 2 and not dialog._course_tasks)

    dialog._add_paths([rev1, ok1, rev2, ok2])
    dialog.course.setCurrentText("Gestão Empresarial")
    dialog.start()

    wait(app, lambda: first_committed.is_set() and dialog.progress.value() >= 1)
    assert dialog.running
    # Impedir dois lotes concorrentes na mesma sessão enquanto a importação está rodando
    same_dialog = console.open_import()
    assert same_dialog is dialog
    assert dialog.background_button.isEnabled()
    assert dialog.review_button.isEnabled()

    # Operador envia importação para segundo plano e vê banners agrupados não bloqueantes
    dialog.continue_in_background()
    assert not dialog.isVisible() and dialog.running
    assert console.import_banner.isVisible()
    assert console.review_banner.isVisible()
    assert "aguarda" in console.review_banner_label.text()

    # Abre Central de Revisão ENQUANTO a importação continua aguardando/em curso
    review = console.open_review_queue()
    assert review.isVisible()
    assert not console.review_banner.isVisible()
    assert review.import_status_banner.isVisible()

    # Confere destaque somente nos campos com problema e ausência de erro em curso
    assert review.fields["titulo"].property("attention") == "true"
    assert review.fields["autores"].property("attention") == "true"
    assert review.fields["ano"].property("attention") == "true"
    assert review.course.property("attention") == "false"

    # Inicia edição de rev1 -> simula chegada de outros itens na fila sem perder edição em andamento
    review.fields["titulo"].setText("Título Revisado Durante Importação")
    review.fields["autores"].setText("Autora Sintética Um")
    review.fields["ano"].setText("2025")
    assert review._dirty and review.approve_button.text() == "Corrigir e aprovar"

    # Abre o documento a partir da fila sem perder edições nem fechar a revisão
    QTest.mouseClick(review.open_doc_button, Qt.LeftButton)
    assert opened_viewer_ids == [review.current_tcc().id]
    assert review.isVisible() and review._dirty
    assert review.fields["titulo"].text() == "Título Revisado Durante Importação"

    # Libera o restante da importação concorrente; enquanto edita ou após aprovar, sem duplicidade!
    review.sync_queue()
    assert review.fields["titulo"].text() == "Título Revisado Durante Importação"  # edição preservada!

    # Aprova rev1 enquanto batch está sendo liberado
    release_batch.set()
    QTest.mouseClick(review.approve_button, Qt.LeftButton)
    wait(app, lambda: not review._busy and not console._tasks and not dialog.running)

    # Verifica resultado final no catálogo: 4 documentos únicos (sem duplicidade), rev1 ATIVO e rev2 ainda REVISAO
    all_tccs = env.service.list()
    assert len(all_tccs) == 4
    rev1_record = next(item for item in all_tccs if item.titulo == "Título Revisado Durante Importação")
    assert rev1_record.status == "ATIVO"
    assert any(item.status == "REVISAO" for item in all_tccs)

    # STUDENT vê o aprovado + os 2 completos, mas NÃO vê o ainda em REVISAO
    visible_student = [t for t in env.service.list() if t.status == "ATIVO"]
    assert len(visible_student) == 3
    pending_record = next(item for item in all_tccs if item.status == "REVISAO")
    with pytest.raises(PermissionError):
        env.service.open_for_viewer(pending_record, STUDENT)

    # Fila persistente sobrevive a reinício completo (nova instância do serviço)
    reloaded_storage = LocalFolderStorage(env.paths.tcc_root, env.paths.courses_path, env.paths.trash_root)
    reloaded_service = TccService(reloaded_storage, env.logger, MetadataExtractionService())
    assert sum(1 for item in reloaded_service.list() if item.status == "REVISAO") == 1
    assert any(item.id == rev1_record.id and item.status == "ATIVO" for item in reloaded_service.list())

    # Audit log contém TCC_REVIEWED
    assert any(ev.get("eventType") == "TCC_REVIEWED" and ev.get("tccId") == rev1_record.id for ev in env.logger.read())

    review.force_close()
    console.force_close()
    window._end_session("TEST_END")
    window.close()


def test_review_save_for_later_conflict_reprocess_archive_and_trash(app, tmp_path, monkeypatch):
    env = _make_env(tmp_path)
    pdf_a = _make_blank_text_pdf(tmp_path / "a_rev.pdf")
    pdf_b = _make_blank_text_pdf(tmp_path / "b_rev.pdf")
    digest_a = compute_sha256(pdf_a)
    env.service.add(pdf_a, selected_course="Gestão Empresarial")
    env.service.add(pdf_b, selected_course="Gestão Empresarial")

    console = AdminConsole(env.service, env.logger, env.users, env.settings, env.config)
    console.show()
    wait(app, lambda: not console._tasks)
    review = console.open_review_queue()
    assert len(review.pending()) == 2

    # 1. Salvar para revisar depois mantém REVISAO e edições
    first_id = review.current_tcc().id
    review.fields["titulo"].setText("Rascunho Salvo")
    QTest.mouseClick(review.save_later_button, Qt.LeftButton)
    wait(app, lambda: not review._busy and not console._tasks)
    first_after = next(t for t in env.service.list() if t.id == first_id)
    assert first_after.status == "REVISAO"
    assert first_after.titulo == "Rascunho Salvo"

    # 2. Reprocessar a partir da fila preserva campo manual
    review.fields["autores"].setText("Autora Manualmente Definida")
    QTest.mouseClick(review.save_later_button, Qt.LeftButton)
    wait(app, lambda: not review._busy and not console._tasks)
    first_reloaded = next(t for t in env.service.list() if t.id == first_id)
    working, _changes = env.service.preview_reextract(first_reloaded)
    env.service.apply_reextract(first_reloaded, working)
    assert first_reloaded.titulo == "Rascunho Salvo" and first_reloaded.autores == ["Autora Manualmente Definida"]

    # 3. Conflito concorrente ao aprovar é detectado e recarrega dados do disco sem sobrescrever
    review.reload(select_id=first_id)
    other_storage = LocalFolderStorage(env.paths.tcc_root, env.paths.courses_path, env.paths.trash_root)
    other_tcc = next(t for t in other_storage.list_tccs() if t.id == first_id)
    other_tcc.titulo = "Alterado por Outro Admin"
    other_storage.update_tcc(other_tcc)

    notices = []
    monkeypatch.setattr("src.ui.admin_catalog.plain_notice", lambda _p, title, msg, *_a: notices.append((title, msg)))
    review.fields["titulo"].setText("Minha Edição Atrasada")
    review.fields["ano"].setText("2025")
    QTest.mouseClick(review.approve_button, Qt.LeftButton)
    wait(app, lambda: not review._busy and not console._tasks)
    assert notices and "externamente" in notices[0][0].casefold()
    assert review.fields["titulo"].text() == "Alterado por Outro Admin"

    # 4. Arquivar e enviar para Lixeira pela revisão (sem exclusão permanente)
    monkeypatch.setattr("src.ui.admin_catalog.plain_question", lambda *_a, **_k: QMessageBox.Yes)
    QTest.mouseClick(review.archive_button, Qt.LeftButton)
    wait(app, lambda: not console._tasks)
    archived = next(t for t in env.service.list() if t.id == first_id)
    assert archived.status == "ARQUIVADO"
    assert env.storage.get_document_source(archived).exists()

    remaining_rev = next(t for t in env.service.list() if t.status == "REVISAO")
    review.reload(select_id=remaining_rev.id)
    monkeypatch.setattr("src.ui.admin_catalog.plain_text_prompt", lambda *_a, **_k: ("Teste Lixeira", True))
    QTest.mouseClick(review.trash_button, Qt.LeftButton)
    wait(app, lambda: not console._tasks)
    trashed = env.service.list_trash(ADMIN)
    assert len(trashed) == 1 and trashed[0]["trash_id"] == remaining_rev.id
    restored = env.service.restore_from_trash(remaining_rev.id, ADMIN)
    assert restored.id == remaining_rev.id and compute_sha256(env.storage.get_document_source(restored))

    assert compute_sha256(pdf_a) == digest_a
    review.force_close()
    console.force_close()


def test_batch_failure_cancel_retry_and_session_expiry_stops_background_import(app, tmp_path, monkeypatch):
    env = _make_env(tmp_path)
    bad = tmp_path / "legado.doc"
    bad.write_bytes(b"doc")
    docs = [sd.cover_tcc(tmp_path / f"item_{i}.pdf", title=("TRABALHO SINTÉTICO", f"PARTE {i}"), date="2024", filler_pages=0)
            for i in range(4)]

    # 1. Falha individual + cancelamento + Tentar novamente somente no pendente/cancelado
    first_done = threading.Event()
    release = threading.Event()
    original_prepare = env.service.prepare_metadata

    def slowed_prepare(source, selected_course="", **data):
        if not first_done.is_set() and str(source).endswith("item_1.pdf"):
            first_done.set()
            release.wait(timeout=15)
        return original_prepare(source, selected_course, **data)

    monkeypatch.setattr(env.service, "prepare_metadata", slowed_prepare)

    console = AdminConsole(env.service, env.logger, env.users, env.settings, env.config)
    console.show()
    wait(app, lambda: not console._tasks)

    dialog = console.open_import()
    wait(app, lambda: dialog.course.count() == 2 and not dialog._course_tasks)
    dialog._add_paths([bad, *docs])
    dialog.course.setCurrentText("Gestão Empresarial")
    dialog.start()

    wait(app, lambda: first_done.is_set())
    dialog.cancel()
    release.set()
    wait(app, lambda: not dialog.running)

    assert dialog.rows[0]["status"] == INVALIDO
    assert any(row["status"] == CANCELADO for row in dialog.rows)
    saved_before_retry = len(env.service.list())
    assert saved_before_retry >= 1

    # Retenta apenas falhos/cancelados (não duplica os já salvos)
    assert dialog.retry_button.isEnabled()
    dialog.retry()
    wait(app, lambda: not dialog.running)
    assert len(env.service.list()) == 4
    assert sum(row["status"] == INTEGRADO for row in dialog.rows) == 4
    assert sum(row["status"] == INVALIDO for row in dialog.rows) == 1

    dialog.accept()
    console.force_close()

    # 2. Expiração de sessão com janela de importação OCULTA em segundo plano
    extra_docs = [sd.cover_tcc(tmp_path / f"exp_{i}.pdf", title=("EXPIRA SINTÉTICO", f"DOC {i}"), date="2024", filler_pages=0)
                  for i in range(4)]
    gate_started = threading.Event()
    gate_release = threading.Event()

    def expire_prepare(source, selected_course="", **data):
        res = original_prepare(source, selected_course, **data)
        if not gate_started.is_set():
            gate_started.set()
            gate_release.wait(timeout=15)
        return res

    monkeypatch.setattr(env.service, "prepare_metadata", expire_prepare)

    window = MainWindow(env.service, env.logger, ADMIN, env.settings, env.config, env.users)
    console2 = AdminConsole(env.service, env.logger, env.users, env.settings, env.config, window)
    console2.show()
    wait(app, lambda: not console2._tasks)
    imp2 = console2.open_import()
    wait(app, lambda: imp2.course.count() == 2 and not imp2._course_tasks)
    imp2._add_paths(extra_docs)
    imp2.course.setCurrentText("Análise e Desenvolvimento de Sistemas")
    imp2.start()

    wait(app, lambda: gate_started.is_set())
    imp2.continue_in_background()
    assert not imp2.isVisible() and imp2.running

    # Fecha filhos como ocorre na expiração por inatividade/logout -> mesmo oculto, cancela e para em ponto seguro!
    window._close_children()
    gate_release.set()
    wait(app, lambda: not imp2.running)

    assert not console2._session_active
    assert any(row["status"] == CANCELADO for row in imp2.rows)
    assert len(env.service.list()) < 8
    window._end_session("TEST_END")
    window.close()


def test_grouped_review_banner_evidence_helpers_dedup_and_entry_session_stop(app, tmp_path, monkeypatch):
    from src.models.tcc import Tcc
    from src.services.batch_import_service import DUPLICADO, ImportOutcome, ImportRequest
    from src.services.entry_sync_service import EntrySyncService
    from src.ui.admin_common import extraction_evidence_rows, field_attention

    # 1. Evidências e atenção por campo em português simples (inclui divergência de curso + sugestão)
    tcc_hint = Tcc(
        id="tcc-ev-1",
        titulo="",
        autores=["Autora Exemplo"],
        curso="Gestão Empresarial",
        orientador="",
        ano="2025",
        evidencias_metadados={
            "titulo": {"situacao": "rejeitado", "aceito": False, "motivo": "Texto da capa impreciso",
                       "valor_sugerido": "Sistema Fictício Sugerido", "pagina": 1, "evidencia": "CAPA"},
            "curso": {"situacao": "aceito", "aceito": True,
                      "divergencia": "O documento menciona outro curso: Análise e Desenvolvimento de Sistemas"},
            "ano": {"situacao": "aceito", "aceito": True, "pagina": 1, "evidencia": "Cotia, 2025"},
        },
    )
    att = field_attention(tcc_hint)
    assert "titulo" in att and "curso" in att and "ano" not in att
    ev_rows = extraction_evidence_rows(tcc_hint)
    title_ev = next(r for r in ev_rows if r["field"] == "titulo")
    assert title_ev["status"] == "Sugestão para conferência" and title_ev["page"] == "Página 1"
    assert title_ev["suggested"] == "Sistema Fictício Sugerido"

    # 2. Notificações agrupadas no banner (sem popups em cascata) + contador na CatalogTab/nav
    env = _make_env(tmp_path)
    rev_src = _make_blank_text_pdf(tmp_path / "r1.pdf")
    rev_src2 = _make_blank_text_pdf(tmp_path / "r2.pdf")
    r1 = env.service.add(rev_src, selected_course="Gestão Empresarial")
    r2 = env.service.add(rev_src2, selected_course="Gestão Empresarial")

    popups = []
    monkeypatch.setattr("PySide6.QtWidgets.QMessageBox.information", lambda *a, **k: popups.append(a))
    console = AdminConsole(env.service, env.logger, env.users, env.settings, env.config)
    console.show()
    wait(app, lambda: not console._tasks)
    assert "2" in console.catalog_tab.review_button.text()
    assert "2 rev." in console.nav.item(0).text()

    console._on_import_item_processed(ImportOutcome(ImportRequest(rev_src, "Gestão Empresarial"), REVISAO, tcc_id=r1.id))
    console._on_import_item_processed(ImportOutcome(ImportRequest(rev_src2, "Gestão Empresarial"), REVISAO, tcc_id=r2.id))
    assert console.review_banner.isVisible()
    assert console.review_banner_label.text().startswith("2 documentos aguardam revisão")
    assert not popups

    # 3. Deduplicação preservada mesmo após aprovação de item já importado
    dialog = console.open_import()
    wait(app, lambda: dialog.course.count() == 2 and not dialog._course_tasks)
    # Aprova r1 antes de tentar importar cópia com mesmo SHA-256
    env.service.update(r1, {
        "titulo": "Documento Aprovado Primeiro",
        "autores": ["Autor Exemplo"],
        "curso": "Gestão Empresarial",
        "ano": "2025",
    }, mark_reviewed=True)
    dialog._add_paths([rev_src])
    dialog.course.setCurrentText("Gestão Empresarial")
    dialog.start()
    wait(app, lambda: not dialog.running)
    assert dialog.rows[0]["status"] == DUPLICADO
    assert sum(1 for item in env.service.list() if item.sha256 == r1.sha256) == 1
    dialog.accept()
    console.force_close()

    # 4. EntrySyncService.run_requests interrompe com segurança quando is_session_valid=False
    e1 = sd.cover_tcc(env.paths.entry_root / "Gestão Empresarial" / "e1.pdf", title=("ENTRADA UM",), date="2024", filler_pages=0)
    e2 = sd.cover_tcc(env.paths.entry_root / "Gestão Empresarial" / "e2.pdf", title=("ENTRADA DOIS",), date="2024", filler_pages=0)
    entry_svc = EntrySyncService(env.service, env.paths.entry_root, env.paths.data_root / "import")
    calls = 0

    def check_session():
        nonlocal calls
        calls += 1
        return calls <= 2  # permite apenas início antes de expirar

    reqs = [ImportRequest(e1, "Gestão Empresarial", "Gestão Empresarial", True),
            ImportRequest(e2, "Gestão Empresarial", "Gestão Empresarial", True)]
    summary = entry_svc.run_requests(ADMIN, reqs, is_session_valid=check_session)
    assert any(out.status == CANCELADO for out in summary.outcomes)
    assert any(p.exists() for p in (e1, e2))

