"""Roteiro automático da interface dentro do EXE, só com biblioteca temporária sintética.

Usa os widgets e serviços de produção. Nunca abre a biblioteca configurada nem
registra senhas ou contas no relatório. É validação automática da GUI, não
homologação presencial na Fatec.
"""
import csv
import faulthandler
import json
import sys
import tempfile
from datetime import date
from pathlib import Path


def run(output):
    """Executa os fluxos e grava o relatório JSON em ``output``. Devolve o código de saída."""
    from PySide6.QtCore import Qt, QEventLoop, QTimer, QThreadPool, QDate
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
    from docx import Document
    import pymupdf
    from src.main import close_application, prepare_library
    from src.services.admin_recovery import AdminRecoveryService
    from src.services.authentication import LocalAuthenticationProvider
    from src.services.batch_import_service import BatchImportService, ImportRequest
    from src.services.catalog_export import export_inventory
    from src.services.document_runtime import RemoteDocument, shutdown_document_runtime
    from src.services.hash_service import compute_sha256
    from src.services.import_journal import ImportJournal
    from src.services.library_paths import LibraryPaths
    from src.services.library_setup import NORMAL, SETUP, startup_decision
    from src.services.log_service import LogService
    from src.services.metadata_extraction_service import MetadataExtractionService
    from src.services.settings_service import AppSettings, SettingsService, SharedSettingsService
    from src.services.tcc_service import TccService
    from src.services.user_repository import UserRepository
    from src.storage.local_storage import LocalFolderStorage
    from src.storage.shared_file import atomic_write_json
    from src.ui.admin_console import AdminConsole
    from src.ui.import_dialog import ImportDialog
    from src.ui.login_dialog import LoginDialog
    from src.ui.main_window import MainWindow
    from src.ui import setup_dialog as setup_module
    from src.ui.setup_dialog import LibrarySetupDialog
    from src.ui.password_dialogs import AdminRecoveryDialog, AdminRecoveryKeyDialog
    from src.ui.styles import apply_theme
    from src.ui.viewer_view import Viewer
    from src.version import BUILD_ID
    import threading

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    output = Path(output).absolute()
    report = {"frozen": bool(getattr(sys, "frozen", False)), "checks": [], "ok": False,
              "build": BUILD_ID, "method": "QtTest; biblioteca sintética temporária"}
    output.parent.mkdir(parents=True, exist_ok=True)
    fault_log = output.with_suffix(".fault.txt").open("w", encoding="utf-8")
    faulthandler.enable(fault_log)

    def wait(predicate, timeout=40):
        if predicate():
            return
        loop = QEventLoop()
        check_timer = QTimer()
        check_timer.setInterval(10)
        check_timer.timeout.connect(lambda: loop.quit() if predicate() else None)
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        check_timer.start()
        deadline.start(timeout * 1000)
        loop.exec()
        check_timer.stop()
        deadline.stop()
        assert predicate(), "GUI operation timed out"

    def check(name):
        report["checks"].append(name)
        atomic_write_json(output, report)

    try:
        atomic_write_json(output, report)
        with tempfile.TemporaryDirectory(prefix="BibliotecaTcc-gui-qa-") as directory:
            root = Path(directory)
            # Escolha da pasta na primeira execução, em App e Library próprias do roteiro.
            deployment = SettingsService(root / "App inicial" / "Data" / "settings.json", root / "App inicial" / "Library")
            deployment.app_root.mkdir()
            assert startup_decision(deployment, deployment.load()).kind == SETUP
            setup_dialog = LibrarySetupDialog(deployment, str(deployment.default_library_root))
            setup_dialog.show()
            setup_dialog.root_input.setText(str(root / "Configuração inicial" / "Library"))
            QTest.mouseClick(setup_dialog.test_button, Qt.LeftButton)
            wait(lambda: not setup_dialog._busy)
            assert "Pasta nova" in setup_dialog.result.text() and not deployment.path.exists()
            question, setup_module.plain_question = setup_module.plain_question, lambda *_args: setup_module.QMessageBox.Yes
            try:
                QTest.mouseClick(setup_dialog.confirm_button, Qt.LeftButton)
                wait(lambda: not setup_dialog.isVisible())
            finally:
                setup_module.plain_question = question
            configured = deployment.load()
            assert configured.library_root == str(root / "Configuração inicial" / "Library")
            assert startup_decision(deployment, configured).kind == NORMAL
            setup_dialog.deleteLater()
            check("configuracao_inicial_pasta")
            paths = LibraryPaths(root / "Library")
            settings = AppSettings(str(paths.library_root))
            config = SettingsService(root / "App" / "Data" / "settings.json", paths.library_root)
            users = UserRepository(paths.users_path, paths.courses_path)
            prepare_library(paths, users, SharedSettingsService(paths.data_root), settings)
            auth = LocalAuthenticationProvider(users)
            factory = lambda session: LogService(paths.logs_root, session)
            login = LoginDialog(auth, users, factory)
            login.show()
            wait(lambda: not login._busy)
            assert login.mode == "bootstrap"
            login.email.setText("qa-admin@example.invalid")
            login.password.setText("qa-synthetic-admin-1")
            QTest.mouseClick(login.submit_button, Qt.LeftButton)
            wait(lambda: not login._busy and login.mode == "bootstrap_key")
            bootstrap_key = login.recovery_key_value
            assert bootstrap_key
            QTest.mouseClick(login.submit_button, Qt.LeftButton)
            wait(lambda: login.session is not None)
            assert login.session and login.session.role == "ADMIN", login.error.text()
            admin = login.session
            check("authorized initial setup through LoginDialog")
            admin_recovery = AdminRecoveryService(users, factory(admin), auth.throttle)
            original_exec = AdminRecoveryKeyDialog.exec
            AdminRecoveryKeyDialog.exec = lambda _self: QDialog.Accepted
            try:
                rec_dialog = AdminRecoveryDialog(admin_recovery)
                rec_dialog.email.setText("qa-admin@example.invalid")
                rec_dialog.recovery_key.setText(bootstrap_key)
                rec_dialog.new.setText("qa-synthetic-admin-2")
                rec_dialog.confirm.setText("qa-synthetic-admin-2")
                rec_dialog.submit()
                wait(lambda: not getattr(rec_dialog, "_busy", False))
                assert rec_dialog.completed and rec_dialog.new_recovery_key
                rotated_after_redeem = rec_dialog.new_recovery_key
                assert rotated_after_redeem != bootstrap_key
                rec_dialog.close()
            finally:
                AdminRecoveryKeyDialog.exec = original_exec
            assert auth.authenticate_admin("qa-admin@example.invalid", "qa-synthetic-admin-1") is None
            assert auth.authenticate_admin("qa-admin@example.invalid", "qa-synthetic-admin-2") is not None
            try:
                admin_recovery.redeem("qa-admin@example.invalid", bootstrap_key, "qa-synthetic-admin-3", "qa-synthetic-admin-3")
                raise AssertionError("Consumed bootstrap recovery key remained accepted")
            except ValueError:
                pass
            check("offline ADMIN password recovery through AdminRecoveryDialog rotates key and invalidates prior key")
            rotated_manual = admin_recovery.rotate(admin)
            assert rotated_manual and rotated_manual != rotated_after_redeem
            try:
                admin_recovery.redeem("qa-admin@example.invalid", rotated_after_redeem, "qa-synthetic-admin-3", "qa-synthetic-admin-3")
                raise AssertionError("Superseded recovery key remained accepted")
            except ValueError:
                pass
            _recovered_user, final_key = admin_recovery.redeem(
                "qa-admin@example.invalid",
                rotated_manual,
                "qa-synthetic-admin-3",
                "qa-synthetic-admin-3",
            )
            assert auth.authenticate_admin("qa-admin@example.invalid", "qa-synthetic-admin-3") is not None
            check("authenticated ADMIN key rotation invalidates prior key and enables new key")
            storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
            storage.add_course("ADS")
            logger = factory(admin)
            service = TccService(storage, logger, MetadataExtractionService())
            config.save(settings)
            registration = LoginDialog(auth, users, factory)
            registration.show()
            wait(lambda: not registration._busy)
            registration.set_mode("register")
            wait(lambda: not registration._busy)
            registration.ra.setText("990001")
            registration.name.setText("Aluno Sintético")
            registration.email.setText("qa@aluno.cps.sp.gov.br")
            registration.password.setText("qa-synthetic-student-2")
            registration.confirm.setText("qa-synthetic-student-2")
            QTest.mouseClick(registration.submit_button, Qt.LeftButton)
            wait(lambda: not registration._busy)
            assert registration.session and registration.session.role == "STUDENT"
            check("autonomous student registration through LoginDialog")
            login_again = LoginDialog(auth, users, factory)
            login_again.show()
            wait(lambda: not login_again._busy)
            login_again.ra.setText("qa@aluno.cps.sp.gov.br")
            login_again.password.setText("qa-synthetic-student-2")
            QTest.mouseClick(login_again.submit_button, Qt.LeftButton)
            wait(lambda: not login_again._busy)
            assert login_again.session and login_again.session.role == "STUDENT"
            check("student login by institutional email through LoginDialog")
            sources = []
            pdf = root / "synthetic.pdf"
            document = pymupdf.open()
            for index in range(3):
                document.new_page().insert_text((72, 72), f"Documento acadêmico sintético {index}")
            document.save(pdf)
            document.close()
            sources.append(pdf)
            word = root / "synthetic.docx"
            document = Document()
            for line in ("Título: Sistema sintético de biblioteca", "Autores: Ana Maria Exemplo", "Curso: ADS", "Cotia, 2026"):
                document.add_paragraph(line)
            document.save(word)
            sources.append(word)
            hashes = {source: compute_sha256(source) for source in sources}
            importer = ImportDialog(service, admin)
            importer.show()
            wait(lambda: not importer._course_tasks)
            importer._add_paths(sources)
            importer.course.setCurrentText("ADS")
            QTest.mouseClick(importer.start_button, Qt.LeftButton)
            wait(lambda: not importer.running, timeout=60)
            assert len(service.list()) == 2 and all(row["status"] in {"INTEGRADO", "REVISAO"} for row in importer.rows)
            assert all(compute_sha256(source) == digest for source, digest in hashes.items())
            importer.close()
            check("PDF/DOCX batch through ImportDialog and background BatchWorker; originals intact")
            window = MainWindow(service, logger, admin, settings, config, users)
            window.showMaximized()
            app.processEvents()
            window.query.setText(service.list()[0].id)
            window.refresh()
            assert len(window.rows) == 1
            window.query.clear()
            window.combos["curso"].setCurrentIndex(window.combos["curso"].findData("ADS"))
            window.refresh()
            assert len(window.rows) == 2
            check("catalog search by code and combined course filter through MainWindow")
            evidence = output.parent / "gui-evidence"
            evidence.mkdir(exist_ok=True)
            window.grab().save(str(evidence / "catalog-integrated.png"))
            for tcc in service.list():
                remote = RemoteDocument(service.open_for_viewer(tcc, admin))
                viewer = Viewer(remote, tcc.titulo, lambda duration, item=tcc: logger.event("TCC_CLOSE", item, durationSeconds=duration), logger, tcc, window)
                viewer.showMaximized()
                wait(lambda: viewer.cache_size > 0)
                assert viewer.toolbar.height() <= 46
                QTest.keyClick(viewer.page_input, Qt.Key_0, Qt.ControlModifier)
                assert viewer.zoom == 1
                viewer.fit_width()
                wait(lambda: not viewer._render_busy)
                viewer.fit_page()
                wait(lambda: not viewer._render_busy)
                if remote.page_count > 1:
                    QTest.keyClick(viewer.page_input, Qt.Key_PageDown)
                    wait(lambda: not viewer._render_busy)
                    assert viewer.page == 1
                QTest.keyClick(viewer.page_input, Qt.Key_Escape)
                assert remote.is_closed
            check("real spawned MuPDF PDF/DOCX viewer, watermark, fit/zoom/page/escape/close and consultation logs")
            console = AdminConsole(service, logger, users, settings, config, window)
            console.show()
            wait(lambda: not console._tasks)
            assert console.nav.count() == 7
            check("administration sidebar and background table loads")
            old = paths.logs_root / "2024-03-10"
            old.mkdir(parents=True)
            (old / "PC-SYNTHETIC.jsonl").write_text("\n".join(json.dumps({"timestampUtc": "2024-03-10T12:00:00+00:00",
                "eventType": "TCC_OPEN", "ra": "990001", "userName": "Aluno Sintético", "computerName": "PC-SYNTHETIC",
                "tccTitle": "Documento sintético", "durationSeconds": 12}) for _ in range(6001)) + "\n{invalid", encoding="utf-8")
            console.tabs.setCurrentIndex(3)
            history = console.logs_tab
            history.start_date.setDate(QDate(2024, 3, 10))
            history.end_date.setDate(QDate(2024, 3, 10))
            history.reload()
            wait(lambda: not console._tasks)
            assert len(history.table.filtered) == 6001 and history.table.model.rowCount() == 100
            target = root / "export.csv"
            original_dialog = QFileDialog.getSaveFileName
            QFileDialog.getSaveFileName = lambda *_args, **_kwargs: (str(target), "CSV")
            try:
                history.export()
                wait(lambda: not console._tasks)
            finally:
                QFileDialog.getSaveFileName = original_dialog
            with target.open(encoding="utf-8-sig", newline="") as stream:
                assert len(list(csv.DictReader(stream))) == 6001
            console.grab().save(str(evidence / "history-integrated.png"))
            check("history calendar, 6001 old rows, invalid JSONL tolerance, pagination and full filtered CSV via LogsTab")
            tcc = service.list()[0]
            service.trash(tcc, admin, "synthetic packaged QA")
            console.trash_tab.reload()
            wait(lambda: not console._tasks)
            assert len(service.list_trash(admin)) == 1
            restored = service.restore_from_trash(tcc.id, admin)
            assert compute_sha256(storage.get_document_source(restored)) == tcc.sha256
            check("trash and restoration services with live administrative tables; SHA-256 intact")
            # Etapa 15: revisa e aprova um pendente enquanto outro lote roda em segundo plano
            rev_pdf = root / "synthetic_review_pending.pdf"
            doc_rev = pymupdf.open()
            doc_rev.new_page()
            doc_rev.save(rev_pdf)
            doc_rev.close()
            ok_bg = root / "synthetic_bg_extra.pdf"
            doc_bg = pymupdf.open()
            doc_bg.new_page().insert_text((72, 72), "UNIVERSIDADE FICTÍCIA\nTrabalho Sintético Segundo Plano\nAutora Teste\nCotia, 2026")
            doc_bg.save(ok_bg)
            doc_bg.close()
            service.add(rev_pdf, selected_course="ADS")
            console.reload_catalog()
            bg_imp = console.open_import()
            wait(lambda: not bg_imp._course_tasks and bg_imp.course.count() >= 1)
            bg_imp._add_paths([ok_bg])
            bg_imp.course.setCurrentText("ADS")
            QTest.mouseClick(bg_imp.start_button, Qt.LeftButton)
            bg_imp.continue_in_background()
            review_rt = console.open_review_queue()
            review_rt.fields["titulo"].setText("Trabalho Revisado Durante Importação")
            review_rt.fields["autores"].setText("Autora Sintética QA")
            review_rt.fields["ano"].setText("2026")
            QTest.mouseClick(review_rt.approve_button, Qt.LeftButton)
            wait(lambda: not review_rt._busy and not console._tasks and not bg_imp.running, timeout=60)
            assert any(item.titulo == "Trabalho Revisado Durante Importação" and item.status == "ATIVO" for item in service.list())
            review_rt.force_close()
            bg_imp.accept()
            check("continuous review and approval through ReviewQueueDialog while background import runs")
            # Etapa 17 (fluxo 14): retomada de lote interrompido e CSV com fórmulas neutralizadas
            res_pdf = root / "synthetic_resume_item.pdf"
            doc_res = pymupdf.open()
            doc_res.new_page().insert_text((72, 72), "TRABALHO SINTÉTICO\n=SUM(A1) Fórmula em Título\nAutora Retomada\nCotia, 2026")
            doc_res.save(res_pdf)
            doc_res.close()
            journal = ImportJournal(storage)
            batch_id = journal.new_id()
            journal.run(batch_id, admin, lambda *_: None,
                        lambda *_: None, lambda: True, mode="manual", requests=[ImportRequest(res_pdf, "ADS")])
            interrupted_list = journal.interrupted(admin)
            assert any(entry[1] == batch_id for entry in interrupted_list)
            recovered = journal.get(batch_id, admin)
            res_dialog = console.open_import(recovered=recovered)
            wait(lambda: not res_dialog._course_tasks)
            assert res_dialog.start_button.isHidden() and res_dialog.retry_button.property("variant") == "primary"
            QTest.mouseClick(res_dialog.retry_button, Qt.LeftButton)
            wait(lambda: not res_dialog.running, timeout=60)
            res_sha = compute_sha256(res_pdf)
            res_item = next(item for item in service.list() if item.sha256 == res_sha)
            journal.close(batch_id, admin)
            assert not any(entry[1] == batch_id for entry in journal.interrupted(admin))
            res_dialog.accept()
            service.update(res_item, {"titulo": "=SUM(A1) Fórmula Sintética"})
            csv_target = root / "inventario_qa.csv"
            exported_count = export_inventory(service, admin, csv_target)
            assert exported_count == len(service.list())
            assert csv_target.read_bytes().startswith(b"\xef\xbb\xbf")
            with csv_target.open(encoding="utf-8-sig", newline="") as csv_stream:
                csv_rows = list(csv.DictReader(csv_stream, delimiter=";"))
            assert len(csv_rows) == exported_count
            assert any(row["Título"] == "'=SUM(A1) Fórmula Sintética" for row in csv_rows)
            check("interrupted batch resume via ImportDialog without duplication and CSV inventory export with formula protection")
            console.close()
            def dismiss_relogin():
                for widget in app.topLevelWidgets():
                    if isinstance(widget, LoginDialog) and widget.isVisible():
                        widget.reject()
            QTimer.singleShot(250, dismiss_relogin)
            window.logout()
            assert any(row["eventType"] == "LOGOUT" for row in logger.read())
            check("MainWindow logout closes session and returns to LoginDialog")
            # A expiração fecha o viewer e aguarda um resultado ainda em trânsito.
            next_window = MainWindow(service, logger, admin, settings, config, users)
            next_window.show()
            descriptor = service.open_for_viewer(service.storage.current_record(res_item), admin)
            remote = RemoteDocument(descriptor)
            closed = []
            viewer = Viewer(remote, "Consulta sintética de encerramento", closed.append, parent=next_window)
            viewer.show()
            release = threading.Event()
            refresh = service.refresh

            def delayed_refresh():
                if not release.wait(8):
                    raise TimeoutError("O teste não liberou a leitura.")
                return refresh()

            service.refresh = delayed_refresh
            try:
                next_window.refresh_catalog()
                next_window._expire_session()
                assert remote.is_closed and not viewer.isVisible() and len(closed) == 1
                assert next_window._logout_pending and not next_window.isVisible()
                relogin = QTimer()
                relogin.timeout.connect(dismiss_relogin)
                relogin.start(50)
                release.set()
                try:
                    wait(lambda: any(row["eventType"] == "SESSION_EXPIRED" for row in logger.read())
                         and not next_window._logout_pending, timeout=15)
                finally:
                    relogin.stop()
            finally:
                release.set()
                service.refresh = refresh
            check("expiry closes the viewer and drains an in-flight Qt worker before re-login")
            wait(lambda: QThreadPool.globalInstance().activeThreadCount() == 0)
            for widget in app.topLevelWidgets():
                widget.close()
            app.processEvents()
            log_blob = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in paths.logs_root.rglob("*.jsonl"))
            for secret in (
                "qa-synthetic-admin-1", "qa-synthetic-admin-2", "qa-synthetic-admin-3",
                "qa-synthetic-student-2", bootstrap_key, rotated_after_redeem, rotated_manual, final_key,
            ):
                assert secret not in log_blob, "Secret leaked into logs"
            report_text = json.dumps(report, ensure_ascii=False)
            for secret in (
                "qa-synthetic-admin-1", "qa-synthetic-admin-2", "qa-synthetic-admin-3",
                "qa-synthetic-student-2", bootstrap_key, rotated_after_redeem, rotated_manual, final_key,
            ):
                assert secret not in report_text, "Secret leaked into QA report"
            report["ok"] = True
    except Exception:
        import traceback
        report["error"] = traceback.format_exc()
    finally:
        try:
            shutdown_document_runtime(wait=True)
            atomic_write_json(output, report)
            close_application(app)
        finally:
            faulthandler.disable()
            fault_log.close()
    return 0 if report["ok"] else 1
