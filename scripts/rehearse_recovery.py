"""Ensaios de backup, restauração e troca de pacote com uma LibraryRoot sintética."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from docx import Document
import pymupdf

from src.services.admin_recovery import AdminRecoveryService
from src.services.authentication import LocalAuthenticationProvider
from src.services.batch_import_service import BatchImportService, ImportRequest
from src.services.hash_service import compute_sha256
from src.services.import_journal import ImportJournal
from src.services.library_paths import LibraryPaths
from src.services.log_service import LogService
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.password_recovery import PasswordRecovery
from src.services.settings_service import AppSettings, SettingsService, SharedSettingsService
from src.services.tcc_service import TccService
from src.services.user_repository import UserRepository
from src.storage.local_storage import LocalFolderStorage


ADMIN_MAIL = "administracao@example.invalid"
STUDENT_MAIL = "aluno-sintetico@aluno.cps.sp.gov.br"
ADMIN_PASSWORD = "SenhaSintetica61"
STUDENT_PASSWORD = "SenhaSintetica79"
COURSE = "ADS"


def execute(exe, root, *arguments):
    """Executa o EXE num ambiente isolado, sem as variáveis da biblioteca real."""
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", TEMP=str(root), TMP=str(root), LOCALAPPDATA=str(root))
    for name in ("TCC_LIBRARY_ROOT", "TCC_STORAGE_PATH"):
        environment.pop(name, None)
    subprocess.run([str(exe), *map(str, arguments)], cwd=root, env=environment, check=True,
                   timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)


def maintenance(exe, root, name, *paths):
    """Executa um modo de manutenção e devolve o número de arquivos do recibo."""
    receipt = root / (name + ".json")
    execute(exe, root, "--maintenance", name, *paths, receipt)
    result = json.loads(receipt.read_text(encoding="utf-8"))
    assert result["ok"] and result["acao"] == name
    return result["arquivos"]


def library(root, session=None):
    """Serviços de uma LibraryRoot sintética."""
    paths = LibraryPaths(root)
    users = UserRepository(paths.users_path, paths.courses_path)
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    return paths, users, TccService(storage, LogService(paths.logs_root, session), MetadataExtractionService())


def snapshot(root):
    """{caminho: SHA-256} para provar que nada mudou."""
    return {p.relative_to(root).as_posix(): compute_sha256(p) for p in root.rglob("*") if p.is_file()}


def write_sources(root):
    """Documentos sintéticos, um por situação."""
    paths = {}
    for status in ("ATIVO", "REVISAO", "LIXEIRA", "LOTE"):
        path = root / f"qa-{status}.pdf"
        with pymupdf.open() as document:
            document.new_page().insert_text((70, 70), f"Documento sintético Fatec - {status}")
            document.save(path)
        paths[status] = path
    word = Document()
    word.add_heading("Trabalho sintético em reflow", 1)
    word.add_paragraph("Texto autorizado de ensaio para PDF e DOCX.")
    paths["ARQUIVADO"] = root / "qa-ARQUIVADO.docx"
    word.save(paths["ARQUIVADO"])
    return paths


def rehearsal(candidate, previous, output):
    """Ensaio completo; o relatório é gravado a cada etapa, para registrar onde parou."""
    report = {"ok": False, "etapas": [], "exe_sha256": compute_sha256(candidate),
              "rollback_exe_sha256": compute_sha256(previous)}

    def checked(label):
        report["etapas"].append(label)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    try:
        with tempfile.TemporaryDirectory(prefix="fatec-recuperacao-", dir=output.parent) as scratch:
            root = Path(scratch)
            paths, users, service = library(root / "Library")
            paths.ensure_structure()
            administrator = users.bootstrap_admin(email=ADMIN_MAIL, password=ADMIN_PASSWORD)
            auth = LocalAuthenticationProvider(users)
            admin = auth.authenticate_admin(ADMIN_MAIL, ADMIN_PASSWORD)
            assert administrator and admin.role == "ADMIN"
            service.storage.add_course(COURSE, admin)
            student_user = users.create(ra="980017", nome="Pessoa Sintética", email=STUDENT_MAIL,
                                        password=STUDENT_PASSWORD, curso=COURSE)
            student = auth.authenticate(STUDENT_MAIL, STUDENT_PASSWORD)
            assert student.role == "STUDENT"
            service.logger = LogService(paths.logs_root, admin)
            shared = SharedSettingsService(paths.data_root)
            settings = AppSettings(str(paths.library_root), viewer_cache_size=4)
            config = SettingsService(root / "Original" / "Data" / "settings.json", paths.library_root)
            config.save(settings)
            shared.save(settings, admin)
            key = AdminRecoveryService(users).rotate(admin)
            code, _expiry = PasswordRecovery(users).issue(student_user.id, admin)
            checked("configuração, curso, contas, chave e código locais")

            sources = write_sources(root)
            records = {}
            for status in ("ATIVO", "REVISAO", "ARQUIVADO", "LIXEIRA"):
                fields = {"titulo": f"QA {status}", "autores": ["Pessoa Sintética"]}
                if status != "REVISAO":
                    fields["ano"] = "2026"
                record = service.add(sources[status], selected_course=COURSE, **fields)
                if status != "REVISAO":
                    record = service.update(record, {"titulo": f"QA {status}", "autores": ["Pessoa Sintética"],
                                                     "curso": COURSE, "ano": "2026"}, mark_reviewed=True)
                if status == "ARQUIVADO":
                    service.archive(record, admin)
                if status == "LIXEIRA":
                    service.trash(record, admin)
                records[status] = record
                assert compute_sha256(sources[status]) == record.sha256
            with service.open(records["ATIVO"]) as pdf:
                assert pdf.page_count
            with service.open(records["ARQUIVADO"]) as docx:
                assert docx.page_count
            assert LogService(paths.logs_root, student).event("TCC_OPEN", records["ATIVO"])
            checked("originais PDF/DOCX, consulta, acervo e Lixeira")

            journal = ImportJournal(service.storage)
            batch_id = journal.new_id()
            journal.run(batch_id, admin, lambda *_: None, lambda *_: None, lambda: True,
                        mode="manual", requests=[ImportRequest(sources["LOTE"], COURSE)])
            assert any(entry[1] == batch_id for entry in journal.interrupted(admin))
            before = snapshot(paths.library_root)
            checked("lote interrompido e biblioteca parada")

            backup, restored = root / "Backup", root / "Restaurado"
            count = maintenance(candidate, root, "backup", paths.library_root, config.path, backup)
            assert maintenance(candidate, root, "verify", backup) == count
            assert maintenance(candidate, root, "restore", backup, restored) == count
            assert snapshot(paths.library_root) == before
            checked("backup, SHA-256, restauração isolada e origem preservada")

            live_paths, live_users, live_service = library(restored / "Library", admin)
            restored_settings = SettingsService(restored / "App" / "Data" / "settings.json", live_paths.library_root)
            loaded = restored_settings.load()
            assert Path(loaded.library_root).resolve() == paths.library_root.resolve()
            loaded.library_root = str(live_paths.library_root)
            restored_settings.save(loaded)
            SharedSettingsService(live_paths.data_root).apply(loaded)
            assert loaded.viewer_cache_size == 4
            assert COURSE in live_service.active_courses()
            active = {record.id: record for record in live_service.list()}
            for status in ("ATIVO", "ARQUIVADO", "REVISAO"):
                item = active[records[status].id]
                assert item.status == status and compute_sha256(live_service.storage.get_document_source(item)) == item.sha256
            assert records["LIXEIRA"].id in {row["trash_id"] for row in live_service.storage.list_trash()}
            assert any(row["eventType"] == "TCC_OPEN" for row in live_service.logger.read())
            checked("catálogo, documentos, configurações, cursos e histórico restaurados")

            live_auth = LocalAuthenticationProvider(live_users)
            assert live_auth.authenticate_admin(ADMIN_MAIL, ADMIN_PASSWORD)
            assert live_auth.authenticate(STUDENT_MAIL, STUDENT_PASSWORD)
            PasswordRecovery(live_users).redeem(STUDENT_MAIL, code, "SenhaNovaEstudante48", "SenhaNovaEstudante48")
            AdminRecoveryService(live_users).redeem(ADMIN_MAIL, key, "SenhaNovaAdministracao21", "SenhaNovaAdministracao21")
            assert live_auth.authenticate(STUDENT_MAIL, "SenhaNovaEstudante48")
            new_admin = live_auth.authenticate_admin(ADMIN_MAIL, "SenhaNovaAdministracao21")
            assert new_admin
            resumed = ImportJournal(live_service.storage)
            assert any(entry[1] == batch_id for entry in resumed.interrupted(new_admin))

            def runner(requests, progress, cancelled):
                return BatchImportService(live_service).run(requests, new_admin, progress, cancelled)

            result = resumed.run(batch_id, new_admin, runner, lambda *_: None, lambda: False, mode="manual")
            assert result.counts["INTEGRADO"] + result.counts["REVISAO"] == 1
            checked("retomada e recuperação offline de estudante e ADMIN")

            # Exercita troca de pacote sem copiar dados reais ou mudar atalhos da Fatec.
            app, archived = root / "App", root / "App-anterior"
            shutil.copytree(previous.parent, app)
            app_config = app / "Data" / "settings.json"
            app_config.parent.mkdir(exist_ok=True)
            shutil.copyfile(restored_settings.path, app_config)
            config_digest = compute_sha256(app_config)
            app.rename(archived)
            shutil.copytree(candidate.parent, app)
            shutil.copyfile(archived / "Data" / "settings.json", app / "Data" / "settings.json")
            assert compute_sha256(app / candidate.name) == report["exe_sha256"]
            execute(app / candidate.name, root, "--self-test", root / "atualizacao.json")
            app.rename(root / "App-candidata")
            archived.rename(app)
            assert compute_sha256(app / previous.name) == report["rollback_exe_sha256"]
            assert compute_sha256(app / "Data" / "settings.json") == config_digest
            execute(app / previous.name, root, "--self-test", root / "rollback.json")
            assert snapshot(paths.library_root) == before
            checked("troca e retorno de pacotes por hash, settings preservado e autotestes")
            report["arquivos_verificados"] = count
            report["ok"] = True
    finally:
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("previous", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rehearsal(args.candidate.resolve(), args.previous.resolve(), args.output.resolve())
