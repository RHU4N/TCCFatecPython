"""Trabalho do MuPDF em um processo auxiliar, serial, sem travar o Qt nem o SMB.

O PyMuPDF não admite múltiplas threads:
https://pymupdf.readthedocs.io/en/latest/recipes-multiprocessing.html
Só dados simples atravessam os processos; documentos nativos, nunca.

Recuperação: se o auxiliar morrer (documento malformado, falta de memória), o
executor é descartado e outro nasce no próximo pedido. Documentos abertos no
processo morto são invalidados por um número de geração e precisam ser
reabertos pelo usuário; nenhum trabalho é repetido automaticamente, para que
um documento que derruba o MuPDF não entre em laço. Reinícios têm limite.
"""
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from pathlib import Path
from threading import Lock, Thread
import time
import uuid

MAX_RESTARTS = 3
RESTART_WINDOW_SECONDS = 60

_pool = None
_generation = 0
_restarts = []  # instantes monotônicos dos reinícios recentes
_pool_lock = Lock()
_documents = {}  # preenchido somente no processo auxiliar
_listeners = []


class DocumentRuntimeRestarted(RuntimeError):
    """O processo que tinha o documento foi substituído; reabra a consulta."""


class DocumentRuntimeUnavailable(RuntimeError):
    """Falhas demais do processo auxiliar em pouco tempo."""


def add_restart_listener(callback):
    """``callback(evento, detalhes)``, para registrar reinícios no histórico."""
    _listeners.append(callback)


def _notify(event, details):
    for callback in list(_listeners):
        try:
            callback(event, details)
        except Exception:
            pass


def current_generation():
    return _generation


def _discard_locked(pool, reason):
    """Descarta um executor quebrado; quem chama já tem ``_pool_lock``."""
    global _pool
    if pool is not None and _pool is pool:
        _pool = None
        # Nunca encerrar o executor dentro da própria thread de gerência: os callbacks
        # rodam nela, com o lock interno adquirido.
        Thread(target=_shutdown_quietly, args=(pool,), daemon=True, name="mupdf-runtime-cleanup").start()
        _notify("DOCUMENT_RUNTIME_FAILED", reason)


def _shutdown_quietly(pool):
    try:
        pool.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass


def _ensure_pool_locked():
    """Executor atual ou um novo, respeitando o limite de reinícios."""
    global _pool, _generation
    if _pool is not None:
        return _pool
    now = time.monotonic()
    _restarts[:] = [stamp for stamp in _restarts if now - stamp < RESTART_WINDOW_SECONDS]
    if _generation and len(_restarts) >= MAX_RESTARTS:
        raise DocumentRuntimeUnavailable("O processo de leitura de documentos falhou repetidamente. Aguarde um minuto ou reinicie o aplicativo.")
    if _generation:
        _restarts.append(now)
        _notify("DOCUMENT_RUNTIME_RESTARTED", f"generation={_generation + 1}")
    _generation += 1
    _pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
    return _pool


def submit_document_job(function, *args):
    """Envia uma função importável ao processo auxiliar e devolve o Future.

    ``future.generation`` identifica o processo que atendeu. Um único trabalhador
    mantém a serialização exigida pelo MuPDF.
    """
    with _pool_lock:
        pool = _ensure_pool_locked()
        try:
            future = pool.submit(function, *args)
        except (BrokenProcessPool, RuntimeError):
            # Já estava quebrado (morreu ocioso): substitui uma vez e envia de novo.
            _discard_locked(pool, "submit em processo encerrado")
            pool = _ensure_pool_locked()
            future = pool.submit(function, *args)
        generation = _generation

    def watch(done, owner=pool):
        error = done.exception() if not done.cancelled() else None
        if isinstance(error, BrokenProcessPool):
            with _pool_lock:
                _discard_locked(owner, "processo auxiliar encerrado inesperadamente")

    future.generation = generation
    future.add_done_callback(watch)
    return future


def shutdown_document_runtime(wait=False):
    """Descarta o executor atual. No fim da GUI, espere depois de drenar seus workers."""
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool:
        pool.shutdown(wait=wait, cancel_futures=True)


def extract_metadata(source, filename=None):
    from src.services.metadata_extraction_service import MetadataExtractionService
    return MetadataExtractionService().extract(source, filename=filename)


def validate_document(source):
    from src.services.document_handlers import handler_for
    handler_for(source).validate(source)


def open_remote_document(source):
    """(no auxiliar) Abre e mantém o documento; devolve token e número de páginas."""
    import pymupdf as fitz
    from src.services.document_handlers import handler_for
    path = Path(source)
    if path.suffix.casefold() == ".pdf":
        # Uma leitura de rede por consulta; páginas e miniaturas usam a memória.
        document = fitz.open(stream=path.read_bytes(), filetype="pdf")
        if document.needs_pass or not document.page_count:
            document.close()
            raise ValueError("PDF vazio ou protegido por senha.")
    else:
        document = handler_for(path).open(path)
    token = uuid.uuid4().hex
    _documents[token] = document
    return {"token": token, "page_count": document.page_count}


def render_remote_page(token, page, zoom, thumbnails):
    """(no auxiliar) Rasteriza a página e até seis miniaturas, com teto de pixels."""
    import pymupdf as fitz
    document = _documents.get(token)
    if document is None:
        raise DocumentRuntimeRestarted("O documento não está mais aberto no processo de leitura. Reabra a consulta.")

    def raster(index, scale, thumbnail=False):
        rect = document[index].rect
        if thumbnail:
            scale = min(scale, 115 / max(1, rect.width), 150 / max(1, rect.height))
        # Limita a memória em páginas enormes ou malformadas e em estações modestas.
        scale = min(scale, (12_000_000 / max(1, rect.width * rect.height)) ** .5)
        raw = document[index].get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csRGB)
        return raw.samples, raw.width, raw.height, raw.stride, (rect.width, rect.height)

    # Uma página em cache pode precisar só de miniaturas. Limita também o pedido, para
    # que ele não rasterize o documento inteiro.
    thumbnails = list(dict.fromkeys(thumbnails))[:6]
    return (raster(page, zoom) if page is not None else None), [(index, raster(index, .18, thumbnail=True)) for index in thumbnails]


def close_remote_document(token):
    document = _documents.pop(token, None)
    if document is not None:
        document.close()


class RemoteDocument:
    """Handle do documento e da geração que o abriu; não sobrevive a reinício do filho."""
    def __init__(self, descriptor, generation=None):
        self.token = descriptor["token"]
        self.page_count = descriptor["page_count"]
        self.generation = generation if generation is not None else descriptor.get("generation", current_generation())
        self.is_closed = False

    @property
    def stale(self):
        """True quando o documento pertence a um processo que não existe mais."""
        # O executor morto é descartado antes de o próximo pedido avançar a geração. Nesse
        # intervalo as páginas em cache também são inválidas, e fechar um token morto não
        # deve criar outro processo só para isso.
        return self.generation != current_generation() or _pool is None

    def render_future(self, page, zoom, thumbnails):
        """Pede a página; recusa quando o processo que abriu o documento já foi trocado."""
        if self.is_closed:
            raise RuntimeError("O documento já foi fechado.")
        if self.stale:
            # Nunca enviar um token de processo morto ao substituto.
            raise DocumentRuntimeRestarted("O processo de leitura foi reiniciado. Reabra o documento para continuar.")
        return submit_document_job(render_remote_page, self.token, page, zoom, thumbnails)

    def close(self):
        if not self.is_closed:
            self.is_closed = True
            if not self.stale:
                try:
                    submit_document_job(close_remote_document, self.token)
                except Exception:
                    pass
