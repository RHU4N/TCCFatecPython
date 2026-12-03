import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pymupdf
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton
from src.ui.viewer_view import Viewer


def viewer_for_focus(focus):
    app = QApplication.instance() or QApplication([])
    document = pymupdf.open()
    for _ in range(4): document.new_page()
    closed, actions = [], []
    class Logger:
        def event(self, event, _tcc=None, **extra): actions.append((event, extra))
    viewer = Viewer(document, "Teste de foco", lambda _duration: closed.append(True), Logger())
    viewer.resize(900, 700); viewer.show(); app.processEvents()
    viewer.go(1)
    targets = {"page": viewer.scroll, "page_number": viewer.page_input, "thumbnails": viewer.thumbnails,
               "button": next(button for button in viewer.findChildren(QPushButton) if button.accessibleName() == "Aumentar zoom")}
    target = targets[focus]; target.setFocus(); app.processEvents()
    return app, viewer, target, document, closed, actions


@pytest.mark.parametrize("focus", ["page", "page_number", "thumbnails", "button"])
def test_all_shortcuts_with_each_focus(focus):
    app, viewer, target, document, closed, actions = viewer_for_focus(focus)
    original = viewer.zoom
    for key in (Qt.Key_Plus, Qt.Key_Equal):
        QTest.keyClick(target, key, Qt.ControlModifier)
        assert viewer.zoom > original
        QTest.keyClick(target, Qt.Key_Minus, Qt.ControlModifier)
        assert abs(viewer.zoom - original) < .001
    QTest.keyClick(target, Qt.Key_0, Qt.ControlModifier); assert viewer.zoom == 1
    if focus == "page_number":
        # P2-08 (Etapas 03/04): in the page field Left/Right/Home/End edit the
        # text; PageUp/PageDown and Up/Down keep navigating.
        steps = ((Qt.Key_PageDown, 2), (Qt.Key_PageUp, 1), (Qt.Key_Down, 2), (Qt.Key_Up, 1))
        target.setText("12"); target.setCursorPosition(2)
        QTest.keyClick(target, Qt.Key_Left); assert target.cursorPosition() == 1 and viewer.page == 1
        QTest.keyClick(target, Qt.Key_Home); assert target.cursorPosition() == 0 and viewer.page == 1
        QTest.keyClick(target, Qt.Key_End); assert target.cursorPosition() == 2 and viewer.page == 1
        QTest.keyClick(target, Qt.Key_Right); assert viewer.page == 1
    else:
        steps = ((Qt.Key_PageDown, 2), (Qt.Key_PageUp, 1), (Qt.Key_Right, 2), (Qt.Key_Left, 1),
                 (Qt.Key_Down, 2), (Qt.Key_Up, 1), (Qt.Key_Home, 0), (Qt.Key_End, 3))
    for key, expected in steps:
        QTest.keyClick(target, key); assert viewer.page == expected
    for key, name in ((Qt.Key_C, "CTRL_C"), (Qt.Key_S, "CTRL_S"), (Qt.Key_P, "CTRL_P")):
        QTest.keyClick(target, key, Qt.ControlModifier)
        assert actions[-1] == ("BLOCKED_ACTION", {"action": name}) and not viewer.shield.isHidden()
        viewer.resume_view(); target.setFocus()
    QTest.keyClick(target, Qt.Key_Escape)
    assert document.is_closed and closed == [True]


@pytest.mark.parametrize("focus", ["page", "page_number", "thumbnails", "button"])
def test_control_mouse_wheel_with_each_focus_and_zero_delta(focus):
    app, viewer, target, document, closed, _actions = viewer_for_focus(focus)
    original = viewer.zoom
    for delta, expected in ((120, original + .2), (-120, original), (0, original)):
        event = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(), QPoint(0, delta), Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(target, event)
        assert abs(viewer.zoom - expected) < .001
    assert viewer.cache_size <= viewer.cache_limit and len(viewer.thumbnail_cache) <= 7
    viewer.close(); app.processEvents()
