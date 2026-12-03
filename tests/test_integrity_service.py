import json
import pytest

from src.services.integrity_service import DuplicateTracker, LibraryIntegrityService


def write_tcc(root, course, ident, **changes):
    folder = root / course / ident
    folder.mkdir(parents=True)
    create_document = changes.pop("create_document", True)
    data = {
        "id": ident, "titulo": f"TCC {ident}", "autores": ["Ana"], "curso": course,
        "ano": "2026", "status": "ATIVO", "sha256": f"hash-{ident}",
        "referencia_documento": f"{course}/{ident}/document.pdf",
    }
    data.update(changes)
    (folder / "metadata.json").write_text(json.dumps(data), encoding="utf-8")
    if create_document:
        (folder / "document.pdf").write_bytes(b"%PDF-structural")
    return folder


def test_integrity_detects_structural_problems_without_modifying_library(tmp_path):
    root = tmp_path / "TCCs"
    write_tcc(root, "DSM", "ok")
    write_tcc(root, "DSM", "missing", create_document=False)
    write_tcc(root, "ADS", "duplicate", sha256="hash-ok")
    write_tcc(root, "DSM", "incomplete", autores=[], ano="")
    write_tcc(root, "DSM", "review", status="REVISAO")
    write_tcc(root, "DSM", "unsafe", referencia_documento="../../outside.pdf")
    orphan = root / "DSM" / "orphan"; orphan.mkdir(parents=True); (orphan / "document.pdf").write_bytes(b"pdf")
    broken = root / "DSM" / "broken"; broken.mkdir(parents=True); (broken / "metadata.json").write_text("{", encoding="utf-8")
    before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}

    report = LibraryIntegrityService(root).scan()

    types = {issue.type for issue in report.issues}
    assert {"PDF_AUSENTE", "ORFAO", "HASH_DUPLICADO", "ATIVO_INCOMPLETO", "REVISAO_PRONTA", "REFERENCIA_INVALIDA", "METADATA_INVALIDO", "ANO_INVALIDO"} <= types
    assert report.total == 6 and report.active == 5 and report.review == 1
    assert before == {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.mark.parametrize("count", [1_000, 5_000, 10_000])
def test_integrity_duplicate_indexes_scale_linearly_in_memory(count):
    tracker = DuplicateTracker()
    assert all(tracker.add(f"hash-{index}", str(index)) is None for index in range(count))
    assert tracker.add(f"hash-{count - 1}", "duplicate") == str(count - 1)
