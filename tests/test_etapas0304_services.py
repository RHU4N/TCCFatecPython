"""Etapas 03/04 — services: recovery, password change, courses, users, reprocessing, integrity."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
import pytest

from src.models.user import User
from src.services.authentication import LocalAuthenticationProvider, SessionContext
from src.services.course_catalog import CourseCatalog, CourseConflict
from src.services.hash_service import compute_sha256
from src.services.integrity_service import LibraryIntegrityService
from src.services.login_throttle import LoginThrottle, LoginThrottled
from src.services.password_recovery import ALPHABET, GENERIC_FAILURE, PasswordRecovery, generate_code, normalize_code
from src.services.tcc_service import TccService
from src.services.user_repository import UserRepository
from src.storage.local_storage import LocalFolderStorage

ADMIN = SimpleNamespace(role="ADMIN", nome="Equipe", ra="biblioteca", user_id="adm")
STUDENT = SimpleNamespace(role="STUDENT", nome="Aluno", ra="1")


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "Library"
    users = UserRepository(root / "Contas" / "users.json", root / "Dados" / "courses.json")
    users.courses_path.parent.mkdir(parents=True)
    users.courses_path.write_text(json.dumps(["ADS", "Gestão Empresarial"]), encoding="utf-8")
    users.bootstrap_admin("biblioteca", "Equipe da biblioteca", "senha-admin-1", "equipe@cps.sp.gov.br")
    student = users.register_student("1001", "Ana Maria Silva", "ana@aluno.cps.sp.gov.br", "ADS", "senha-aluno-1", "senha-aluno-1")
    return SimpleNamespace(root=root, users=users, student=student)


# ---------------------------------------------------------------- recovery
def test_code_generation_uses_secure_alphabet_and_entropy():
    codes = {generate_code() for _ in range(200)}
    assert len(codes) == 200
    for code in codes:
        raw = normalize_code(code)
        assert len(raw) == 12 and set(raw) <= set(ALPHABET) and code.count("-") == 2


def test_recovery_issue_redeem_single_use_and_no_secret_stored(lib):
    logger = Mock(); recovery = PasswordRecovery(lib.users, logger)
    code, expires = recovery.issue(lib.student.id, ADMIN)
    stored = recovery.path.read_text(encoding="utf-8")
    assert normalize_code(code) not in stored and code not in stored and lib.student.id in stored
    assert lib.student.id in recovery.pending()
    user = recovery.redeem("ana@aluno.cps.sp.gov.br", code.lower().replace("-", " "), "nova-senha-2", "nova-senha-2")
    assert user.id == lib.student.id
    auth = LocalAuthenticationProvider(lib.users)
    assert auth.authenticate("1001", "nova-senha-2") and auth.authenticate("1001", "senha-aluno-1") is None
    assert recovery.pending() == {}
    with pytest.raises(ValueError, match="Não foi possível recuperar"):
        recovery.redeem("1001", code, "outra-senha-3", "outra-senha-3")
    for call in logger.event.call_args_list:
        assert normalize_code(code) not in json.dumps([str(arg) for arg in call.args] + [str(value) for value in call.kwargs.values()])
    events = [call.args[0] for call in logger.event.call_args_list]
    assert events[:2] == ["PASSWORD_RECOVERY_ISSUED", "PASSWORD_RECOVERY_COMPLETED"] and events[-1] == "PASSWORD_RECOVERY_FAILED"


def test_recovery_rejects_wrong_code_other_user_expired_and_inactive(lib):
    other = lib.users.register_student("2002", "Bruno Costa Lima", "bruno@aluno.cps.sp.gov.br", "ADS", "senha-aluno-1", "senha-aluno-1")
    now = [datetime.now(timezone.utc)]
    recovery = PasswordRecovery(lib.users, clock=lambda: now[0])
    code, _ = recovery.issue(lib.student.id, ADMIN)
    for identifier, value in (("1001", "AAAA-BBBB-CCCC"), ("2002", code), ("999999", code)):
        with pytest.raises(ValueError) as error:
            recovery.redeem(identifier, value, "nova-senha-2", "nova-senha-2")
        assert str(error.value).startswith(GENERIC_FAILURE)
    now[0] += timedelta(hours=25)
    with pytest.raises(ValueError): recovery.redeem("1001", code, "nova-senha-2", "nova-senha-2")
    now[0] = datetime.now(timezone.utc)
    code2, _ = recovery.issue(other.id, ADMIN)
    current = lib.users.get(other.id); current.active = False; lib.users.update(current)
    with pytest.raises(ValueError): recovery.redeem("2002", code2, "nova-senha-2", "nova-senha-2")
    with pytest.raises(ValueError, match="inativa"): recovery.issue(other.id, ADMIN)


def test_new_code_replaces_previous_and_cancel_revokes(lib):
    recovery = PasswordRecovery(lib.users)
    first, _ = recovery.issue(lib.student.id, ADMIN)
    second, _ = recovery.issue(lib.student.id, ADMIN)
    with pytest.raises(ValueError): recovery.redeem("1001", first, "nova-senha-2", "nova-senha-2")
    assert recovery.cancel(lib.student.id, ADMIN) is True
    with pytest.raises(ValueError): recovery.redeem("1001", second, "nova-senha-2", "nova-senha-2")
    assert recovery.cancel(lib.student.id, ADMIN) is False


def test_admin_reset_invalidates_outstanding_code(lib):
    recovery = PasswordRecovery(lib.users)
    code, _ = recovery.issue(lib.student.id, ADMIN)
    lib.users.reset_password(lib.users.get(lib.student.id), "temporaria-1", temporary=True)
    with pytest.raises(ValueError): recovery.redeem("1001", code, "nova-senha-2", "nova-senha-2")


def test_student_cannot_issue_or_cancel(lib):
    recovery = PasswordRecovery(lib.users)
    for call in (lambda: recovery.issue(lib.student.id, STUDENT), lambda: recovery.cancel(lib.student.id, STUDENT), lambda: recovery.issue(lib.student.id, None)):
        with pytest.raises(PermissionError): call()
    assert not recovery.path.exists()


def test_concurrent_redeem_of_the_same_code_has_one_winner(lib):
    code, _ = PasswordRecovery(lib.users).issue(lib.student.id, ADMIN)
    barrier = threading.Barrier(4)
    def attempt(index):
        recovery = PasswordRecovery(UserRepository(lib.users.path, lib.users.courses_path))  # "another PC"
        barrier.wait()
        try:
            recovery.redeem("1001", code, f"senha-pc-{index}", f"senha-pc-{index}"); return index
        except ValueError:
            return None
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(attempt, range(4)))
    winners = [value for value in results if value is not None]
    assert len(winners) == 1
    assert LocalAuthenticationProvider(lib.users).authenticate("1001", f"senha-pc-{winners[0]}")


def test_recovery_attempts_are_throttled(lib):
    recovery = PasswordRecovery(lib.users, throttle=LoginThrottle(threshold=3))
    recovery.issue(lib.student.id, ADMIN)
    for _ in range(3):
        with pytest.raises(ValueError): recovery.redeem("1001", "XXXX-XXXX-XXXX", "nova-senha-2", "nova-senha-2")
    with pytest.raises(LoginThrottled): recovery.redeem("1001", "XXXX-XXXX-XXXX", "nova-senha-2", "nova-senha-2")


def test_recovery_new_password_follows_policy(lib):
    recovery = PasswordRecovery(lib.users)
    code, _ = recovery.issue(lib.student.id, ADMIN)
    with pytest.raises(ValueError): recovery.redeem("1001", code, "12345678", "12345678")
    with pytest.raises(ValueError, match="não conferem"): recovery.redeem("1001", code, "nova-senha-2", "nova-senha-3")
    recovery.redeem("1001", code, "nova-senha-2", "nova-senha-2")  # still usable after policy errors


# ------------------------------------------------------------ passwords
def test_temporary_password_forces_change_then_clears(lib):
    user = lib.users.reset_password(lib.users.get(lib.student.id), "temporaria-1", temporary=True)
    session = LocalAuthenticationProvider(lib.users).authenticate("1001", "temporaria-1")
    assert session.must_change_password and user.must_change_password
    lib.users.change_password(lib.student.id, "temporaria-1", "definitiva-2", "definitiva-2")
    session = LocalAuthenticationProvider(lib.users).authenticate("1001", "definitiva-2")
    assert not session.must_change_password and LocalAuthenticationProvider(lib.users).authenticate("1001", "temporaria-1") is None


def test_change_password_requires_current_policy_and_new_salt(lib):
    before = lib.users.get(lib.student.id)
    with pytest.raises(ValueError, match="senha atual"): lib.users.change_password(lib.student.id, "errada-1", "nova-senha-2", "nova-senha-2")
    with pytest.raises(ValueError): lib.users.change_password(lib.student.id, "senha-aluno-1", "12345678", "12345678")
    with pytest.raises(ValueError, match="diferente"): lib.users.change_password(lib.student.id, "senha-aluno-1", "senha-aluno-1", "senha-aluno-1")
    lib.users.change_password(lib.student.id, "senha-aluno-1", "nova-senha-2", "nova-senha-2")
    after = lib.users.get(lib.student.id)
    assert after.password_salt != before.password_salt and after.password_changed_at


def test_old_accounts_without_new_fields_still_load(lib):
    rows = json.loads(lib.users.students_path.read_text(encoding="utf-8"))
    for row in rows:
        row.pop("must_change_password", None); row.pop("password_changed_at", None)
    lib.users.students_path.write_text(json.dumps(rows), encoding="utf-8")
    user = lib.users.get(lib.student.id)
    assert user.must_change_password is False and user.password_changed_at == ""
    assert User.from_dict(dict(rows[0], must_change_password="sim")).must_change_password is True


# -------------------------------------------------------------- courses
def test_legacy_list_is_read_and_converted_with_backup(lib):
    catalog = CourseCatalog(lib.users.courses_path, Mock())
    ids = [row["id"] for row in catalog.list()]
    assert ids == [row["id"] for row in CourseCatalog(lib.users.courses_path).list()]  # stable before writing
    catalog.add("Desenvolvimento de Software Multiplataforma", ADMIN, aliases=["DSM"])
    raw = json.loads(lib.users.courses_path.read_text(encoding="utf-8"))
    assert raw["version"] == 2 and len(raw["courses"]) == 3
    backup = lib.users.courses_path.with_name("courses.v1.backup.json")
    assert json.loads(backup.read_text(encoding="utf-8")) == ["ADS", "Gestão Empresarial"]
    assert [row["id"] for row in catalog.list() if row["nome"] == "ADS"] == ids[:1]


def test_course_crud_duplicates_aliases_and_admin_only(lib):
    catalog = CourseCatalog(lib.users.courses_path)
    dsm = catalog.add("Desenvolvimento de Software Multiplataforma", ADMIN, aliases=["DSM"])
    assert catalog.add("  desenvolvimento de software multiplataforma ", ADMIN)["id"] == dsm["id"]  # idempotent
    with pytest.raises(CourseConflict): catalog.add("Outro", ADMIN, aliases=["dsm"])
    with pytest.raises(PermissionError): catalog.add("Curso X", STUDENT)
    assert catalog.resolve("dsm")["id"] == dsm["id"]
    renamed = catalog.update(dsm["id"], ADMIN, name="Software Multiplataforma")
    assert "Desenvolvimento de Software Multiplataforma" in renamed["aliases"] and "DSM" in renamed["aliases"]
    with pytest.raises(CourseConflict): catalog.update(dsm["id"], ADMIN, name="ADS")
    with pytest.raises(CourseConflict, match="outro computador"):
        catalog.update(dsm["id"], ADMIN, name="X", expected_updated_at="antigo")
    catalog.set_active(dsm["id"], False, ADMIN)
    assert "Software Multiplataforma" not in catalog.active_names() and "Software Multiplataforma" in catalog.names()
    assert "Software Multiplataforma" not in lib.users.registration_courses()
    catalog.set_active(dsm["id"], True, ADMIN)
    with pytest.raises(CourseConflict, match="vínculos"): catalog.remove(dsm["id"], ADMIN, {"TCCs": 2, "Usuários": 0})
    catalog.remove(dsm["id"], ADMIN, {"TCCs": 0, "Usuários": 0})
    assert catalog.resolve("DSM") is None


def test_rename_keeps_documents_untouched_and_resolves_labels(tmp_path):
    storage = LocalFolderStorage(tmp_path / "Library" / "TCCs", tmp_path / "Library" / "Dados" / "courses.json")
    storage.add_course("DSM")
    pdf = tmp_path / "a.pdf"; document = pymupdf.open(); document.new_page(); document.save(pdf); document.close()
    item = storage.add_tcc(pdf, titulo="Trabalho", autores=["Ana"], curso="DSM", ano="2024")
    source = storage.get_document_source(item); digest = compute_sha256(source)
    meta_before = (source.parent / "metadata.json").read_bytes()
    service = TccService(storage, Mock())
    course = storage.course_catalog.resolve("DSM")
    storage.course_catalog.update(course["id"], ADMIN, name="Desenvolvimento de Software Multiplataforma")
    service.relabel_courses()
    current = service.list()[0]
    assert current.curso == "DSM" and current.curso_exibicao == "Desenvolvimento de Software Multiplataforma"
    assert service.search(curso="Desenvolvimento de Software Multiplataforma") == [current]
    assert compute_sha256(source) == digest and (source.parent / "metadata.json").read_bytes() == meta_before
    assert source.parent.parent.name == "DSM"
    service.trash(current, ADMIN)
    restored = service.restore_from_trash(current.id, ADMIN)
    assert compute_sha256(service.storage.get_document_source(restored)) == digest and restored.curso_exibicao.startswith("Desenvolvimento")


def test_concurrent_course_edits_do_not_overwrite_silently(lib):
    catalog = CourseCatalog(lib.users.courses_path)
    row = catalog.add("Logística", ADMIN)
    catalog.update(row["id"], ADMIN, name="Logística Integrada", expected_updated_at=row["updated_at"])
    with pytest.raises(CourseConflict):
        catalog.update(row["id"], ADMIN, name="Logística Empresarial", expected_updated_at=row["updated_at"])


def test_unknown_course_on_import_goes_to_review(tmp_path):
    storage = LocalFolderStorage(tmp_path / "TCCs", tmp_path / "Dados" / "courses.json")
    storage.add_course("ADS")
    service = TccService(storage, Mock())
    service._extract_metadata = lambda source, course, data: {"titulo": "T", "autores": ["A B"], "curso": course or "Curso Histórico", "ano": "2020"}
    meta = service.prepare_metadata(Path("x.pdf"), "")
    assert meta["status"] == "REVISAO" and meta["evidencias_metadados"]["curso"]["aceito"] is False and meta["curso"] == "Curso Histórico"
    assert service.prepare_metadata(Path("x.pdf"), "ADS")["status"] == "ATIVO"


# ---------------------------------------------------------------- users
def test_user_course_creation_change_and_revision_conflict(lib):
    user = lib.users.create("3003", "Carla Dias Souza", "senha-aluno-1", "carla@aluno.cps.sp.gov.br", curso="gestao empresarial")
    assert user.curso == "Gestão Empresarial"
    with pytest.raises(ValueError, match="curso cadastrado"):
        lib.users.create("3004", "Davi Lima", "senha-aluno-1", "", curso="Inexistente")
    loaded = lib.users.get(user.id)
    edited = User.from_dict(dict(loaded.to_dict(), curso="ADS")); edited.account_store = "student"
    lib.users.update(edited, expected_updated_at=loaded.updated_at)
    assert lib.users.get(user.id).curso == "ADS"
    stale = User.from_dict(dict(loaded.to_dict(), nome="Outro Nome")); stale.account_store = "student"
    with pytest.raises(ValueError, match="outro computador"):
        lib.users.update(stale, expected_updated_at=loaded.updated_at)


# --------------------------------------------------------- reprocessing
class FakeExtractor:
    def __init__(self, result): self.result = result
    def extract(self, _source, filename=None): return dict(self.result)
    @staticmethod
    def merge_without_overwriting_manual(tcc, extracted):
        from src.services.metadata_extraction_service import MetadataExtractionService
        return MetadataExtractionService.merge_without_overwriting_manual(tcc, extracted)


def test_reprocess_preview_reports_changes_and_preserves_document(tmp_path):
    storage = LocalFolderStorage(tmp_path / "TCCs")
    pdf = tmp_path / "a.pdf"; document = pymupdf.open(); document.new_page(); document.save(pdf); document.close()
    item = storage.add_tcc(pdf, titulo="Título antigo", autores=["Ana Silva"], curso="ADS", ano="2024", orientador="Prof. X",
                           campos_editados_manual=["titulo"])
    digest = compute_sha256(storage.get_document_source(item))
    service = TccService(storage, Mock(), FakeExtractor({"titulo": "Novo", "autores": [], "ano": "2023", "curso": "ADS", "resumo": "Resumo novo"}))
    working, changes = service.preview_reextract(item)
    by_field = {change["campo"]: change for change in changes}
    assert by_field["titulo"]["situacao"] == "manual" and working.titulo == "Título antigo"
    assert by_field["autores"]["situacao"] == "esvazia" and by_field["orientador"]["situacao"] == "esvazia"
    assert by_field["ano"]["situacao"] == "altera" and by_field["resumo"]["situacao"] == "preenche"
    assert item.ano == "2024"  # nothing saved by the preview
    service.apply_reextract(item, working)
    assert item.ano == "2023" and item.status == "REVISAO" and compute_sha256(storage.get_document_source(item)) == digest


# ------------------------------------------------------------ integrity
def test_integrity_detects_any_orphan_document_and_reports_every_category(tmp_path):
    storage = LocalFolderStorage(tmp_path / "TCCs")
    pdf = tmp_path / "a.pdf"; document = pymupdf.open(); document.new_page(); document.save(pdf); document.close()
    item = storage.add_tcc(pdf, titulo="T", autores=["A"], curso="ADS", ano="2024")
    folder = storage.get_document_source(item).parent
    (folder / "copia solta.pdf").write_bytes(pdf.read_bytes())          # extra file in a record folder
    loose = storage.root / "ADS" / "sem-cadastro"; loose.mkdir(); (loose / "TCC Final.docx").write_bytes(b"PK")
    (loose / "~$TCC Final.docx").write_bytes(b"lock")                     # Word lock file: ignored
    bad = storage.root / "ADS" / "ruim"; bad.mkdir(); (bad / "metadata.json").write_text("{x", encoding="utf-8")
    snapshot = {path: path.read_bytes() for path in storage.root.rglob("*") if path.is_file()}
    report = LibraryIntegrityService(storage.root).scan()
    orphans = [issue.path for issue in report.issues if issue.type == "ORFAO"]
    assert any(path.endswith("copia solta.pdf") for path in orphans) and any(path.endswith("TCC Final.docx") and "~$" not in path for path in orphans)
    assert not any("~$" in path for path in orphans) and not any(path.endswith("/document.pdf") for path in orphans)
    summary = report.summary_text()
    for label in ("Metadata sem ID", "ID duplicado", "Ano ausente ou implausível", "Pasta incoerente com o curso", "Revisão pronta para confirmar"):
        assert label in summary
    assert snapshot == {path: path.read_bytes() for path in storage.root.rglob("*") if path.is_file()}
    storage.list_tccs()
    assert storage.last_scan_invalid == ["ADS/ruim/metadata.json"]
    assert TccService(storage, Mock()).invalid_records == ["ADS/ruim/metadata.json"]


def test_year_rule_is_shared_by_review_and_integrity():
    from src.models.tcc import MIN_PLAUSIBLE_YEAR, plausible_year
    from src.services.tcc_service import requires_review
    assert MIN_PLAUSIBLE_YEAR == 1950 and not plausible_year("1949") and plausible_year("1950")
    assert requires_review({"titulo": "T", "autores": ["A"], "curso": "C", "ano": "1949"})
