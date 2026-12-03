import json

import pytest

from src.services.legacy_migration import apply_migration, detect_legacy_library


def test_legacy_migration_dry_run_and_apply_preserve_source(tmp_path):
    source = tmp_path / "old"
    old_tcc = source / "TCCs" / "legacy-id"
    old_tcc.mkdir(parents=True)
    (old_tcc / "document.pdf").write_bytes(b"%PDF-legacy")
    (old_tcc / "metadata.json").write_text(json.dumps({
        "id": "legacy-id", "titulo": "Legado", "curso": "DSM",
        "materia": "não migrar", "palavras_chave": ["software"],
    }), encoding="utf-8")
    (source / "SharedData").mkdir()
    (source / "SharedData" / "users.json").write_text("[]", encoding="utf-8")
    (source / "Data").mkdir()
    (source / "Data" / "catalog.json").write_text(
        '[{"MateriaArea":"ignorar","ExtractedMetadata":{"MateriaArea":"ignorar","PalavrasChave":"software"}}]',
        encoding="utf-8",
    )

    target = tmp_path / "new"
    plan = detect_legacy_library(source, target)
    assert len(plan.tccs) == 1
    assert not target.exists()

    apply_migration(plan)
    destination = target / "TCCs" / "DSM" / "legacy-id"
    migrated = json.loads((destination / "metadata.json").read_text(encoding="utf-8"))
    assert (destination / "document.pdf").read_bytes() == b"%PDF-legacy"
    assert "materia" not in migrated
    assert migrated["palavras_chave"] == ["software"]
    assert (target / "Contas" / "users.json").is_file()
    catalog = json.loads((target / "Dados" / "catalog.json").read_text(encoding="utf-8"))
    assert "MateriaArea" not in catalog[0]
    assert "MateriaArea" not in catalog[0]["ExtractedMetadata"]
    assert catalog[0]["ExtractedMetadata"]["PalavrasChave"] == "software"
    assert (old_tcc / "document.pdf").is_file()


def test_legacy_migration_never_overwrites_destination(tmp_path):
    source = tmp_path / "old"
    old_tcc = source / "TCCs" / "same-id"
    old_tcc.mkdir(parents=True)
    (old_tcc / "document.pdf").write_bytes(b"old")
    (old_tcc / "metadata.json").write_text('{"curso":"DSM"}', encoding="utf-8")
    target_document = tmp_path / "new" / "TCCs" / "DSM" / "same-id" / "document.pdf"
    target_document.parent.mkdir(parents=True)
    target_document.write_bytes(b"keep")

    with pytest.raises(FileExistsError):
        apply_migration(detect_legacy_library(source, tmp_path / "new"))
    assert target_document.read_bytes() == b"keep"
