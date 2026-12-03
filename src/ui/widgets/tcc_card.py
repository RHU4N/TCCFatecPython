"""Cartão de um trabalho na lista de resultados."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCursor, QPainter
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout
from src.models.tcc import course_label
from src.ui.text_safety import plain_label, plain_tooltip


def _display(value, fallback="Não informado"):
    return str(value).strip() if value not in (None, "") else fallback


def _keyword_summary(values, limit=3):
    visible = [str(value).strip() for value in values if str(value).strip()]
    text = " • ".join(visible[:limit]) or "Não informado"
    if len(visible) > limit:
        text += f" • +{len(visible) - limit}"
    return text


class ElidedLabel(QLabel):
    """Uma linha que encolhe com reticências; o texto completo fica no tooltip."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.PlainText)
        self.full_text = text
        self.setText(text)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(40)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        rect = self.contentsRect()
        painter.drawText(rect, int(self.alignment() | Qt.AlignVCenter), self.fontMetrics().elidedText(self.full_text, Qt.ElideRight, rect.width()))


class TccCardWidget(QFrame):
    """Resumo do trabalho com as ações permitidas ao perfil."""
    details_requested = Signal(object)
    consult_requested = Signal(object)
    selected_requested = Signal(object)

    def __init__(self, tcc, parent=None):
        super().__init__(parent)
        self.tcc = tcc
        self.setObjectName("tccCard")
        self.setProperty("selected", False)
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setMinimumHeight(78)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(f"TCC: {tcc.titulo or 'Sem título'}")

        # Layout compacto em três linhas; ações à direita.
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 8, 12, 8)
        outer.setSpacing(12)
        root = QVBoxLayout()
        root.setSpacing(2)
        outer.addLayout(root, 1)

        heading = QHBoxLayout()
        heading.setSpacing(8)
        full_title = tcc.titulo or "Sem título"
        title = plain_label(full_title if len(full_title) <= 150 else full_title[:147] + "…")
        title.setToolTip(plain_tooltip(full_title))
        title.setObjectName("cardTitle")
        title.setWordWrap(True)
        title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        heading.addWidget(title, 1)
        if tcc.status in {"REVISAO", "ARQUIVADO"}:
            review_badge = QLabel("Revisão pendente" if tcc.status == "REVISAO" else "Arquivado")
            review_badge.setObjectName("statusBadge")
            heading.addWidget(review_badge, 0, Qt.AlignTop)
        badge = plain_label(_display(tcc.tipo_documental, "Outro"))
        badge.setObjectName("typeBadge")
        badge.setAlignment(Qt.AlignCenter)
        heading.addWidget(badge, 0, Qt.AlignTop)
        root.addLayout(heading)

        def meta(text, name="cardMeta"):
            label = ElidedLabel(text)
            label.setObjectName(name)
            label.setToolTip(plain_tooltip(text))
            return label

        first = QHBoxLayout(); first.setSpacing(14)
        authors = meta("Autores: " + (", ".join(tcc.autores) if tcc.autores else "Não informado"), "cardAuthors")
        first.addWidget(authors, 3)
        first.addWidget(meta(f"Curso: {_display(course_label(tcc))}"), 2)
        year = plain_label(f"Ano: {_display(tcc.ano)}")
        year.setObjectName("cardMeta")
        first.addWidget(year, 0)
        root.addLayout(first)
        second = QHBoxLayout(); second.setSpacing(14)
        second.addWidget(meta(f"Orientador: {_display(tcc.orientador)}"), 2)
        keywords = meta(f"Palavras-chave: {_keyword_summary(tcc.palavras_chave)}", "cardKeywords")
        keywords.setToolTip(plain_tooltip(", ".join(tcc.palavras_chave) or "Não informado"))
        second.addWidget(keywords, 3)
        root.addLayout(second)

        # O resumo completo fica em Detalhes, para manter os cartões compactos.
        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.details_button = QPushButton("Detalhes")
        self.details_button.setAccessibleName(f"Ver detalhes de {tcc.titulo or 'documento'}")
        self.consult_button = QPushButton("Consultar")
        self.consult_button.setProperty("variant", "primary")
        self.consult_button.setAccessibleName(f"Consultar {tcc.titulo or 'documento'}")
        actions.addWidget(self.details_button)
        actions.addWidget(self.consult_button)
        outer.addLayout(actions)

        self.details_button.clicked.connect(lambda: self._request(self.details_requested))
        self.consult_button.clicked.connect(lambda: self._request(self.consult_requested))

    def _request(self, signal):
        self.selected_requested.emit(self.tcc)
        signal.emit(self.tcc)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.selected_requested.emit(self.tcc)
        super().mousePressEvent(event)

    def set_selected(self, selected):
        self.setProperty("selected", bool(selected))
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()
