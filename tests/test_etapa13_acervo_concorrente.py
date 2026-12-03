"""Etapa 13 — duplicidade do acervo sob concorrência real (processos separados).

Sincronização determinística: os processos esperam um arquivo "largada" antes
de importar, então disputam o lock do catálogo ao mesmo tempo.
"""
import json
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.services.batch_import_service import BatchImportService, ImportRequest
from src.services.hash_service import compute_sha256
from src.services.library_paths import LibraryPaths
from src.services.tcc_service import TccService
from src.storage.local_storage import LocalFolderStorage
from tests import synthetic_docs as sd

ROOT = Path(__file__).resolve().parents[1]
ADMIN = SimpleNamespace(role="ADMIN", user_id="adm", ra="", nome="Equipe")
WORKER = r"""
import sys, time
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from unittest.mock import Mock
from src.services.batch_import_service import BatchImportService, ImportRequest
from src.services.tcc_service import TccService
from src.storage.local_storage import LocalFolderStorage
library, source, course, start = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], Path(sys.argv[5])
storage = LocalFolderStorage(library / "TCCs", library / "Dados" / "courses.json", library / "Lixeira")
service = TccService(storage, Mock())
while not start.exists():
    time.sleep(.005)
summary = BatchImportService(service).run([ImportRequest(source, course)], SimpleNamespace(role="ADMIN"))
print(summary.outcomes[0].status)
"""


@pytest.fixture
def lib(tmp_path):
    paths = LibraryPaths(tmp_path / "Library"); paths.ensure_structure()
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    for name in ("DSM", "Gestão Empresarial", "ADS"):
        storage.add_course(name)
    return SimpleNamespace(paths=paths, storage=storage, service=TccService(storage, Mock()), tmp=tmp_path)


def _records(lib):
    return [json.loads(path.read_text(encoding="utf-8")) for path in lib.paths.tcc_root.rglob("metadata.json")]


def _assert_single_valid(lib, digest):
    records = [row for row in _records(lib) if row["sha256"] == digest]
    assert len(records) == 1
    folders = [path for path in lib.paths.tcc_root.glob("*/*") if path.is_dir()]
    assert all((folder / "metadata.json").exists() for folder in folders)  # sem pastas órfãs
    document = lib.paths.tcc_root / records[0]["referencia_documento"]
    assert compute_sha256(document) == digest


@pytest.mark.parametrize("round_", range(3))
def test_independent_processes_same_content_different_names_and_courses(lib, round_):
    original = sd.cover_tcc(lib.tmp / "origem" / "a.pdf", filler_pages=0)
    digest = compute_sha256(original)
    copies = []
    for index, course in enumerate(("DSM", "Gestão Empresarial", "ADS")):
        copy = lib.tmp / "origem" / f"nome-{index}.pdf"; shutil.copy2(original, copy); copies.append((copy, course))
    start = lib.tmp / "largada"
    processes = [subprocess.Popen([sys.executable, "-c", WORKER, str(ROOT), str(lib.paths.library_root), str(path), course, str(start)],
                                  stdout=subprocess.PIPE, text=True) for path, course in copies]
    time.sleep(1.5)  # todos importados e aguardando a largada
    start.write_text("ok")
    statuses = sorted(process.communicate(timeout=180)[0].strip() for process in processes)
    assert statuses.count("DUPLICADO") == 2 and len(statuses) == 3 and statuses.count("DUPLICADO") + sum(
        status in {"INTEGRADO", "REVISAO"} for status in statuses) == 3
    _assert_single_valid(lib, digest)
    assert all(compute_sha256(path) == digest for path, _course in copies)  # originais intactos


def test_archived_and_trashed_documents_block_reimport_from_any_path(lib):
    first, second = sd.cover_tcc(lib.tmp / "a.pdf", filler_pages=0), sd.cover_tcc(lib.tmp / "b.pdf", filler_pages=0, authors=("OUTRA PESSOA",))
    engine = BatchImportService(lib.service)
    engine.run([ImportRequest(first, "DSM"), ImportRequest(second, "ADS")], ADMIN)
    by_name = {tcc.nome_arquivo_original: tcc for tcc in lib.service.list()}
    lib.service.archive(by_name["a.pdf"], ADMIN)
    lib.service.trash(by_name["b.pdf"], ADMIN, "teste")
    for path, course in ((first, "ADS"), (second, "DSM")):
        renamed = lib.tmp / f"renomeado-{path.name}"; shutil.copy2(path, renamed)
        outcome = engine.run([ImportRequest(renamed, course)], ADMIN).outcomes[0]
        assert outcome.status in {"DUPLICADO", "DUPLICADO_LIXEIRA"}
        with pytest.raises(ValueError):
            lib.service.add(renamed, selected_course=course)  # cadastro manual também recusa
    assert len(_records(lib)) == 1 and len(lib.storage.list_trash()) == 1


@pytest.mark.parametrize("round_", range(5))
def test_import_racing_restore_keeps_one_record(lib, round_):
    source = sd.cover_tcc(lib.tmp / "doc.pdf", filler_pages=0)
    digest = compute_sha256(source)
    lib.service.add(source, selected_course="DSM")
    tcc = lib.service.list()[0]
    lib.service.trash(tcc, ADMIN)
    copy = lib.tmp / "copia.pdf"; shutil.copy2(source, copy)
    barrier = threading.Barrier(2)
    results = {}

    def restore():
        barrier.wait()
        try:
            results["restore"] = LocalFolderStorage(lib.paths.tcc_root, lib.paths.courses_path, lib.paths.trash_root).restore_from_trash(tcc.id, ADMIN)
        except (FileExistsError, ValueError) as error:
            results["restore"] = error

    def importer():
        barrier.wait()
        other = TccService(LocalFolderStorage(lib.paths.tcc_root, lib.paths.courses_path, lib.paths.trash_root), Mock())
        results["import"] = BatchImportService(other).run([ImportRequest(copy, "ADS")], ADMIN).outcomes[0].status
    threads = [threading.Thread(target=restore), threading.Thread(target=importer)]
    for thread in threads: thread.start()
    for thread in threads: thread.join(120)
    _assert_single_valid(lib, digest)
    in_trash = lib.storage.list_trash()
    restored = not isinstance(results["restore"], Exception)
    assert restored != (results["import"] in {"INTEGRADO", "REVISAO"})  # exatamente um caminho venceu
    assert len(in_trash) == (0 if restored else 1)
