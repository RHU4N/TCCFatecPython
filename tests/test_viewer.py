import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf as fitz
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent, QPixmap
from PySide6.QtWidgets import QApplication

from src.models.tcc import Tcc
from src.ui.viewer_view import Viewer


class Logger:
    def __init__(self): self.rows = []
    def event(self, event_type, tcc=None, **extra): self.rows.append((event_type, extra))


def make_viewer(pages=5):
    app = QApplication.instance() or QApplication([])
    document = fitz.open()
    for _ in range(pages): document.new_page()
    logger = Logger(); closed = []
    viewer = Viewer(document, "Teste", lambda: closed.append(True), logger, Tcc(id="1"))
    return app, viewer, logger, closed, document


def test_viewer_starts_at_first_page_limits_cache_and_navigation_boundaries():
    app, viewer, _logger, _closed, _document = make_viewer()
    assert viewer.page == 0 and not viewer.image.pixmap().isNull()
    viewer.go(-1); assert viewer.page == 0
    for _ in range(8): viewer.go(1)
    assert viewer.page == 4 and viewer.cache_size <= 3
    viewer.close(); app.processEvents()


def test_every_protected_shortcut_logs_and_shows_shield():
    app, viewer, logger, _closed, _document = make_viewer(1)
    shortcuts = {
        (Qt.Key_C, Qt.ControlModifier): "CTRL_C", (Qt.Key_A, Qt.ControlModifier): "CTRL_A",
        (Qt.Key_S, Qt.ControlModifier): "CTRL_S", (Qt.Key_S, Qt.ControlModifier | Qt.ShiftModifier): "CTRL_SHIFT_S",
        (Qt.Key_P, Qt.ControlModifier): "CTRL_P", (Qt.Key_O, Qt.ControlModifier): "CTRL_O",
        (Qt.Key_F, Qt.ControlModifier): "CTRL_F", (Qt.Key_F12, Qt.NoModifier): "F12",
        (Qt.Key_I, Qt.ControlModifier | Qt.ShiftModifier): "CTRL_SHIFT_I",
        (Qt.Key_J, Qt.ControlModifier | Qt.ShiftModifier): "CTRL_SHIFT_J",
        (Qt.Key_C, Qt.ControlModifier | Qt.ShiftModifier): "CTRL_SHIFT_C",
    }
    for (key, modifiers), action in shortcuts.items():
        viewer.resume_view(); viewer.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, modifiers))
        assert logger.rows[-1] == ("BLOCKED_ACTION", {"action": action})
        assert viewer.shield.isHidden() is False
    viewer.block_action("RIGHT_CLICK")
    assert logger.rows[-1] == ("BLOCKED_ACTION", {"action":"RIGHT_CLICK"})
    viewer.close(); app.processEvents()


def test_print_screen_is_blocked():
    app, viewer, logger, _closed, _document = make_viewer(1)
    viewer.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Print, Qt.NoModifier))
    assert logger.rows[-1] == ("BLOCKED_ACTION", {"action": "PRINT_SCREEN"})
    assert viewer.shield.isHidden() is False
    viewer.close(); app.processEvents()


def test_shield_hides_page_and_thumbnails_together():
    app, viewer, _logger, _closed, _document = make_viewer(3)
    viewer._show_shield("Protegido")
    assert viewer.viewer_content.isHidden() and not viewer.shield.isHidden()
    viewer.resume_view()
    assert not viewer.viewer_content.isHidden()
    viewer.close(); app.processEvents()


def test_direct_page_fit_and_thumbnail_cache_are_bounded():
    app, viewer, _logger, _closed, _document = make_viewer(12)
    viewer.page_input.setText("8"); viewer.go_to_page(); assert viewer.page == 7
    viewer.page_input.setText("0"); viewer.go_to_page(); assert viewer.page == 7
    viewer.page_input.setText("99"); viewer.go_to_page(); assert viewer.page == 7
    viewer.fit_width(); viewer.fit_page()
    assert len(viewer.thumbnail_cache) <= 7
    viewer.close(); app.processEvents()


def test_watermark_changes_pixels_and_close_releases_document():
    app = QApplication.instance() or QApplication([])
    pixmap = QPixmap(500, 500); pixmap.fill(Qt.white)
    Viewer._draw_watermark(pixmap)
    image = pixmap.toImage()
    assert any(image.pixelColor(x, y) != Qt.white for x in range(0, 500, 10) for y in range(0, 500, 10))
    app, viewer, _logger, closed, document = make_viewer(1)
    viewer.close(); app.processEvents()
    viewer.close(); app.processEvents()
    assert viewer.cache_size == 0 and viewer.document is None and document.is_closed and closed == [True]


def test_zoom_shortcuts_and_navigation_work_with_child_focus():
    from PySide6.QtTest import QTest
    app, viewer, logger, closed, document = make_viewer(5)
    viewer.show(); app.processEvents()
    viewer.page_input.setFocus()
    initial = viewer.zoom
    QTest.keyClick(viewer.page_input, Qt.Key_Plus, Qt.ControlModifier | Qt.ShiftModifier)
    assert viewer.zoom > initial
    QTest.keyClick(viewer.page_input, Qt.Key_Minus, Qt.ControlModifier)
    assert abs(viewer.zoom - initial) < .001
    QTest.keyClick(viewer.page_input, Qt.Key_Equal, Qt.ControlModifier)
    assert viewer.zoom > initial
    QTest.keyClick(viewer.page_input, Qt.Key_0, Qt.ControlModifier)
    assert viewer.zoom == 1
    QTest.keyClick(viewer.page_input, Qt.Key_PageDown)
    assert viewer.page == 1
    QTest.keyClick(viewer.page_input, Qt.Key_PageUp)
    assert viewer.page == 0
    QTest.keyClick(viewer.page_input, Qt.Key_End)  # P2-08: edits the field, does not change page
    assert viewer.page == 0
    viewer.page_input.setText("5"); QTest.keyClick(viewer.page_input, Qt.Key_Return)
    assert viewer.page == 4
    viewer.page_input.setText("1"); QTest.keyClick(viewer.page_input, Qt.Key_Enter)
    assert viewer.page == 0
    QTest.keyClick(viewer.page_input, Qt.Key_C, Qt.ControlModifier)
    assert logger.rows[-1] == ("BLOCKED_ACTION", {"action": "CTRL_C"})
    viewer.resume_view()
    QTest.keyClick(viewer.page_input, Qt.Key_Escape)
    assert document.is_closed and closed == [True]
