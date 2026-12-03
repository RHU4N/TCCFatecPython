"""PDF derivado de DOCX: opcional, vinculado ao original e sem efeito na identidade do registro."""

import json
import zipfile
from types import SimpleNamespace

import pymupdf
import pytest
from docx import Document

from scripts.backup_library import create_backup, restore_backup
from src.services import docx_preview
from src.services.batch_import_service import INTEGRADO, REVISAO, BatchImportService, ImportRequest
from src.services.hash_service import compute_sha256
from src.services.integrity_service import LibraryIntegrityService
from src.services.library_paths import LibraryPaths
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.tcc_service import TccService
from src.storage.local_storage import PREVIEW_INFO, PREVIEW_NAME, LocalFolderStorage

ADMIN = SimpleNamespace(role="ADMIN", user_id="qa", ra="", nome="Equipe Sintética", session_id="s")


@pytest.fixture
def env(tmp_path, monkeypatch):
    paths = LibraryPaths(tmp_path / "Library")
    paths.ensure_structure()
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    for course in ("ADS", "DSM"):
        storage.add_course(course)
    events = []
    logger = SimpleNamespace(event=lambda kind, *a, **k: events.append(kind) or True)
    service = TccService(storage, logger, MetadataExtractionService())
    source = tmp_path / "trabalho sintético.docx"
    document = Document()
    document.add_paragraph("Trabalho sintético com texto")
    document.save(source)
    monkeypatch.setattr(docx_preview, "find_converter", lambda: None)

    def run(cancel=lambda: False):
        return BatchImportService(service).run([ImportRequest(source, "ADS")], ADMIN, lambda *_: None, cancel).outcomes[0]

    def fake(pages=3):
        def convert(_source, target):
            with pymupdf.open() as pdf:
                for number in range(pages):
                    pdf.new_page().insert_text((72, 72), f"Derivado sintético {number}")
                pdf.save(target)
        monkeypatch.setattr(docx_preview, "convert", convert)

    return SimpleNamespace(paths=paths, storage=storage, service=service, source=source, events=events, run=run, fake=fake, tmp=tmp_path)


def issues(env, deep=True):
    scan = LibraryIntegrityService(env.paths.tcc_root, env.paths.trash_root, env.paths.data_root / "operacoes", env.paths.courses_path)
    return {issue.type for issue in scan.scan(verify_hashes=deep).issues} - {"ANO_INVALIDO", "REVISAO_PRONTA"}


def folder_of(env, tcc):
    return env.storage.get_document_source(tcc).parent


def test_without_converter_the_import_and_internal_reader_still_work(env):
    outcome = env.run()
    assert outcome.status in {INTEGRADO, REVISAO} and "LibreOffice não encontrado" in outcome.message
    record = env.service.list()[0]
    assert env.storage.preview_source(record) is None
    assert env.service.open_for_viewer(record, ADMIN)["page_count"] == 1
    assert not (folder_of(env, record) / PREVIEW_NAME).exists() and not issues(env)


def test_preview_is_used_by_the_viewer_and_never_becomes_the_document(env):
    env.fake(pages=3)
    digest = compute_sha256(env.source)
    outcome = env.run()
    record = env.service.list()[0]
    folder = folder_of(env, record)
    assert "simplificada" not in outcome.message and "DOCX_PREVIEW_CREATED" in env.events
    assert env.service.open_for_viewer(record, ADMIN)["page_count"] == 3
    assert record.sha256 == digest == compute_sha256(folder / "document.docx") == compute_sha256(env.source)
    metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["referencia_documento"].endswith("document.docx") and "visualizacao" not in json.dumps(metadata)
    assert len(env.service.refresh()) == 1 and not issues(env)
    # Um segundo pedido não converte de novo.
    env.events.clear()
    assert env.service.ensure_preview(record) == "" and "DOCX_PREVIEW_CREATED" not in env.events


def test_preview_follows_course_change_trash_restore_backup_and_restoration(env):
    env.fake()
    env.run()
    record = env.service.list()[0]
    env.service.update(env.storage.current_record(record), {"curso": "DSM"})
    record = env.service.refresh()[0]
    assert env.storage.preview_source(record).parent.parent.name.casefold() == "dsm"
    env.service.trash(record, ADMIN, "ensaio")
    assert (env.paths.trash_root / record.id / PREVIEW_NAME).is_file()
    record = env.service.restore_from_trash(record.id, ADMIN)
    assert env.storage.preview_source(record) and not issues(env)
    settings = env.tmp / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    (env.paths.accounts_root / "admins.json").write_text("[]", encoding="utf-8")
    create_backup(env.paths.library_root, settings, env.tmp / "copia")
    restore_backup(env.tmp / "copia", env.tmp / "volta")
    back = LibraryPaths(env.tmp / "volta" / "Library")
    storage = LocalFolderStorage(back.tcc_root, back.courses_path, back.trash_root)
    assert storage.preview_source(storage.list_tccs(strict=True)[0])


@pytest.mark.parametrize("damage", ["pdf", "info", "other", "missing"])
def test_damaged_or_foreign_preview_is_ignored_and_reported(env, damage):
    env.fake()
    env.run()
    record = env.service.list()[0]
    folder = folder_of(env, record)
    if damage == "pdf":
        (folder / PREVIEW_NAME).write_bytes((folder / PREVIEW_NAME).read_bytes() + b"x")
    elif damage == "info":
        (folder / PREVIEW_INFO).write_text("{quebrado", encoding="utf-8")
    elif damage == "other":
        raw = json.loads((folder / PREVIEW_INFO).read_text(encoding="utf-8"))
        (folder / PREVIEW_INFO).write_text(json.dumps({**raw, "origem_sha256": "0" * 64}), encoding="utf-8")
    else:
        (folder / PREVIEW_NAME).unlink()
    assert env.storage.preview_source(record) is None
    assert env.service.open_for_viewer(record, ADMIN)["page_count"] == 1  # leitor interno
    assert issues(env) == {"VISUALIZACAO_INVALIDA"}
    assert env.service.ensure_preview(record) == "" and env.storage.preview_source(record) and not issues(env)


@pytest.mark.parametrize("error", [TimeoutError("demora"), OSError("disco"), ValueError("sem pdf")])
def test_conversion_failure_keeps_the_import(env, monkeypatch, error):
    def broken(*_args):
        raise error

    monkeypatch.setattr(docx_preview, "convert", broken)
    outcome = env.run()
    record = env.service.list()[0]
    assert outcome.status in {INTEGRADO, REVISAO} and "simplificada" in outcome.message
    assert "DOCX_PREVIEW_FAILED" in env.events and env.service.open_for_viewer(record, ADMIN)["page_count"] == 1


def test_reprocessing_generates_a_missing_preview(env):
    env.run()
    record = env.service.list()[0]
    env.fake(pages=2)
    working, _changes = env.service.preview_reextract(record)
    env.service.apply_reextract(record, working)
    assert env.storage.preview_source(env.service.refresh()[0])


def test_neutral_copy_removes_external_targets_and_keeps_the_original(tmp_path):
    source, target = tmp_path / "hostil.docx", tmp_path / "copia.docx"
    document = Document()
    document.add_paragraph("Texto")
    document.save(tmp_path / "base.docx")
    link = 'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/%s" Target="%s" TargetMode="External"/>'
    extra = "".join(f'<Relationship Id="rIdX{number}" ' + link % item for number, item in enumerate((
        ("image", "http://example.invalid/a.png"), ("attachedTemplate", r"\\servidor\modelo.dotm"), ("hyperlink", "https://example.invalid/pagina"))))
    fields = "".join(f'<w:p><w:r><w:instrText> {code} </w:instrText></w:r></w:p>' for code in (
        r'INCLUDEPICTURE "\\\\servidor\\a.png"', "DDEAUTO calc", "TOC \\o")) + '<w:p><w:fldSimple w:instr=" INCLUDETEXT x "/></w:p>'
    with zipfile.ZipFile(tmp_path / "base.docx") as base, zipfile.ZipFile(source, "w") as output:
        for name in base.namelist():
            text = base.read(name)
            if name == "word/_rels/document.xml.rels":
                text = text.replace(b"</Relationships>", extra.encode() + b"</Relationships>")
            if name == "word/document.xml":
                text = text.replace(b"<w:body>", b"<w:body>" + fields.encode())
            output.writestr(name, text)
    before = compute_sha256(source)
    docx_preview._neutral_copy(source, target)
    with zipfile.ZipFile(target) as copy:
        rels = copy.read("word/_rels/document.xml.rels").decode()
        body = copy.read("word/document.xml").decode()
    assert "a.png" not in rels and "modelo.dotm" not in rels and "https://example.invalid/pagina" in rels
    assert "INCLUDE" not in body and "DDE" not in body and "TOC" in body
    assert compute_sha256(source) == before
    Document(target)


def test_converter_is_searched_only_in_known_folders(tmp_path, monkeypatch):
    for name in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        monkeypatch.setenv(name, str(tmp_path / "vazio"))
    monkeypatch.delenv("BIBLIOTECA_LIBREOFFICE", raising=False)
    assert docx_preview.find_converter() is None
    program = tmp_path / "LibreOffice" / "program"
    program.mkdir(parents=True)
    (program / "soffice.exe").write_bytes(b"")
    monkeypatch.setenv("BIBLIOTECA_LIBREOFFICE", str(tmp_path / "LibreOffice"))
    assert docx_preview.find_converter() == program / "soffice.exe"
    with pytest.raises(docx_preview.ConverterUnavailable):
        monkeypatch.setenv("BIBLIOTECA_LIBREOFFICE", "")
        docx_preview.convert(tmp_path / "x.docx", tmp_path / "x.pdf")
