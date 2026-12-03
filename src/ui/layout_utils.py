"""Tamanhos iniciais e cabeçalhos institucionais em pixels lógicos do Qt."""
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout


def fit_initial_size(widget):
    screen = widget.screen()
    if screen is not None:
        available = screen.availableGeometry()
        widget.resize(min(widget.width(), max(widget.minimumWidth(), available.width() - 24)),
                      min(widget.height(), max(widget.minimumHeight(), available.height() - 48)))


def build_dialog_header(brand_text, title_text, subtitle_text=""):
    """Cabeçalho institucional compacto dos diálogos secundários."""
    header = QFrame()
    header.setObjectName("dialogHeader")
    layout = QVBoxLayout(header)
    layout.setContentsMargins(20, 12, 20, 12)
    layout.setSpacing(2)
    brand = QLabel(brand_text)
    brand.setObjectName("dialogHeaderBrand")
    layout.addWidget(brand)
    title = QLabel(title_text)
    title.setObjectName("dialogHeaderTitle")
    title.setWordWrap(True)
    layout.addWidget(title)
    if subtitle_text:
        subtitle = QLabel(subtitle_text)
        subtitle.setObjectName("dialogHeaderSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)
    return header
