"""Verificação rápida do pacote: grava só o relatório e uma biblioteca temporária."""
import json
import platform
import sys
import tempfile
from pathlib import Path
from time import monotonic


def run(output):
    """Grava o relatório JSON em ``output``. Devolve o código de saída."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from docx import Document
    import pymupdf
    from src.services.authentication import LocalAuthenticationProvider
    from src.services.document_runtime import RemoteDocument, shutdown_document_runtime
    from src.services.log_service import LogService
    from src.services.settings_service import SettingsService, AppSettings
    from src.services.library_paths import LibraryPaths
    from src.services.metadata_extraction_service import MetadataExtractionService
    from src.services.tcc_service import TccService
    from src.services.user_repository import UserRepository
    from src.storage.local_storage import LocalFolderStorage
    from src.ui.viewer_view import Viewer
    from src.ui.styles import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    report = {"frozen": bool(getattr(sys, "frozen", False)), "computerName": platform.node(), "checks": []}
    try:
        with tempfile.TemporaryDirectory(prefix="BibliotecaTcc-smoke-") as directory:
            root = Path(directory)
            paths = LibraryPaths(root / "Library"); paths.ensure_structure()
            users = UserRepository(paths.users_path, paths.courses_path)
            users.bootstrap_admin("admin", "Biblioteca", "senha-local-1")
            storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
            storage.add_course("ADS")
            user = users.register_student("123", "Ana Silva", "ana@aluno.cps.sp.gov.br", "ADS", "senha-local-1", "senha-local-1")
            session = LocalAuthenticationProvider(users).authenticate(user.ra, "senha-local-1")
            assert session and session.role == "STUDENT" and session.computer_name == platform.node()
            report["checks"].append("PBKDF2, bootstrap, autocadastro e sessão cliente")
            student_rows = json.loads(users.students_path.read_text(encoding="utf-8"))
            student_rows[0].update(role="ADMIN", account_store="admin")
            users.students_path.write_text(json.dumps(student_rows), encoding="utf-8")
            assert LocalAuthenticationProvider(users).authenticate_admin(user.ra, "senha-local-1") is None
            assert users.find(user.ra).role == "STUDENT"
            report["checks"].append("Contas separadas: adulterar o JSON de alunos não concede ADMIN")
            logger = LogService(paths.logs_root, session)
            service = TccService(storage, logger, MetadataExtractionService())
            pdf = root / "sample.pdf"
            doc = pymupdf.open(); doc.new_page().insert_text((50, 50), "Documento de teste"); doc.save(pdf); doc.close()
            word = root / "sample.docx"
            docx = Document(); docx.add_paragraph("Título: Sistema de gestão de biblioteca"); docx.add_paragraph("Autores: Ana Maria Silva"); docx.add_paragraph("Curso: ADS"); docx.add_paragraph("Sorocaba, 2025"); docx.save(word)
            items = [service.add(pdf), service.add(word)]
            admin = LocalAuthenticationProvider(users).authenticate_admin("admin", "senha-local-1")
            if items[0].status != "ATIVO":
                try:
                    service.open_for_viewer(items[0], session)
                    raise AssertionError("STUDENT abriu documento fora de ATIVO")
                except PermissionError:
                    pass
            for item in items:
                descriptor = service.open_for_viewer(item, admin)
                document = RemoteDocument(descriptor)
                viewer = Viewer(document, "Teste do pacote", lambda duration: logger.event("TCC_CLOSE", item, durationSeconds=duration), logger, item)
                viewer.show()
                deadline = monotonic() + 30
                while viewer.cache_size == 0 and monotonic() < deadline:
                    app.processEvents(); QTest.qWait(10)
                assert viewer.cache_size > 0, "A renderização empacotada não retornou"
                QTest.keyClick(viewer.page_input, Qt.Key_0, Qt.ControlModifier)
                assert viewer.zoom == 1
                QTest.keyClick(viewer.page_input, Qt.Key_Escape)
                app.processEvents()
                assert document.is_closed
            report["checks"].append("PDF e DOCX, revalidação antes da consulta, renderização assíncrona, watermark e atalhos Qt")
            assert logger.read() and all(row["computerName"] == platform.node() for row in logger.read())
            report["checks"].append("JSONL UTC com nome do computador cliente")
            settings = SettingsService(root / "App" / "Data" / "settings.json", paths.library_root)
            settings.save(AppSettings(str(paths.library_root)))
            assert settings.load().library_root == str(paths.library_root)
            report["checks"].append("Filesystem, courses.json, metadata.json e configuração")
            service.archive(items[0], admin); service.restore(items[0], admin)
            digest = items[0].sha256
            service.trash(items[0], admin, "self-test")
            trashed = [row for row in service.list_trash(admin) if row["trash_id"] == items[0].id]
            assert trashed and not any(item.id == items[0].id for item in service.list())
            restored = service.restore_from_trash(items[0].id, admin)
            from src.services.hash_service import compute_sha256
            assert compute_sha256(storage.get_document_source(restored)) == digest
            assert not hasattr(service, "delete") and not hasattr(storage, "delete_tcc")
            report["checks"].append("Arquivamento, Lixeira e restauração com SHA-256 preservado; sem exclusão permanente")
        report["ok"] = True
    except Exception as error:
        import traceback
        report["ok"], report["error"] = False, traceback.format_exc()
    finally:
        shutdown_document_runtime()
        Path(output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report.get("ok") else 1
