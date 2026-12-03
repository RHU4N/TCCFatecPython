"""Leitor protegido: páginas rasterizadas no processo auxiliar, com marca-d'água.

A proteção reduz cópias ocasionais (captura, impressão, atalhos, perda de
foco); não é DRM. Quem lê a pasta TCCs pelo Windows continua podendo copiar o
arquivo. Nenhum texto do documento é entregue à interface, só imagens.
"""

from collections import OrderedDict
from concurrent.futures import CancelledError
import time

import pymupdf as fitz
from PySide6.QtCore import QDateTime, QEvent, QRectF, QSize, Qt, QThreadPool, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QIntValidator, QKeySequence, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from src.ui.styles import apply_theme
from src.ui.workers import OperationWorker, connect_worker
from src.ui.layout_utils import fit_initial_size
from src.ui.text_safety import plain_label, plain_tooltip
from src.ui.capture_protection import exclude_window_from_capture


_RUNTIME_MARKERS = ("processo de leitura", "process pool", "terminated abruptly", "processo auxiliar")


def _runtime_failure(error):
    """True para falhas do processo auxiliar, que exigem reabrir o documento."""
    from concurrent.futures.process import BrokenProcessPool
    from src.services.document_runtime import DocumentRuntimeRestarted, DocumentRuntimeUnavailable
    return isinstance(error, (BrokenProcessPool, DocumentRuntimeRestarted, DocumentRuntimeUnavailable))


class ProtectedImage(QLabel):
    """Página exibida sem menu de contexto, seleção nem arrastar."""
    def __init__(self, blocked):
        super().__init__(alignment=Qt.AlignCenter)
        self.blocked = blocked
        self.setTextInteractionFlags(Qt.NoTextInteraction)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.setAcceptDrops(False)
        self.setStyleSheet("background: transparent; padding: 12px;")

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.blocked("RIGHT_CLICK")
            event.accept()
            return
        super().mousePressEvent(event)


class Viewer(QDialog):
    """Janela de consulta de um documento aberto no processo auxiliar.

    Recebe um RemoteDocument (ou, em testes, um documento local) e um ``on_close``
    chamado uma vez com a duração em segundos. ``reopen`` permite ao usuário
    reabrir depois de o processo auxiliar ser substituído.

    Há no máximo um pedido de página em andamento; navegar rápido mantém só o
    último destino. O cache é limitado em páginas e em bytes.
    """
    CACHE_BYTES = 64 * 1024 * 1024
    BLOCKED_SEQUENCES = {
        "Ctrl+C": "CTRL_C", "Ctrl+A": "CTRL_A", "Ctrl+S": "CTRL_S",
        "Ctrl+Shift+S": "CTRL_SHIFT_S", "Ctrl+P": "CTRL_P", "Ctrl+O": "CTRL_O",
        "Ctrl+F": "CTRL_F", "F12": "F12", "Ctrl+Shift+I": "CTRL_SHIFT_I",
        "Ctrl+Shift+J": "CTRL_SHIFT_J", "Ctrl+Shift+C": "CTRL_SHIFT_C",
    }

    def __init__(self, document, title, on_close, logger=None, tcc=None, parent=None, cache_limit=3, capture_enabled=True, reopen=None):
        super().__init__(parent)
        self._apply_theme()
        self.document, self.on_close_cb, self.logger, self.tcc = document, on_close, logger, tcc
        self.reopen_callback, self.runtime_lost = reopen, False
        self.cache_limit, self.capture_enabled, self.opened_at = max(1, cache_limit), capture_enabled, time.monotonic()
        self.page, self.zoom, self.cache = 0, 1.25, OrderedDict()
        self.thumbnail_cache = OrderedDict()
        self._focus_obscured = False
        self._close_logged = False
        self.capture_protection_active = False
        self._render_busy = False
        self._render_future = None
        self._active_key = None
        self._thumbnails_requested = True
        self._page_size = None
        self._displayed_key = None
        self._fit_mode = None
        self._refit_timer = QTimer(self)
        self._refit_timer.setSingleShot(True)
        self._refit_timer.setInterval(160)
        self._refit_timer.timeout.connect(self._refit)
        self.setObjectName("protectedViewer")
        # Restrito a este leitor; independe de mudanças no tema do aplicativo.
        self.setStyleSheet("""
            QDialog#protectedViewer { background: #17212d; }
            QFrame#viewerHeader, QFrame#viewerToolbar {
                background: #202e3d; border: none; border-radius: 0;
            }
            QDialog#protectedViewer QLabel { color: #dde6ef; }
            QDialog#protectedViewer QLabel#viewerTitle { font-size: 13px; }
            QDialog#protectedViewer QPushButton {
                min-height: 22px; padding: 3px 8px; border-radius: 5px;
            }
            QDialog#protectedViewer QPushButton:checked { color: #ffffff; background: #396384; border-color: #9ac9ec; }
            QDialog#protectedViewer QPushButton:focus { border: 1px solid #9ac9ec; }
            QDialog#protectedViewer QLineEdit {
                color: #17212d; background: #f8fafc; padding: 3px 5px;
                border: 1px solid #718399; border-radius: 4px;
            }
            QListWidget#viewerThumbnails {
                background: #202e3d; border: none; outline: none; padding: 4px;
            }
            QListWidget#viewerThumbnails::item {
                color: #dde6ef; border: 1px solid transparent; border-radius: 5px;
            }
            QListWidget#viewerThumbnails::item:selected {
                color: white; background: #315574; border: 1px solid #9ac9ec;
            }
            QScrollArea#documentScroll { background: #354352; border-radius: 0; }
        """)
        self.setWindowTitle("Consulta restrita — " + title)
        self.resize(1100, 820)
        self.setMinimumSize(600, 420)
        self.setContextMenuPolicy(Qt.NoContextMenu)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(1)

        header = QFrame()
        header.setObjectName("viewerHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(12, 5, 12, 5)
        title_label = plain_label(title or "Documento acadêmico")
        title_label.setObjectName("viewerTitle")
        title_label.setToolTip(plain_tooltip(title))
        title_label.setWordWrap(False)
        title_label.setMaximumHeight(22)
        title_label.setTextFormat(Qt.PlainText)
        title_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        title_label.setMinimumWidth(0)
        badge = QLabel("CONSULTA PROTEGIDA")
        badge.setObjectName("securityBadge")
        header_layout.addWidget(title_label, 1)
        header_layout.addWidget(badge)
        root.addWidget(header)

        self.image = ProtectedImage(self.block_action)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("documentScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.scroll.setAlignment(Qt.AlignCenter)
        self.scroll.setWidget(self.image)
        self.scroll.setContextMenuPolicy(Qt.NoContextMenu)
        self.viewer_content = QWidget()
        content = QHBoxLayout(self.viewer_content)
        content.setContentsMargins(0, 0, 0, 0)
        self.thumbnails = QListWidget()
        self.thumbnails.setObjectName("viewerThumbnails")
        self.thumbnails.setUniformItemSizes(True)
        self.thumbnails.setFixedWidth(144)
        self.thumbnails.setIconSize(QSize(115, 150))
        self.thumbnails.setViewMode(QListWidget.IconMode)
        self.thumbnails.setFlow(QListWidget.TopToBottom)
        self.thumbnails.setWrapping(False)
        self.thumbnails.setMovement(QListWidget.Static)
        self.thumbnails.setResizeMode(QListWidget.Adjust)
        self.thumbnails.setGridSize(QSize(124, 176))
        self.thumbnails.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for index in range(document.page_count):
            item = QListWidgetItem(f"Página {index + 1}")
            item.setData(Qt.UserRole, index)
            item.setSizeHint(QSize(124, 176))
            item.setTextAlignment(Qt.AlignCenter)
            self.thumbnails.addItem(item)
        self.thumbnails.currentItemChanged.connect(self.thumbnail_selected)
        self._thumbnail_timer = QTimer(self)
        self._thumbnail_timer.setSingleShot(True)
        self._thumbnail_timer.setInterval(100)
        self._thumbnail_timer.timeout.connect(self.render)
        self.thumbnails.verticalScrollBar().valueChanged.connect(lambda: self._thumbnail_timer.start())
        content.addWidget(self.thumbnails); content.addWidget(self.scroll, 1); root.addWidget(self.viewer_content, 1)

        self.shield = QLabel("Consulta protegida", alignment=Qt.AlignCenter)
        self.shield.setObjectName("protectedShield")
        self.shield.setWordWrap(True)
        self.shield.hide()
        root.addWidget(self.shield, 1)

        self.resume = QPushButton("Retomar consulta")
        self.resume.setProperty("variant", "primary")
        self.resume.setAccessibleName("Retomar consulta")
        self.resume.hide()
        self.resume.clicked.connect(self._resume_clicked)
        root.addWidget(self.resume, 0, Qt.AlignCenter)

        toolbar = QFrame()
        toolbar.setObjectName("viewerToolbar")
        self.toolbar = toolbar
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(8, 5, 8, 5)
        toolbar_layout.setSpacing(5)
        bar = QHBoxLayout()
        zoom_bar = QHBoxLayout()
        toolbar_layout.addLayout(bar)
        toolbar_layout.addLayout(zoom_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(7)
        self.thumbnail_toggle = QPushButton()
        self.thumbnail_toggle.setIcon(self._control_icon("sidebar"))
        self.thumbnail_toggle.setToolTip("Mostrar ou ocultar miniaturas")
        self.thumbnail_toggle.setCheckable(True)
        self.thumbnail_toggle.setChecked(True)
        self.thumbnail_toggle.setAccessibleName("Mostrar ou ocultar miniaturas")
        self.thumbnail_toggle.clicked.connect(self._toggle_thumbnails)
        self.previous_button = QPushButton()
        self.next_button = QPushButton()
        self.previous_button.setIcon(self._control_icon("previous"))
        self.next_button.setIcon(self._control_icon("next"))
        minus = QPushButton("−")
        plus = QPushButton("+")
        back = QPushButton("Voltar")
        back.setProperty("variant", "primary")
        self.previous_button.setAccessibleName("Página anterior")
        self.next_button.setAccessibleName("Próxima página")
        minus.setAccessibleName("Diminuir zoom")
        plus.setAccessibleName("Aumentar zoom")
        back.setAccessibleName("Voltar")
        minus.setToolTip("Diminuir zoom • Ctrl+-")
        plus.setToolTip("Aumentar zoom • Ctrl++ ou Ctrl+=")
        self.previous_button.setToolTip("Página anterior • PageUp / ← / ↑")
        self.next_button.setToolTip("Próxima página • PageDown / → / ↓")
        back.setToolTip("Encerrar consulta • Esc")
        self.info = QLabel()
        self.info.setMinimumWidth(0)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.page_total = QLabel(f"/ {document.page_count}")
        self.page_input = QLineEdit()
        self.page_input.setFixedWidth(max(44, 18 + len(str(document.page_count)) * 9))
        self.page_input.setAlignment(Qt.AlignCenter)
        self.page_input.setAccessibleName("Página atual; confirme com Enter")
        self.page_input.setValidator(QIntValidator(1, document.page_count, self))
        self.page_input.returnPressed.connect(self.go_to_page)
        self.info.setObjectName("viewerInfo")
        self.zoom_info = QLabel()
        self.zoom_info.setObjectName("viewerInfo")
        self.previous_button.clicked.connect(lambda: self.go(-1))
        self.next_button.clicked.connect(lambda: self.go(1))
        minus.clicked.connect(lambda: self.change_zoom(-.2))
        plus.clicked.connect(lambda: self.change_zoom(.2))
        back.clicked.connect(self.close)
        bar.addWidget(self.thumbnail_toggle)
        bar.addWidget(self.previous_button)
        bar.addWidget(self.next_button)
        bar.addSpacing(10)
        bar.addWidget(self.page_input)
        bar.addWidget(self.page_total)
        bar.addStretch()
        zoom_bar.addWidget(minus)
        zoom_bar.addWidget(self.zoom_info)
        zoom_bar.addWidget(plus)
        fit_page = QPushButton("Página inteira")
        fit_width = QPushButton("Largura")
        self.fit_page_button, self.fit_width_button = fit_page, fit_width
        for button in (fit_page, fit_width):
            button.setCheckable(True)
        fit_page.setToolTip("Ajustar a página inteira à área de leitura")
        fit_width.setToolTip("Ajustar à largura da área de leitura")
        reset_zoom = QPushButton("100%")
        self.reset_zoom_button = reset_zoom
        reset_zoom.setToolTip("Zoom 100% • Ctrl+0")
        reset_zoom.clicked.connect(self.reset_zoom)
        fit_page.clicked.connect(self.fit_page)
        fit_width.clicked.connect(self.fit_width)
        zoom_bar.addWidget(reset_zoom)
        zoom_bar.addStretch()
        zoom_bar.addWidget(fit_page)
        zoom_bar.addWidget(fit_width)
        self.maximize_button = QPushButton()
        self.maximize_button.setIcon(self._control_icon("maximize"))
        self.maximize_button.setAccessibleName("Maximizar ou restaurar janela")
        self.maximize_button.setToolTip("Maximizar ou restaurar janela")
        self.maximize_button.clicked.connect(lambda: self.showNormal() if self.isMaximized() else self.showMaximized())
        toolbar_layout.addWidget(self.maximize_button)
        toolbar_layout.addWidget(back)
        root.insertWidget(1, toolbar)
        footer = QHBoxLayout()
        footer.setContentsMargins(12, 3, 12, 3)
        footer.addWidget(self.info, 1)
        hint = QLabel("Consulta restrita • Esc para voltar")
        footer.addWidget(hint)
        root.addLayout(footer)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
            button.setDefault(False)
        QApplication.instance().installEventFilter(self)
        fit_initial_size(self)
        self.render(reset_scroll=True)
        self.setWindowState(self.windowState() | Qt.WindowMaximized)

    @staticmethod
    def _apply_theme():
        apply_theme(QApplication.instance())

    @staticmethod
    def _control_icon(name):
        # Desenha ícones geométricos, sem depender de fontes opcionais do sistema.
        pixmap = QPixmap(18, 18)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor("#e5edf5"))
        if name in ("sidebar", "maximize"):
            painter.drawRoundedRect(2, 3, 14, 12, 1, 1)
            if name == "sidebar":
                painter.drawLine(7, 3, 7, 15)
        else:
            edge, tip = (11, 6) if name == "previous" else (7, 12)
            painter.drawLine(edge, 4, tip, 9)
            painter.drawLine(tip, 9, edge, 14)
        painter.end()
        return QIcon(pixmap)

    def _handled_key(self, event):
        sequence = QKeySequence(event.keyCombination()).toString()
        return (event.key() in (Qt.Key_Print, Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down,
                               Qt.Key_PageUp, Qt.Key_PageDown, Qt.Key_Home, Qt.Key_End, Qt.Key_Escape)
                or sequence in self.BLOCKED_SEQUENCES
                or (event.modifiers() & Qt.ControlModifier and event.key() in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus, Qt.Key_0)))

    def eventFilter(self, obj, event):
        """Teclas e zoom em toda a janela, inclusive com foco nos controles internos."""
        if self._close_logged or not isinstance(obj, QWidget) or not (obj is self or self.isAncestorOf(obj)):
            return False
        if (obj is self.page_input and event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress)
                and event.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End)
                and not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier)):
            # Ao digitar a página, estas teclas editam o campo; PageUp/PageDown, zoom com Ctrl,
            # Esc e as teclas de proteção continuam valendo.
            return False
        if event.type() == QEvent.ShortcutOverride and self._handled_key(event):
            event.accept()
            return True
        if event.type() == QEvent.KeyPress and self._handled_key(event):
            self.keyPressEvent(event)
            event.accept()
            return True
        if event.type() == QEvent.Wheel and event.modifiers() & Qt.ControlModifier:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                self.change_zoom(.2 if delta > 0 else -.2)
            event.accept()
            return True
        return False

    @property
    def cache_size(self):
        return len(self.cache)

    def event(self, event):
        """Aplica a proteção de captura ao exibir e cobre a página ao perder o foco."""
        if event.type() == QEvent.Show:
            # O identificador nativo da janela só existe com certeza depois de exibida.
            self.capture_protection_active = self.capture_enabled and exclude_window_from_capture(int(self.winId()))
            if self.logger:
                event_type = "CAPTURE_PROTECTION_DISABLED" if not self.capture_enabled else "CAPTURE_PROTECTION_ENABLED" if self.capture_protection_active else "CAPTURE_PROTECTION_FAILED"
                self.logger.event(event_type, self.tcc)
        if event.type() == QEvent.WindowDeactivate and self.isVisible() and not self.shield.isVisible():
            self._focus_obscured = True
            self._show_shield("Consulta temporariamente ocultada\n\nRetorne à janela para continuar.", show_resume=False)
        elif event.type() == QEvent.WindowActivate and self._focus_obscured:
            self._focus_obscured = False
            self.resume_view()
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Print:
            self.block_action("PRINT_SCREEN")
            event.accept()
            return
        sequence = QKeySequence(event.keyCombination()).toString()
        if sequence in self.BLOCKED_SEQUENCES:
            self.block_action(self.BLOCKED_SEQUENCES[sequence])
            event.accept()
            return
        if event.modifiers() & Qt.ControlModifier:
            if event.key() in (Qt.Key_Plus, Qt.Key_Equal):
                self.change_zoom(.2)
                return
            if event.key() == Qt.Key_Minus:
                self.change_zoom(-.2)
                return
            if event.key() == Qt.Key_0:
                self.reset_zoom()
                return
        if event.key() in (Qt.Key_Right, Qt.Key_Down, Qt.Key_PageDown):
            self.go(1)
            return
        if event.key() in (Qt.Key_Left, Qt.Key_Up, Qt.Key_PageUp):
            self.go(-1)
            return
        if event.key() == Qt.Key_Home:
            self.page = 0
            self.render(reset_scroll=True)
            return
        if event.key() == Qt.Key_End:
            self.page = self.document.page_count - 1
            self.render(reset_scroll=True)
            return
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def _show_shield(self, message, show_resume=True):
        self.viewer_content.hide()
        self.shield.setText(message)
        self.shield.show()
        self.resume.setVisible(show_resume)
        if show_resume:
            self.resume.setFocus()

    def block_action(self, action):
        """Registra a tentativa bloqueada e cobre a página até o usuário retomar."""
        if self.logger:
            self.logger.event("BLOCKED_ACTION", self.tcc, action=action)
        self._focus_obscured = False
        self._show_shield("Consulta protegida\n\nEsta ação não está disponível durante a leitura.")

    def _resume_clicked(self):
        if self.runtime_lost:
            self._reopen_document()
        else:
            self.resume_view()

    def _reopen_document(self):
        # Só por ação do usuário: um documento que derruba o MuPDF não é reaberto em laço.
        callback = self.reopen_callback
        self.close()
        if callback:
            QTimer.singleShot(0, callback)

    def _runtime_lost_view(self, detail=""):
        """O processo auxiliar foi trocado: descarta as páginas e oferece reabrir."""
        self._render_busy = False
        if self.runtime_lost:
            return
        self.runtime_lost = True
        self.cache.clear()
        self.thumbnail_cache.clear()
        self.image.clear()
        self.thumbnails.clear()
        self.info.setText("Consulta interrompida")
        for control in (self.previous_button, self.next_button, self.page_input):
            control.setEnabled(False)
        if self.logger:
            self.logger.event("DOCUMENT_RUNTIME_LOST", self.tcc, details=str(detail)[:200] or None)
        self._show_shield("A visualização foi interrompida porque o processo de leitura de documentos foi reiniciado.\n\n"
                          "Nenhuma página antiga será exibida. Reabra o documento para continuar.", show_resume=bool(self.reopen_callback))
        self.resume.setText("Reabrir documento")

    def resume_view(self):
        if self.runtime_lost:
            return
        self.shield.hide()
        self.resume.hide()
        self.viewer_content.show()
        self.image.setFocus()

    def go(self, delta):
        if self._close_logged or self.runtime_lost:
            return
        page = max(0, min(self.document.page_count - 1, self.page + delta))
        if page != self.page:
            self.page = page
            self.render(reset_scroll=True)

    def change_zoom(self, delta):
        self._fit_mode = None
        self._set_zoom(max(.25, min(4, self.zoom + delta)))

    def reset_zoom(self):
        self._fit_mode = None
        self._set_zoom(1.0)

    def _set_zoom(self, zoom):
        zoom = round(zoom, 2)
        self.fit_width_button.setChecked(self._fit_mode == "width")
        self.fit_page_button.setChecked(self._fit_mode == "page")
        if zoom != self.zoom:
            self.zoom = zoom
            self.render(reset_scroll=True)

    def _toggle_thumbnails(self, checked):
        self._thumbnails_requested = checked
        self.thumbnails.setVisible(checked and self.width() >= 760)
        if self._fit_mode:
            self._refit_timer.start()
        self._thumbnail_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "thumbnails"):
            self.thumbnails.setVisible(self._thumbnails_requested and self.width() >= 760)
        if hasattr(self, "reset_zoom_button"):
            self.reset_zoom_button.setVisible(self.width() >= 850)
            self.fit_page_button.setVisible(self.width() >= 700)
        if hasattr(self, "_refit_timer") and self._fit_mode:
            self._refit_timer.start()

    def _refit(self):
        if not self._close_logged:
            if self._fit_mode == "page": self.fit_page()
            elif self._fit_mode == "width": self.fit_width()

    def go_to_page(self):
        try: target = int(self.page_input.text()) - 1
        except ValueError: return
        if 0 <= target < self.document.page_count:
            self.page = target
            self.render(reset_scroll=True)
        else:
            self.page_input.setText(str(self.page + 1))

    def thumbnail_selected(self, current, _previous):
        if current is None: return
        target = current.data(Qt.UserRole)
        if target != self.page:
            self.page = target
            self.render(reset_scroll=True)

    def fit_width(self):
        self._fit_mode = "width"
        if self._page_size:
            self._set_zoom(max(.25, min(4, (self.scroll.viewport().width() - 32) / self._page_size[0])))

    def fit_page(self):
        self._fit_mode = "page"
        if self._page_size:
            ratio = min((self.scroll.viewport().width() - 32) / self._page_size[0],
                        (self.scroll.viewport().height() - 32) / self._page_size[1])
            self._set_zoom(max(.25, min(4, ratio)))

    def render(self, reset_scroll=False):
        """Mostra a página atual do cache ou a pede ao processo auxiliar."""
        if self._close_logged or self.runtime_lost:
            return
        if getattr(self.document, "stale", False):
            return self._runtime_lost_view()
        self.page_input.setText(str(self.page + 1))
        self.zoom_info.setText(f"{round(self.zoom * 100)}%")
        self.previous_button.setEnabled(self.page > 0)
        self.next_button.setEnabled(self.page < self.document.page_count - 1)
        key = (self.page, round(self.zoom, 2))
        pixmap = self.cache.get(key)
        if hasattr(self.document, "render_future"):
            if pixmap is not None:
                self.cache.move_to_end(key)
                self._present(pixmap, reset_scroll)
            self._request_render(key, reset_scroll)
            return
        if pixmap is None:
            rect = self.document[self.page].rect
            scale = min(self.zoom, (12_000_000 / max(1, rect.width * rect.height)) ** .5)
            raw = self.document[self.page].get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csRGB)
            image = QImage(raw.samples, raw.width, raw.height, raw.stride, QImage.Format_RGB888).copy()
            pixmap = QPixmap.fromImage(image)
            pixmap.page_size = (rect.width, rect.height)
            self._draw_watermark(pixmap, self._watermark_identity())
            self.cache[key] = pixmap
            self._trim_cache()
        else:
            self.cache.move_to_end(key)
        self._present(pixmap, reset_scroll)

    def _present(self, pixmap, reset_scroll):
        self.image.setPixmap(pixmap)
        # Mantém as barras de rolagem utilizáveis em páginas maiores que a área visível.
        self.image.setMinimumSize(pixmap.width() + 24, pixmap.height() + 24)
        if self._displayed_key != (self.page, round(self.zoom, 2)):
            self._page_size = getattr(pixmap, "page_size", (pixmap.width() / self.zoom, pixmap.height() / self.zoom))
        self._displayed_key = (self.page, round(self.zoom, 2))
        self.info.setText(f"Página {self.page + 1} de {self.document.page_count}")
        self.page_input.setText(str(self.page + 1))
        self.previous_button.setEnabled(self.page > 0)
        self.next_button.setEnabled(self.page < self.document.page_count - 1)
        self.thumbnails.blockSignals(True)
        self.thumbnails.setCurrentRow(self.page)
        if reset_scroll:
            self.thumbnails.scrollToItem(self.thumbnails.item(self.page))
        self.thumbnails.blockSignals(False)
        if not hasattr(self.document, "render_future"):
            self._refresh_thumbnails()
        self.zoom_info.setText(f"{round(self.zoom * 100)}%")
        if reset_scroll:
            self.scroll.horizontalScrollBar().setValue(0)
            self.scroll.verticalScrollBar().setValue(0)
        if self._fit_mode:
            self._refit_timer.start()
        if self._desired_thumbnails():
            self._thumbnail_timer.start()

    def _trim_cache(self):
        """Descarta as páginas menos recentes além do limite de quantidade ou memória."""
        def cost(pixmap):
            return pixmap.width() * pixmap.height() * max(1, pixmap.depth() // 8)
        total = sum(cost(pixmap) for pixmap in self.cache.values())
        while self.cache and (len(self.cache) > self.cache_limit or total > self.CACHE_BYTES):
            _key, pixmap = self.cache.popitem(last=False)
            total -= cost(pixmap)

    def _desired_thumbnails(self):
        if self.thumbnails.isHidden():
            return []
        from PySide6.QtCore import QPoint
        top = self.thumbnails.indexAt(QPoint(12, 6)).row()
        start = top if top >= 0 else max(0, self.page - 2)
        count = min(6, max(3, self.thumbnails.viewport().height() // 176 + 2))
        return [index for index in range(start, min(self.document.page_count, start + count))
                if index not in self.thumbnail_cache]

    def _request_render(self, key, reset_scroll):
        """Envia um único pedido (página e miniaturas visíveis) sem bloquear a GUI."""
        if self._render_busy:
            if key not in self.cache:
                message = f"Carregando página {key[0] + 1}…"
                self.info.setText(message)
                self.image.clear()
                self.image.setMinimumSize(0, 0)
                self.image.setText(message)
            if key != self._active_key and self._render_future is not None:
                self._render_future.cancel()
            return
        page, zoom = key
        desired = self._desired_thumbnails()
        cached = key in self.cache
        if cached and not desired:
            return
        self._render_busy = True
        self._active_key = key
        if not cached:
            self.info.setText(f"Carregando página {page + 1}…")
            self.image.clear()
            self.image.setMinimumSize(0, 0)
            self.image.setText(f"Carregando página {page + 1}…")
        try:
            future = self.document.render_future(None if cached else page, zoom, desired)
        except Exception as error:
            if _runtime_failure(error):
                return self._runtime_lost_view(str(error))
            self._render_busy = False
            return self._render_failed(str(error))
        self._render_future = future
        def wait_for_result():
            try:
                return key, reset_scroll, future.result()
            except CancelledError:
                return key, reset_scroll, None
        worker = OperationWorker(wait_for_result)
        connect_worker(worker.signals.completed, self, self._render_completed)
        connect_worker(worker.signals.failed, self, self._render_failed)
        self._render_worker = worker
        QThreadPool.globalInstance().start(worker)

    @staticmethod
    def _raster_pixmap(raw):
        samples, width, height, stride = raw[:4]
        pixmap = QPixmap.fromImage(QImage(samples, width, height, stride, QImage.Format_RGB888).copy())
        if len(raw) > 4:
            pixmap.page_size = raw[4]
        return pixmap

    def _render_completed(self, result):
        """Recebe o resultado na GUI; respostas de página já abandonada são descartadas."""
        self._render_busy = False
        self._render_future = None
        if self._close_logged or self.runtime_lost:
            return
        if getattr(self.document, "stale", False):
            return self._runtime_lost_view()
        key, reset_scroll, payload = result
        # Navegação rápida mantém um pedido em andamento e só o último destino. Descarta os
        # bytes obsoletos antes de criar imagens ou desenhar marcas-d'água.
        if payload is None or key != (self.page, round(self.zoom, 2)):
            self.render(reset_scroll=True)
            return
        raw, thumbnails = payload
        pixmap = self.cache.get(key)
        if raw is not None:
            pixmap = self._raster_pixmap(raw)
            self._draw_watermark(pixmap, self._watermark_identity())
            self.cache[key] = pixmap
            self._trim_cache()
        for index, raster in thumbnails:
            thumb = self._raster_pixmap(raster)
            self._draw_watermark(thumb, self._watermark_identity())
            self.thumbnail_cache[index] = thumb
            self.thumbnails.item(index).setIcon(self._thumbnail_icon(thumb))
        while len(self.thumbnail_cache) > 7:
            old, _ = self.thumbnail_cache.popitem(last=False)
            self.thumbnails.item(old).setIcon(QIcon())
        if pixmap is not None:
            self._present(pixmap, reset_scroll)

    def _render_failed(self, detail):
        self._render_busy = False
        self._render_future = None
        if self._close_logged:
            return
        if getattr(self.document, "stale", False) or any(marker in str(detail) for marker in _RUNTIME_MARKERS):
            return self._runtime_lost_view(detail)
        self.info.setText("Não foi possível renderizar a página.")
        if self.logger:
            self.logger.event("DOCUMENT_RENDER_FAILED", self.tcc, details=detail)
        if self._active_key != (self.page, round(self.zoom, 2)):
            self.render(reset_scroll=True)

    def _refresh_thumbnails(self):
        desired = self._desired_thumbnails()
        for index in desired:
            if index not in self.thumbnail_cache:
                rect = self.document[index].rect
                scale = min(.18, 115 / max(1, rect.width), 150 / max(1, rect.height))
                raw = self.document[index].get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csRGB)
                image = QImage(raw.samples, raw.width, raw.height, raw.stride, QImage.Format_RGB888).copy()
                self.thumbnail_cache[index] = QPixmap.fromImage(image)
                self._draw_watermark(self.thumbnail_cache[index], self._watermark_identity())
            self.thumbnails.item(index).setIcon(self._thumbnail_icon(self.thumbnail_cache[index]))
        while len(self.thumbnail_cache) > 7:
            old, _ = self.thumbnail_cache.popitem(last=False)
            if old < self.thumbnails.count(): self.thumbnails.item(old).setIcon(QIcon())

    def _watermark_identity(self):
        session = getattr(self.logger, "session", None)
        if session is None:
            return "não informado"
        return getattr(session, "ra", "") or getattr(session, "email", "") or getattr(session, "nome", "") or "não informado"

    @staticmethod
    def _thumbnail_icon(pixmap):
        icon = QIcon()
        icon.addPixmap(pixmap, QIcon.Normal)
        icon.addPixmap(pixmap, QIcon.Selected)
        return icon

    @staticmethod
    def _draw_watermark(pixmap, ra="não informado"):
        """Marca-d'água com identificador da sessão e horário, sobre a própria imagem."""
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(.19)
        painter.setPen(QColor(25, 69, 102))
        font_size = max(3, min(20, round(pixmap.width() / 44)))
        painter.setFont(QFont("Segoe UI", font_size, QFont.DemiBold))
        prefix = "Admin: " if "@" in str(ra) else "RA: "
        text = "Biblioteca Fatec • Consulta restrita\n" + prefix + str(ra) + "\n" + QDateTime.currentDateTime().toString("dd/MM/yyyy HH:mm")
        painter.setTransform(QTransform().rotate(-27), True)
        block_width, block_height = font_size * 30, font_size * 7
        for y in range(-pixmap.height(), pixmap.height() * 2, font_size * 15):
            for x in range(-pixmap.width(), pixmap.width() * 2, block_width + font_size * 4):
                painter.drawText(QRectF(x, y, block_width, block_height), Qt.AlignLeft | Qt.AlignTop, text)
        painter.end()

    def _release_document(self):
        """Libera filtro global e recursos também quando um diálogo pai chama done().

        Idempotente: pode ser chamado por closeEvent, done e encerramento da sessão.
        """
        if self._close_logged:
            return
        self._close_logged = True
        QApplication.instance().removeEventFilter(self)
        self._refit_timer.stop()
        self._thumbnail_timer.stop()
        if self._render_future is not None:
            self._render_future.cancel()
        self.image.clear()
        self.thumbnails.clear()
        self.cache.clear()
        self.thumbnail_cache.clear()
        document, self.document = self.document, None
        if document is not None:
            document.close()
        duration = max(0, round(time.monotonic() - self.opened_at))
        try: self.on_close_cb(duration)
        except TypeError: self.on_close_cb()

    def done(self, result):
        self._release_document()
        super().done(result)

    def closeEvent(self, event):
        self._release_document()
        super().closeEvent(event)
