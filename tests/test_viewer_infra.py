"""Reader regressions use synthetic documents and a controllable process proxy."""
import os
import time
from concurrent.futures import Future

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from src.services import document_runtime as runtime
from src.ui.viewer_view import Viewer


def wait_for(app, predicate):
    deadline = time.monotonic() + 5
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        QTest.qWait(5)
    assert predicate()


def raster(color=255):
    return bytes([color] * 12 * 18 * 3), 12, 18, 36, (595, 842)


class ControlledDocument:
    page_count, stale, is_closed = 1000, False, False

    def __init__(self, running=True):
        self.calls = []
        self.running = running

    def render_future(self, page, zoom, thumbnails):
        future = Future()
        if self.running:
            future.set_running_or_notify_cancel()
        self.calls.append((page, zoom, thumbnails, future))
        return future

    def complete(self):
        page, _zoom, thumbnails, future = self.calls[-1]
        future.set_result((None if page is None else raster(), [(index, raster()) for index in thumbnails]))

    def close(self):
        self.is_closed = True


@pytest.fixture
def controlled():
    app = QApplication.instance() or QApplication([])
    document = ControlledDocument()
    viewer = Viewer(document, "Documento acadêmico sintético", lambda _duration: None, capture_enabled=False)
    yield app, viewer, document
    viewer.close()
    for _page, _zoom, _thumbs, future in document.calls:
        if not future.done():
            future.set_result((raster(), []))
    wait_for(app, lambda: not viewer._render_busy)


def test_fast_navigation_discards_stale_raster_and_keeps_only_latest_job(controlled, monkeypatch):
    app, viewer, document = controlled
    conversions = []
    original = viewer._raster_pixmap
    monkeypatch.setattr(viewer, "_raster_pixmap", lambda raw: (conversions.append(True), original(raw))[1])
    for _ in range(200):
        viewer.go(1)
    assert viewer.page == 200 and len(document.calls) == 1
    assert viewer.page_input.text() == "201"
    assert "201" in viewer.info.text() and "201" in viewer.image.text()
    document.complete()
    wait_for(app, lambda: len(document.calls) == 2)
    assert conversions == [] and document.calls[-1][0] == 200
    document.complete()
    wait_for(app, lambda: not viewer._render_busy)
    assert not viewer.image.pixmap().isNull() and viewer.cache_size == 1
    assert viewer.info.text() == "Página 201 de 1000"


def test_cached_page_gets_missing_thumbnails_without_rasterizing_again(controlled):
    app, viewer, document = controlled
    document.complete()
    wait_for(app, lambda: not viewer._render_busy)
    viewer.render()
    assert len(document.calls) == 1
    # Simulate thumbnail eviction after reading another part of the document.
    viewer.thumbnail_cache.clear()
    viewer.render()
    assert document.calls[-1][0] is None
    document.complete()
    wait_for(app, lambda: not viewer._render_busy)
    assert viewer.cache_size == 1 and len(viewer.thumbnail_cache) <= 7


def test_close_cancels_queued_render_and_releases_visible_images():
    app = QApplication.instance() or QApplication([])
    document = ControlledDocument(running=False)
    closed = []
    viewer = Viewer(document, "Fechamento", lambda _duration: closed.append(True), capture_enabled=False)
    viewer.close()
    wait_for(app, lambda: not viewer._render_busy)
    assert document.calls[0][3].cancelled() and document.is_closed
    assert viewer.document is None and viewer.cache_size == 0
    assert viewer.image.pixmap().isNull() and viewer.thumbnails.count() == 0 and closed == [True]


def test_stale_runtime_never_serves_cached_pages(controlled):
    app, viewer, document = controlled
    document.complete()
    wait_for(app, lambda: not viewer._render_busy)
    document.stale = True
    viewer.render()
    assert viewer.runtime_lost and viewer.viewer_content.isHidden()
    assert viewer.cache_size == 0 and viewer.image.pixmap().isNull()


def test_memory_budget_limits_cache_even_with_large_configured_page_count(controlled, monkeypatch):
    _app, viewer, _document = controlled
    viewer.cache_limit = 20
    monkeypatch.setattr(viewer, "CACHE_BYTES", 90000)
    for page in range(20):
        pixmap = QPixmap(100, 100)
        pixmap.fill(Qt.white)
        viewer.cache[(page, 1)] = pixmap
        viewer._trim_cache()
    assert len(viewer.cache) == 2
    assert (19, 1) in viewer.cache


@pytest.mark.parametrize("width,height", [(1366, 768), (910, 512), (600, 420)])
def test_compact_toolbar_fits_viewport_and_reader_can_hide_thumbnails(width, height):
    app = QApplication.instance() or QApplication([])
    document = pymupdf.open()
    document.new_page()
    viewer = Viewer(document, "Um título acadêmico longo " * 30, lambda _duration: None, capture_enabled=False)
    viewer.showNormal()
    viewer.resize(width, height)
    app.processEvents()
    assert viewer.toolbar.height() <= 46
    assert viewer.scroll.height() >= viewer.height() - 120
    assert viewer.width() == width
    for button in (viewer.previous_button, viewer.next_button, viewer.maximize_button):
        assert viewer.toolbar.rect().contains(button.geometry())
    viewer.thumbnail_toggle.click()
    app.processEvents()
    assert viewer.thumbnails.isHidden()
    viewer.close()


def test_large_pdf_many_pages_raster_cap_and_original_unchanged(tmp_path):
    import random
    from src.services.hash_service import compute_sha256
    path = tmp_path / "large-synthetic.pdf"
    document = pymupdf.open()
    rng = random.Random(42)
    for _ in range(6):
        page = document.new_page()
        pixels = pymupdf.Pixmap(pymupdf.csRGB, 1024, 1024, rng.randbytes(1024 * 1024 * 3), False)
        page.insert_image(page.rect, pixmap=pixels)
    for _ in range(994):
        document.new_page()
    document.new_page(width=14400, height=14400)
    document.save(path)
    document.close()
    assert path.stat().st_size > 18_000_000
    digest = compute_sha256(path)
    opened = runtime.submit_document_job(runtime.open_remote_document, str(path))
    remote = runtime.RemoteDocument(opened.result(timeout=60), generation=opened.generation)
    try:
        assert remote.page_count == 1001
        raw, thumbnails = remote.render_future(1000, 4, list(range(50))).result(timeout=60)
        assert raw[1] * raw[2] <= 12_010_000 and len(thumbnails) == 6
        assert raw[4] == (14400, 14400)
        empty, thumbnails = remote.render_future(None, 1, [998, 999, 1000]).result(timeout=60)
        assert empty is None and len(thumbnails) == 3
        assert all(thumb[1] <= 116 and thumb[2] <= 151 for _index, thumb in thumbnails)
    finally:
        remote.close()
    with pytest.raises(RuntimeError, match="fechado"):
        remote.render_future(0, 1, [])
    assert compute_sha256(path) == digest


def test_open_document_snapshot_keeps_working_when_source_disappears(tmp_path):
    path = tmp_path / "network-fixture.pdf"
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "Snapshot offline")
    document.save(path)
    document.close()
    opened = runtime.submit_document_job(runtime.open_remote_document, str(path))
    remote = runtime.RemoteDocument(opened.result(timeout=30), generation=opened.generation)
    # Only this synthetic source is moved: an open consultation uses its
    # in-memory snapshot, so a network interruption does not reread the path.
    path.rename(tmp_path / "source-unavailable.pdf")
    try:
        raw, _thumbnails = remote.render_future(0, 1, []).result(timeout=30)
        assert raw[1] > 0 and not path.exists()
        with pytest.raises(FileNotFoundError):
            runtime.submit_document_job(runtime.open_remote_document, str(path)).result(timeout=30)
    finally:
        remote.close()
