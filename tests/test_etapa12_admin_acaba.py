"""Etapa 12 tests: simplified ADMIN onboarding, offline recovery, visual consistency and audit fixes."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from src.models.tcc import Tcc
from src.models.user import User
from src.services.admin_recovery import AdminRecoveryService
from src.services.authentication import LocalAuthenticationProvider, SessionContext
from src.services.diagnostics import sanitize as sanitize_diag
from src.services.log_service import LogService
from src.services.login_throttle import LoginThrottle, LoginThrottled
from src.services.password_recovery import PasswordRecovery
from src.services.settings_service import AppSettings, SettingsService
from src.services.tcc_service import TccService
from src.services.user_repository import BootstrapAlreadyCompleted, BootstrapBlocked, UserRepository
from src.storage.local_storage import LocalFolderStorage
from src.ui.admin_console import AdminConsole
from src.ui.admin_courses import CourseDialog
from src.ui.admin_logs import LogsTab
from src.ui.admin_users import CodeDialog, UserDialog
from src.ui.login_dialog import LoginDialog
from src.ui.main_window import MainWindow
from src.ui.metadata_dialog import MetadataDialog
from src.ui.password_dialogs import (
    AdminRecoveryDialog,
    AdminRecoveryKeyDialog,
    ChangePasswordDialog,
    RecoveryDialog,
)
from src.ui.styles import apply_theme
from src.ui.viewer_view import Viewer


def _app():
    return QApplication.instance() or QApplication([])


def _wait(predicate, timeout=15.0):
    app = _app()
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        QTest.qWait(10)
    assert predicate(), "Operação assíncrona não terminou dentro do prazo."


def _make_library(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    settings = AppSettings(library_root=str(root))
    paths = settings.paths
    paths.ensure_structure()
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    storage.add_course("DSM")
    storage.add_course("GE")
    users = UserRepository(paths.users_path, courses_path=paths.courses_path)
    throttle = LoginThrottle()
    auth = LocalAuthenticationProvider(users, throttle=throttle)
    admin_recovery = AdminRecoveryService(
        users,
        logger=LogService(paths.logs_root),
        throttle=throttle,
    )
    settings_service = SettingsService(root.parent / "App" / "Data" / "settings.json", paths.library_root)
    settings_service.save(settings)
    return paths, storage, users, auth, throttle, admin_recovery, settings, settings_service


def _logger_factory(paths):
    return lambda session: LogService(paths.logs_root, session)


def _all_log_text(logs_root: Path) -> str:
    if not logs_root.exists():
        return ""
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in logs_root.rglob("*.jsonl"))


def test_bootstrap_admin_email_and_password_only_with_arbitrary_domain(tmp_path: Path):
    _app()
    paths, _storage, users, auth, _throttle, _admin_recovery, _settings, _ss = _make_library(tmp_path / "Library")
    assert users.needs_bootstrap() is True

    dialog = LoginDialog(auth, users, _logger_factory(paths))
    dialog.show()
    _wait(lambda: not dialog._busy)
    assert dialog.mode == "bootstrap"
    assert dialog.ra.isHidden()
    assert dialog.name.isHidden()
    assert not hasattr(dialog, "course")
    assert dialog.confirm.isHidden()
    assert not dialog.email.isHidden()
    assert not dialog.password.isHidden()

    dialog.email.setText("acervo@organizacao-exemplo.org")
    dialog.password.setText("Biblioteca#2026")
    dialog.submit()
    _wait(lambda: not dialog._busy)

    assert dialog.mode == "bootstrap_key"
    plain_key = dialog.recovery_key_value
    assert len(plain_key.replace("-", "")) == 24
    assert dialog._pending_session is not None
    assert dialog._pending_session.role == "ADMIN"
    assert dialog._pending_session.email == "acervo@organizacao-exemplo.org"
    assert dialog._pending_session.ra == ""

    dialog.submit()
    assert dialog.result() == QDialog.Accepted
    assert dialog.session is not None
    assert dialog.session.email == "acervo@organizacao-exemplo.org"
    assert users.needs_bootstrap() is False

    # No fake RA invented on disk
    admin_user = next(u for u in users.list() if u.email_institucional == "acervo@organizacao-exemplo.org")
    assert admin_user.ra == ""
    assert admin_user.nome == ""
    assert admin_user.role == "ADMIN"

    # Store contains hashed recovery key only
    rec_raw = json.loads((paths.accounts_root / "admin_recovery.json").read_text(encoding="utf-8"))
    assert rec_raw["key_hash"] and rec_raw["key_salt"]
    assert plain_key not in json.dumps(rec_raw)
    assert plain_key.replace("-", "") not in json.dumps(rec_raw)
    dialog.close()


def test_bootstrap_protection_stays_locked_and_refuses_corrupt_or_missing_stores(tmp_path: Path):
    _app()
    paths, _storage, users, _auth, _throttle, admin_recovery, _settings, _ss = _make_library(tmp_path / "Library")
    admin = users.bootstrap_admin("bib@exemplo.org", "Biblioteca#2026")
    admin_recovery.initialize_on_bootstrap(admin)

    with pytest.raises(BootstrapAlreadyCompleted):
        users.bootstrap_admin("outro@exemplo.org", "OutroAdmin#2026")

    # Deleting admins.json after installation must keep bootstrap locked
    paths.admins_path.unlink()
    with pytest.raises(BootstrapBlocked):
        users.needs_bootstrap()

    # Corrupting admins.json must raise ValueError, never reopen bootstrap
    paths.admins_path.write_text("{corrupto", encoding="utf-8")
    with pytest.raises(ValueError):
        users.needs_bootstrap()

    # Existing students without admins.json must also block bootstrap
    paths2, _st2, u2, *_ = _make_library(tmp_path / "LibraryStudents")
    paths2.students_path.parent.mkdir(parents=True, exist_ok=True)
    paths2.students_path.write_text(
        json.dumps([{"id": "1", "ra": "1112223334445", "nome": "Aluno Existente", "role": "STUDENT", "active": True,
                     "password_hash": "00" * 32, "password_salt": "00" * 16}]),
        encoding="utf-8",
    )
    assert not paths2.admins_path.exists()
    with pytest.raises(BootstrapBlocked):
        u2.needs_bootstrap()


def test_admin_login_mode_controls_wrong_password_and_throttling(tmp_path: Path):
    _app()
    paths, _storage, users, auth, _throttle, admin_recovery, _settings, _ss = _make_library(tmp_path / "Library")
    admin = users.bootstrap_admin("controle@biblioteca.exemplo", "Biblioteca#2026")
    admin_recovery.initialize_on_bootstrap(admin)
    users.register_student("2223334445556", "Estudante Um", "estudante@aluno.cps.sp.gov.br", "DSM", "Estudante#2026", "Estudante#2026")

    dialog = LoginDialog(auth, users, _logger_factory(paths))
    dialog.show()
    _wait(lambda: not dialog._busy)
    assert dialog.mode == "student"
    dialog.set_mode("admin")
    assert not dialog.email.isHidden()
    assert not dialog.password.isHidden()
    assert not dialog.submit_button.isHidden()
    assert not dialog.forgot_button.isHidden()
    assert not dialog.back_button.isHidden()
    assert dialog.ra.isHidden()
    assert dialog.name.isHidden()
    assert not hasattr(dialog, "course")
    assert dialog.register_button.isHidden()

    # Student credentials refused on admin endpoint
    assert auth.authenticate_admin("estudante@aluno.cps.sp.gov.br", "Estudante#2026") is None
    assert auth.authenticate_admin("controle@biblioteca.exemplo", "Errada#999") is None

    # Valid email + password succeeds
    session = auth.authenticate_admin("controle@biblioteca.exemplo", "Biblioteca#2026")
    assert session is not None
    assert session.role == "ADMIN"
    assert session.ra == ""
    assert session.display_name == "controle@biblioteca.exemplo"

    # Throttling triggers after 5 consecutive failures
    for _ in range(5):
        auth.authenticate_admin("controle@biblioteca.exemplo", "Errada#999")
    with pytest.raises(LoginThrottled):
        auth.authenticate_admin("controle@biblioteca.exemplo", "Errada#999")
    dialog.close()


def test_admin_recovery_redeem_rotates_key_works_with_single_admin_and_blocks_reuse(tmp_path: Path, monkeypatch):
    _app()
    _paths, _storage, users, auth, _throttle, admin_recovery, _settings, _ss = _make_library(tmp_path / "Library")
    admin = users.bootstrap_admin("bib.unica@exemplo.net", "SenhaAntiga#2026")
    first_key = admin_recovery.initialize_on_bootstrap(admin)

    # Single admin recovery works offline without SMTP
    recovered_user, rotated_key = admin_recovery.redeem(
        "bib.unica@exemplo.net",
        first_key,
        "SenhaNova#2026",
        "SenhaNova#2026",
    )
    assert recovered_user.id == admin.id
    assert rotated_key != first_key
    assert auth.authenticate_admin("bib.unica@exemplo.net", "SenhaAntiga#2026") is None
    assert auth.authenticate_admin("bib.unica@exemplo.net", "SenhaNova#2026") is not None

    # Old key cannot be reused
    with pytest.raises(ValueError):
        admin_recovery.redeem("bib.unica@exemplo.net", first_key, "Terceira#2026", "Terceira#2026")

    # Dialog flow exercises rotated key without blocking offscreen modal exec
    shown_keys = []

    def fake_exec(self):
        shown_keys.append(self)
        return QDialog.Accepted

    monkeypatch.setattr(AdminRecoveryKeyDialog, "exec", fake_exec)
    dlg = AdminRecoveryDialog(admin_recovery)
    dlg.email.setText("bib.unica@exemplo.net")
    dlg.recovery_key.setText(rotated_key)
    dlg.new.setText("QuartaSenha#2026")
    dlg.confirm.setText("QuartaSenha#2026")
    dlg.submit()
    _wait(lambda: not getattr(dlg, "_busy", False))
    assert dlg.completed is True
    assert dlg.new_recovery_key and dlg.new_recovery_key != rotated_key
    assert len(shown_keys) == 1
    assert auth.authenticate_admin("bib.unica@exemplo.net", "QuartaSenha#2026") is not None
    dlg.close()


def test_admin_recovery_refuses_email_only_invalid_key_and_throttles(tmp_path: Path):
    _app()
    _paths, _storage, users, _auth, _throttle, admin_recovery, _settings, _ss = _make_library(tmp_path / "Library")
    admin = users.bootstrap_admin("adm@exemplo.org", "Biblioteca#2026")
    admin_recovery.initialize_on_bootstrap(admin)

    with pytest.raises(ValueError):
        admin_recovery.redeem("adm@exemplo.org", "", "NovaSenha#2026", "NovaSenha#2026")

    for _ in range(5):
        with pytest.raises(ValueError):
            admin_recovery.redeem("adm@exemplo.org", "AAAA-BBBB-CCCC-DDDD-EEEE-FFFF", "NovaSenha#2026", "NovaSenha#2026")

    with pytest.raises(LoginThrottled):
        admin_recovery.redeem("adm@exemplo.org", "AAAA-BBBB-CCCC-DDDD-EEEE-FFFF", "NovaSenha#2026", "NovaSenha#2026")


def test_admin_recovery_setup_on_existing_install_and_permission_check(tmp_path: Path):
    _app()
    _paths, _storage, users, auth, _throttle, admin_recovery, _settings, _ss = _make_library(tmp_path / "Library")
    admin = users.bootstrap_admin("legado@exemplo.org", "Legado#2026")
    users.register_student("3334445556667", "Aluno Normal", "normal@aluno.cps.sp.gov.br", "DSM", "Aluno#2026", "Aluno#2026")
    # Existing installation before admin_recovery.json existed
    assert admin_recovery.status()["configured"] is False
    assert users.needs_bootstrap() is False

    student_session = auth.authenticate("3334445556667", "Aluno#2026")
    with pytest.raises(PermissionError):
        admin_recovery.rotate(student_session)

    admin_session = auth.authenticate_admin("legado@exemplo.org", "Legado#2026")
    configured_key = admin_recovery.rotate(admin_session)
    assert admin_recovery.status()["configured"] is True
    assert users.needs_bootstrap() is False

    user, second_key = admin_recovery.redeem("legado@exemplo.org", configured_key, "LegadoNovo#2026", "LegadoNovo#2026")
    assert user.id == admin.id
    assert second_key != configured_key


def test_legacy_admin_compatibility_and_no_secrets_in_logs_or_diagnostics(tmp_path: Path):
    _app()
    paths, _storage, users, auth, _throttle, admin_recovery, _settings, _ss = _make_library(tmp_path / "Library")
    legacy_admin = users.bootstrap_admin("1000000000001", "Admin Legado", "LegadoPass#2026", "legado@fatec.sp.gov.br")
    assert legacy_admin.ra == "1000000000001"
    key1 = admin_recovery.initialize_on_bootstrap(legacy_admin)
    session = auth.authenticate_admin("1000000000001", "LegadoPass#2026")
    assert session is not None
    assert auth.authenticate_admin("legado@fatec.sp.gov.br", "LegadoPass#2026") is not None

    key2 = admin_recovery.rotate(session)
    _, key3 = admin_recovery.redeem("legado@fatec.sp.gov.br", key2, "LegadoPass2#2026", "LegadoPass2#2026")

    try:
        admin_recovery.redeem("legado@fatec.sp.gov.br", "WRONG-KEY1-2345-6789-ABCD-EFGH", "LegadoPass3#2026", "LegadoPass3#2026")
    except ValueError:
        pass

    logs_blob = _all_log_text(paths.logs_root)
    rec_raw = json.loads((paths.accounts_root / "admin_recovery.json").read_text(encoding="utf-8"))
    for secret in (
        "LegadoPass#2026",
        "LegadoPass2#2026",
        "LegadoPass3#2026",
        key1,
        key2,
        key3,
        key1.replace("-", ""),
        key2.replace("-", ""),
        key3.replace("-", ""),
        rec_raw["key_hash"],
        rec_raw["key_salt"],
        "WRONG-KEY1-2345-6789-ABCD-EFGH",
    ):
        assert secret not in logs_blob

    cleaned = sanitize_diag(f"password=Secret123 chave={key1} recovery_key={key2}")
    assert "Secret123" not in cleaned
    assert key1 not in cleaned
    assert key2 not in cleaned


def test_student_flows_remain_unchanged(tmp_path: Path):
    _app()
    paths, _storage, users, auth, _throttle, admin_recovery, _settings, _ss = _make_library(tmp_path / "Library")
    admin = users.bootstrap_admin("adm@biblioteca.org", "AdminPass#2026")
    admin_recovery.initialize_on_bootstrap(admin)

    with pytest.raises(ValueError):
        users.register_student("4445556667778", "Aluno Fora", "fora@gmail.com", "DSM", "Aluno#2026", "Aluno#2026")

    student = users.register_student("4445556667778", "Aluno Fatec", "aluno.fatec@aluno.cps.sp.gov.br", "DSM", "Aluno#2026", "Aluno#2026")
    assert auth.authenticate("4445556667778", "Aluno#2026") is not None
    assert auth.authenticate("aluno.fatec@aluno.cps.sp.gov.br", "Aluno#2026") is not None

    admin_session = auth.authenticate_admin("adm@biblioteca.org", "AdminPass#2026")
    rec = PasswordRecovery(users, LogService(paths.logs_root, admin_session))
    code, _expires = rec.issue(student.id, admin_session)
    assert len(code.replace("-", "")) == 12
    rec.redeem("4445556667778", code, "AlunoNovo#2026", "AlunoNovo#2026")
    assert auth.authenticate("4445556667778", "AlunoNovo#2026") is not None


def test_search_by_code_in_main_window_and_admin_catalog(tmp_path: Path):
    _app()
    paths, storage, users, auth, _throttle, admin_recovery, settings, settings_service = _make_library(tmp_path / "Library")
    admin = users.bootstrap_admin("adm@biblioteca.org", "AdminPass#2026")
    admin_recovery.initialize_on_bootstrap(admin)
    session = auth.authenticate_admin("adm@biblioteca.org", "AdminPass#2026")

    logger = LogService(paths.logs_root, session)
    service = TccService(storage, logger)
    tcc1 = Tcc(
        id="TCC-9042-COD",
        titulo="Automação de Estufas Hidropônicas",
        autores=["Maria Silva"],
        curso="DSM",
        ano="2025",
        orientador="Prof. Carlos",
        palavras_chave=["IoT"],
        resumo="Sistema de controle.",
        tipo_documental="TCC",
        nome_arquivo_original="estufa.pdf",
        sha256="abc123",
        status="ATIVO",
    )
    tcc2 = Tcc(
        id="TCC-1111-XYZ",
        titulo="Gestão Logística Portuária",
        autores=["João Souza"],
        curso="GE",
        ano="2024",
        orientador="Profa. Ana",
        palavras_chave=["Logística"],
        resumo="Análise modal.",
        tipo_documental="TCC",
        nome_arquivo_original="logistica.pdf",
        sha256="def456",
        status="ATIVO",
    )
    service._items = [tcc1, tcc2]

    window = MainWindow(service, logger, session, settings=settings, settings_service=settings_service, users=users)
    window.query.setText("9042")
    window.refresh()
    assert len(window.rows) == 1
    assert window.rows[0].id == "TCC-9042-COD"
    assert window.identity_label.text() == "adm@biblioteca.org  •  Administrador"
    window.close()

    console = AdminConsole(service, logger, users, settings, settings_service)
    console.catalog_tab.table.set_records([tcc1, tcc2])
    console.catalog_tab.table.search.setText("TCC-9042-COD")
    console.catalog_tab.table.apply()
    assert len(console.catalog_tab.table.filtered) == 1
    assert console.catalog_tab.table.filtered[0].id == "TCC-9042-COD"
    _wait(lambda: not console._tasks)
    console.close()


def test_viewer_checked_button_style_and_admin_watermark(tmp_path: Path):
    _app()
    session = SessionContext.for_user(
        User(
            id="admin-1",
            ra="",
            nome="",
            email_institucional="controle@biblioteca.org",
            role="ADMIN",
        )
    )
    logger = LogService(tmp_path / "Logs", session)
    doc_path = tmp_path / "demo.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Documento sintético de teste")
    doc.save(doc_path)
    doc.close()

    opened = pymupdf.open(doc_path)
    viewer = Viewer(opened, "TCC Sintético", on_close=lambda: None, logger=logger)
    try:
        assert "color: #ffffff; background: #396384" in viewer.styleSheet()
        assert viewer._watermark_identity() == "controle@biblioteca.org"
        viewer.fit_width_button.click()
        assert viewer.fit_width_button.isChecked()
    finally:
        viewer.close()


def test_logs_tab_period_controls_and_user_history_older_than_30_days(tmp_path: Path):
    _app()
    paths, storage, users, auth, _throttle, admin_recovery, settings, settings_service = _make_library(tmp_path / "Library")
    admin = users.bootstrap_admin("adm@biblioteca.org", "AdminPass#2026")
    admin_recovery.initialize_on_bootstrap(admin)
    student = users.register_student("5556667778889", "Aluno Antigo", "antigo@aluno.cps.sp.gov.br", "DSM", "Aluno#2026", "Aluno#2026")
    student_created = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat(timespec="seconds")
    student.created_at = student_created

    old_day = datetime.now(timezone.utc) - timedelta(days=50)
    old_ts = old_day.isoformat(timespec="seconds")
    old_log_file = paths.logs_root / f"{old_day:%Y-%m-%d}" / "ESTACAO-ANTIGA_01.jsonl"
    old_log_file.parent.mkdir(parents=True, exist_ok=True)
    old_log_file.write_text(
        json.dumps(
            {
                "timestampUtc": old_ts,
                "eventType": "LOGIN_SUCCESS",
                "userId": student.id,
                "ra": student.ra,
                "userName": student.nome,
                "userRole": "STUDENT",
                "computerName": "ESTACAO-ANTIGA",
                "details": "antigo",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    session = auth.authenticate_admin("adm@biblioteca.org", "AdminPass#2026")
    logger = LogService(paths.logs_root, session)
    service = TccService(storage, logger)
    console = AdminConsole(service, logger, users, settings, settings_service)
    try:
        _wait(lambda: not console._tasks)
        logs_tab: LogsTab = console.logs_tab
        assert not hasattr(logs_tab, "period_filter")
        assert hasattr(logs_tab, "load_button")
        assert hasattr(logs_tab, "all_period_button")

        logs_tab.show_user(student)
        _wait(lambda: not console._tasks)
        assert any(
            row.get("ra") == "5556667778889" and row.get("computerName") == "ESTACAO-ANTIGA"
            for row in logs_tab.table.filtered
        )
    finally:
        console.close()


def test_etapa12_dialogs_visual_consistency_and_small_screen(tmp_path: Path):
    app = _app()
    apply_theme(app)
    paths, storage, users, auth, _throttle, admin_recovery, _settings, _ss = _make_library(tmp_path / "Library")
    admin = users.bootstrap_admin("adm@biblioteca.org", "AdminPass#2026")
    key = admin_recovery.initialize_on_bootstrap(admin)
    session = auth.authenticate_admin("adm@biblioteca.org", "AdminPass#2026")
    logger = LogService(paths.logs_root, session)
    rec = PasswordRecovery(users, logger)

    tcc = Tcc(
        id="TCC-001",
        titulo="Trabalho de Demonstração",
        autores=["Autor Teste"],
        curso="DSM",
        ano="2025",
        orientador="Orientador Teste",
        palavras_chave=["QA"],
        resumo="Resumo sintético.",
        tipo_documental="TCC",
        nome_arquivo_original="demo.pdf",
        sha256="hash",
    )

    dialogs = [
        RecoveryDialog(rec),
        AdminRecoveryDialog(admin_recovery),
        AdminRecoveryKeyDialog(key),
        ChangePasswordDialog(users, session, logger),
        MetadataDialog(tcc, courses=["DSM", "GE"], create_course=lambda nome: storage.add_course(nome)),
        CourseDialog(),
        UserDialog(None),
        CodeDialog(None, admin, "AB12-CD34-EF56", datetime.now(timezone.utc) + timedelta(hours=24)),
    ]
    try:
        for dlg in dialogs:
            dlg.show()
            app.processEvents()
            assert dlg.findChild(object, "dialogHeader") is not None
            assert dlg.width() <= 1024 and dlg.height() <= 768
            dlg.close()

        udlg = UserDialog(None)
        udlg.show()
        udlg.role.setCurrentIndex(udlg.role.findData("ADMIN"))
        app.processEvents()
        assert not hasattr(udlg, "course")
        udlg.close()
    finally:
        for dlg in dialogs:
            dlg.close()
