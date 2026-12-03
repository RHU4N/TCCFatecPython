"""O antigo ImportWorker (um cadastro por arquivo) foi substituído pelo motor de
lote unificado; este teste cobre o mesmo contrato com o novo BatchWorker:
progresso por arquivo, falhas individuais sem interromper o lote e resumo."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from src.models.tcc import Tcc
from src.services.batch_import_service import ERRO, INTEGRADO, REVISAO, BatchImportService, ImportRequest
from src.ui.import_dialog import BatchWorker


def test_batch_worker_reports_progress_failures_and_review(tmp_path):
    files = []
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        path = tmp_path / name
        path.write_bytes(name.encode() * 10)
        files.append(path)
    storage = Mock(spec=["list_tccs", "catalog_lock_path"])
    storage.list_tccs.return_value = []
    storage.catalog_lock_path = tmp_path / "catalog"
    service = Mock(spec=["storage", "logger", "prepare_metadata", "commit_prevalidated", "list"])
    service.storage = storage
    service.prepare_metadata.side_effect = [{"x": 1}, {"x": 2}, RuntimeError("falha simulada")]
    service.commit_prevalidated.side_effect = [
        Tcc(id="1", titulo="Completo", autores=["Ana"], curso="ADS", ano="2024", sha256="a" * 64, status="ATIVO"),
        Tcc(id="2", titulo="Incompleto", curso="ADS", sha256="b" * 64, status="REVISAO"),
    ]
    engine = BatchImportService(service)
    requests = [ImportRequest(path, "ADS") for path in files]
    worker = BatchWorker(lambda progress, cancel: engine.run(requests, SimpleNamespace(role="ADMIN"), progress, cancel))
    progress, finished = [], []
    worker.signals.progress.connect(lambda *args: progress.append(args))
    worker.signals.finished.connect(finished.append)
    worker.run()
    summary = finished[0]
    assert [outcome.status for outcome in summary.outcomes] == [INTEGRADO, REVISAO, ERRO]
    assert summary.outcomes[2].message == "falha simulada"
    assert {Path(args[4].source).name for args in progress} == {"a.pdf", "b.pdf", "c.pdf"}
    assert all(path.exists() for path in files)  # origens preservadas
