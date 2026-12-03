"""Etapas 05/06 — tela de importação em lote, Entrada e Lixeira (offscreen)."""
import os
import shutil
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from src.services.batch_import_service import CANCELADO, DUPLICADO, INTEGRADO, INVALIDO  # noqa: E402
from src.services.entry_sync_service import EntrySyncService  # noqa: E402
from src.services.library_paths import LibraryPaths  # noqa: E402
from src.services.metadata_extraction_service import MetadataExtractionService  # noqa: E402
from src.services.tcc_service import TccService  # noqa: E402
from src.storage.local_storage import LocalFolderStorage  # noqa: E402
from src.ui.import_dialog import ImportDialog  # noqa: E402
from tests import synthetic_docs as sd  # noqa: E402

ADMIN = SimpleNamespace(role="ADMIN", user_id="adm", ra="", nome="Equipe")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait(app, predicate, seconds=60):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        app.processEvents(); QTest.qWait(20)
    assert predicate()


@pytest.fixture
def lib(tmp_path, app):
    paths = LibraryPaths(tmp_path / "Library"); paths.ensure_structure()
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    storage.add_course("Gestão Empresarial"); storage.add_course("Análise e Desenvolvimento de Sistemas")
    # Extração na thread do worker usa o processo auxiliar do MuPDF, como no aplicativo.
    service = TccService(storage, Mock(), MetadataExtractionService())
    return SimpleNamespace(paths=paths, storage=storage, service=service, tmp=tmp_path)


def test_import_dialog_folder_course_progress_summary_and_retry(app, lib):
    folder = lib.tmp / "Lote"
    for index in range(3):
        sd.cover_tcc(folder / "2023GE" / f"t{index}.pdf", title=("SISTEMA FICTÍCIO", f"NÚMERO {index}"), filler_pages=0)
    (folder / "2023GE" / "antigo.doc").write_bytes(b"x")
    shutil.copy2(folder / "2023GE" / "t0.pdf", folder / "copia.pdf")
    dialog = ImportDialog(lib.service, ADMIN)
    dialog.resize(1000, 700); dialog.show()
    wait(app, lambda: dialog.course.count() == 2)
    dialog._add_paths([folder])
    assert len(dialog.rows) == 5 and dialog.group.count() == 3  # "—" + duas pastas
    assert not dialog.start_button.isEnabled() or dialog.course.currentText()
    dialog.course.setCurrentText("Gestão Empresarial")
    dialog.start()
    assert dialog.running and dialog.cancel_button.isEnabled() and not dialog.close_button.isEnabled()
    wait(app, lambda: not dialog.running)
    statuses = sorted(row["status"] for row in dialog.rows)
    assert statuses.count(INTEGRADO) == 3 and INVALIDO in statuses and DUPLICADO in statuses or statuses.count("DUPLICADO_LOTE") == 1
    assert "Concluído" in dialog.status.text() and "Integrados automaticamente: 3" in dialog.counters.text()
    assert all(row["course"] == "Gestão Empresarial" for row in dialog.rows)
    assert len(lib.storage.list_tccs()) == 3 and (folder / "copia.pdf").exists()
    dialog.failures_button.setChecked(True)
    visible = [index for index in range(dialog.table.rowCount()) if not dialog.table.isRowHidden(index)]
    assert visible and all(dialog.rows[index]["status"] in {INVALIDO, "ERRO", CANCELADO} for index in visible)
    dialog.force_close()


def test_import_dialog_requires_course_and_cancels_on_force_close(app, lib, monkeypatch):
    dialog = ImportDialog(lib.service, ADMIN)
    wait(app, lambda: dialog.course.count() == 2)
    dialog.course.setCurrentIndex(-1)
    sources = [sd.cover_tcc(lib.tmp / f"x{index}.pdf", title=("TESTE", f"ITEM {index}"), filler_pages=0) for index in range(4)]
    dialog._add_paths(sources)
    warned = []
    monkeypatch.setattr("src.ui.import_dialog.QMessageBox.warning", lambda *args, **kwargs: warned.append(args))
    dialog.start()
    assert warned and not dialog.running
    dialog.course.setCurrentText("Gestão Empresarial")
    dialog.start()
    dialog.force_close()  # sessão expirada: novas gravações param em ponto seguro
    wait(app, lambda: not dialog.running)
    assert all(row["status"] in {INTEGRADO, CANCELADO} for row in dialog.rows)
    assert len(lib.storage.list_tccs()) == sum(row["status"] == INTEGRADO for row in dialog.rows)
    assert all(path.exists() for path in sources)


def test_entry_mode_uses_groups_and_suggestions(app, lib):
    sd.cover_tcc(lib.paths.entry_root / "Gestão Empresarial" / "a.pdf", filler_pages=0)
    sd.cover_tcc(lib.paths.entry_root / "2021" / "b.pdf", title=("OUTRO", "TRABALHO"), filler_pages=0)
    entry = EntrySyncService(lib.service, lib.paths.entry_root, lib.paths.data_root / "import")
    dialog = ImportDialog(lib.service, ADMIN, entry_service=entry)
    wait(app, lambda: len(dialog.rows) == 2 and dialog.course.count() == 2)
    assert dialog.remove_entry.isVisible() is False or dialog.remove_entry.isChecked()
    dialog.apply_suggestions()
    courses = {row["group"]: row["course"] for row in dialog.rows}
    assert courses == {"Gestão Empresarial": "Gestão Empresarial", "2021": ""}  # nome de pasta só sugere
    dialog.rows = [row for row in dialog.rows if row["course"]]
    dialog.refresh_table()
    dialog.start()
    wait(app, lambda: not dialog.running)
    assert dialog.rows[0]["status"] == INTEGRADO
    assert not (lib.paths.entry_root / "Gestão Empresarial" / "a.pdf").exists()
    assert (lib.paths.entry_root / "2021" / "b.pdf").exists()


def test_trash_tab_shows_integrity_and_has_no_empty_button(app, lib, tmp_path):
    from src.ui.admin_trash import TrashTab, days_in_trash, export_old_items
    source = sd.cover_tcc(lib.tmp / "lix.pdf", filler_pages=0)
    lib.service.add(source, selected_course="Gestão Empresarial")
    tcc = lib.service.list()[0]
    lib.service.trash(tcc, ADMIN, "duplicado")
    (lib.paths.trash_root / tcc.id / "deletion_info.json").unlink()
    console = SimpleNamespace(service=lib.service, logger=SimpleNamespace(session=ADMIN), notify=lambda *_: None,
                              reload_catalog=lambda: None, reload_trash=lambda: None)
    console.task = lambda operation, completed, failed=None: completed(operation())
    tab = TrashTab(console)
    row = tab.table.records[0]
    assert row["integridade"] == "incompleto" and row["formato"] == "PDF" and days_in_trash(row) is None
    texts = [button.text().casefold() for button in tab.findChildren(QPushButton)]
    assert not any("esvaziar" in text or "excluir" in text for text in texts)
    report = tmp_path / "antigos.csv"
    assert export_old_items(report, tab.table.records, 0) == 0  # data desconhecida não entra como "antiga"
