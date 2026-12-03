"""Regressões de consistência, diagnóstico e exportação da candidata."""

import csv
import errno
import json
from types import SimpleNamespace

import pytest

from src.models.tcc import Tcc
from src.services import diagnostics
from src.services.authentication import LocalAuthenticationProvider
from src.services.catalog_export import export_inventory
from src.services.hash_service import compute_sha256
from src.services.integrity_service import LibraryIntegrityService
from src.services.log_service import LogService
from src.services.settings_service import SettingsService
from src.services.spreadsheet import spreadsheet_text
from src.storage import shared_file
from src.storage.local_storage import LocalFolderStorage
from src.ui.admin_logs import export_csv
from src.ui.admin_trash import export_old_items


def test_csv_reports_preserve_fields_and_neutralize_formula_cells(tmp_path):
    marker = "  =2+3"
    record = Tcc("sintetico", titulo=marker, resumo="Descrição\n @SOMA(A1)")
    service = SimpleNamespace(storage=SimpleNamespace(root=tmp_path / "acervo" / "TCCs"),
                              refresh=lambda: [record], invalid_records=[])
    files = [tmp_path / name for name in ("inventario.csv", "historico.csv", "lixeira.csv")]
    assert export_inventory(service, SimpleNamespace(role="ADMIN"), files[0]) == 1
    assert export_csv(files[1], [{"tccTitle": marker, "details": "ação; revisão", "durationSeconds": 0}]) == 1
    assert export_old_items(files[2], [{"titulo": marker, "removido_em_utc": "2000-01-01T00:00:00+00:00"}], 1) == 1
    rows = []
    for path, separator in zip(files, (";", ",", ";")):
        assert path.read_bytes().startswith(b"\xef\xbb\xbf")
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows.append(next(csv.DictReader(handle, delimiter=separator)))
    assert rows[0]["Título"] == rows[1]["tccTitle"] == rows[2]["titulo"] == "'" + marker
    assert rows[0]["Resumo"] == "'" + record.resumo
    assert rows[1]["details"] == "ação; revisão" and rows[1]["durationSeconds"] == "0"
    assert spreadsheet_text("Descrição\nnormal") == "Descrição\nnormal"


def test_failed_fsync_releases_new_lock(tmp_path, monkeypatch):
    target = tmp_path / "catalog"
    with monkeypatch.context() as patch:
        def disk_full(_descriptor):
            raise OSError(errno.ENOSPC, "disco sintético sem espaço")

        patch.setattr(shared_file.os, "fsync", disk_full)
        with pytest.raises(OSError, match="sem espaço"), shared_file.shared_file_lock(target):
            pytest.fail("lock incompleto não pode conceder escrita")
    assert not (tmp_path / "catalog.lock").exists()
    with shared_file.shared_file_lock(target):
        assert (tmp_path / "catalog.lock").is_file()


def test_course_move_recovers_metadata_after_rename(tmp_path, monkeypatch):
    root = tmp_path / "TCCs"
    folder = root / "DSM" / "sintetico"
    folder.mkdir(parents=True)
    original = folder / "document.pdf"
    original.write_bytes(b"%PDF-1.7 teste de integridade")
    digest = compute_sha256(original)
    record = Tcc("sintetico", titulo="Teste", curso="DSM", sha256=digest,
                 referencia_documento="DSM/sintetico/document.pdf")
    (folder / "metadata.json").write_text(json.dumps(record.to_dict()), encoding="utf-8")
    storage = LocalFolderStorage(root)
    updated = storage.current_record(record)
    updated.curso = "ADS"
    with monkeypatch.context() as patch:
        def interrupted(_tcc):
            raise KeyboardInterrupt  # queda do processo: nenhum desfazer é executado

        patch.setattr(storage, "_write_metadata", interrupted)
        with pytest.raises(KeyboardInterrupt):
            storage.update_tcc(updated)
    assert not folder.exists()
    assert storage.pending_operations()[0]["situacao"] == "movida"
    assert storage.recover_operations()[0]["resultado"] == "concluida"
    assert not storage.pending_operations()
    restored = storage.list_tccs(strict=True)[0]
    assert restored.curso == "ADS" and compute_sha256(root / restored.referencia_documento) == digest


@pytest.mark.parametrize("step", ["_rename_same_volume", "_write_metadata"])
def test_failed_course_move_is_undone_without_stale_journal(tmp_path, monkeypatch, step):
    root = tmp_path / "TCCs"
    folder = root / "DSM" / "sintetico"
    folder.mkdir(parents=True)
    (folder / "document.pdf").write_bytes(b"%PDF-1.7 teste de integridade")
    record = Tcc("sintetico", titulo="Teste", curso="DSM", sha256=compute_sha256(folder / "document.pdf"),
                 referencia_documento="DSM/sintetico/document.pdf")
    (folder / "metadata.json").write_text(json.dumps(record.to_dict()), encoding="utf-8")
    storage = LocalFolderStorage(root)
    updated = storage.current_record(record)
    updated.curso = "ADS"

    def blocked(*_args):
        raise PermissionError("documento aberto por outro leitor")

    with monkeypatch.context() as patch:
        patch.setattr(storage, step, blocked)
        with pytest.raises(PermissionError):
            storage.update_tcc(updated)
    assert not storage.pending_operations()
    kept = storage.list_tccs(strict=True)[0]
    assert kept.curso == "DSM" and (root / kept.referencia_documento).is_file()
    kept.curso = "ADS"
    storage.update_tcc(kept)
    assert storage.list_tccs(strict=True)[0].curso == "ADS" and not storage.pending_operations()


def test_integrity_identifies_staging_and_invalid_model_without_writing(tmp_path):
    root = tmp_path / "TCCs"
    folder = root / "sintetico"
    folder.mkdir(parents=True)
    metadata = folder / "metadata.json"
    metadata.write_text('{"id":"sintetico","autores":"campo inválido"}', encoding="utf-8")
    stage = tmp_path / "Dados" / "importacoes-preparo" / "preparo-sintetico"
    stage.mkdir(parents=True)
    issues = LibraryIntegrityService(root).scan().issues
    assert {issue.type for issue in issues} == {"METADATA_INVALIDO", "PREPARO_PENDENTE"}
    assert all(issue.guidance for issue in issues)
    assert stage.is_dir() and "campo inválido" in metadata.read_text(encoding="utf-8")


def test_probe_does_not_create_library_and_report_uses_allowlist(tmp_path):
    library = tmp_path / "biblioteca-inexistente"
    assert not SettingsService.test_library_root(library)["ok"]
    assert not library.exists()
    access = {"root": {"readable": True, "writable": False, "raw": "conteúdo privado"}}
    report = diagnostics.shareable_report(access, SimpleNamespace(total=1, issues=["texto sensível"]), True)
    assert "Build:" in report and "Raiz: leitura OK, escrita falha" in report
    assert "conteúdo privado" not in report and "texto sensível" not in report


def test_inaccessible_deployment_file_does_not_select_default_root(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    path.write_text("{}", encoding="utf-8")

    def inaccessible(_path):
        raise PermissionError("acesso simulado negado")

    monkeypatch.setattr("src.services.settings_service.read_shared_text", inaccessible)
    fallback = tmp_path / "default"
    with pytest.raises(RuntimeError, match="configuração de implantação"):
        SettingsService(path, fallback).load()
    assert not fallback.exists()


def test_student_gate_rejects_admin_credentials_even_when_valid():
    from src.models.user import User

    digest, salt = LocalAuthenticationProvider.hash_password("SenhaSintetica19")
    administrator = User(id="admin-sintetico", ra="", nome="QA", email_institucional="qa@example.invalid",
                         password_hash=digest, password_salt=salt, role="ADMIN")
    users = SimpleNamespace(find=lambda _identifier: administrator, find_admin=lambda _identifier: administrator)
    auth = LocalAuthenticationProvider(users)
    assert auth.authenticate_student("qa@example.invalid", "SenhaSintetica19") is None
    assert auth.authenticate_admin("qa@example.invalid", "SenhaSintetica19").role == "ADMIN"


def test_history_cursor_keeps_equal_timestamps_across_pages(tmp_path):
    from datetime import datetime, timezone

    day = datetime.now(timezone.utc).astimezone().date()
    stamp = datetime.now(timezone.utc).isoformat()
    root = tmp_path / stamp[:10]
    root.mkdir()
    for name in ("cliente-a", "cliente-b"):
        (root / (name + ".jsonl")).write_text("".join(
            json.dumps({"timestampUtc": stamp, "eventType": f"{name}-{number}"}) + "\n"
            for number in range(2)
        ), encoding="utf-8")
    logs = LogService(tmp_path)
    current, more = logs.read_period(day, day, max_rows=2)
    assert more
    older, more = logs.read_period(day, day, max_rows=2, before=logs.last_period_cursor)
    assert not more
    assert len({row["eventType"] for row in current + older}) == 4


def test_brazilian_surnames_with_common_suffixes_are_accepted():
    from src.services.metadata.classify import looks_like_person_name

    for name in ("Mariana Nascimento", "Lucas Sacramento", "Helena Camões", "Rafael Sarmento"):
        assert looks_like_person_name(name)


def test_import_dialog_cancels_through_cancel_event_without_dereferencing_worker():
    import threading
    from PySide6.QtWidgets import QApplication
    from src.ui.import_dialog import ImportDialog

    app = QApplication.instance() or QApplication([])

    service = SimpleNamespace(
        active_courses=lambda: ["ADS"],
        storage=None,
    )
    dialog = ImportDialog(service, SimpleNamespace(role="ADMIN"))
    dialog._cancel_event = threading.Event()
    dialog.worker = SimpleNamespace(cancel=lambda: (_ for _ in ()).throw(RuntimeError("worker já liberado")))
    dialog.cancel()
    assert dialog._cancel_event.is_set()
    dialog.force_close()
    assert dialog._closing_for_session
    dialog.deleteLater()
    app.processEvents()


def test_empty_docx_without_paragraphs_or_tables_is_rejected(tmp_path):
    from docx import Document
    from src.services.document_handlers import DocxDocumentHandler

    path = tmp_path / "vazio.docx"
    Document().save(path)
    with pytest.raises(ValueError, match="DOCX inválido"):
        DocxDocumentHandler().validate(path)


def test_docx_with_text_only_in_content_controls_is_accepted(tmp_path):
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from src.services.document_handlers import DocxDocumentHandler

    path = tmp_path / "controle.docx"
    document = Document()
    document.element.body.insert(0, parse_xml(
        f"<w:sdt {nsdecls('w')}><w:sdtContent><w:p><w:r><w:t>Texto</w:t></w:r></w:p></w:sdtContent></w:sdt>"))
    document.save(path)
    DocxDocumentHandler().validate(path)


def test_application_teardown_leaves_no_window_for_interpreter_exit(tmp_path):
    """Janelas vivas no atexit eram destruídas em ordem arbitrária e derrubavam o processo."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    script = tmp_path / "encerramento.py"
    script.write_text(
        "from PySide6.QtCore import QCoreApplication, QThreadPool\n"
        "from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QVBoxLayout\n"
        "from shiboken6 import isValid\n"
        "from src.main import close_application\n"
        "from src.ui.combo import SearchableComboBox\n"
        "from src.ui.workers import OperationWorker, connect_worker\n"
        "app = QApplication([])\n"
        "windows = [QDialog() for _ in range(20)]\n"
        "child = QDialog(windows[0])\n"
        "for window in windows:\n"
        "    QVBoxLayout(window).addWidget(QComboBox())\n"
        "    window.show()\n"
        "for window in windows[:8]:\n"
        "    combo = SearchableComboBox()\n"
        "    combo.addItems(['Todos', 'Curso A'])\n"
        "    window.layout().addWidget(combo)\n"
        "    combo._suggest('curso')  # cria a lista flutuante, que pertence ao QCompleter\n"
        "    app.processEvents()\n"
        "worker = OperationWorker(lambda: 1)\n"
        "connect_worker(worker.signals.completed, windows[1], windows.append)\n"
        "QThreadPool.globalInstance().start(worker)\n"
        "close_application(app)\n"
        "assert not any(isValid(w) for w in windows) and not isValid(child)\n"
        "assert QCoreApplication.instance() is None\n"
        "close_application(app)\n", encoding="utf-8")
    result = subprocess.run([sys.executable, str(script)], cwd=Path(__file__).parents[1], timeout=90, capture_output=True, text=True,
                            env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(Path(__file__).parents[1])))
    assert result.returncode == 0, result.stderr
