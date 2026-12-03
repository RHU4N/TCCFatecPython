"""Detalhes de um trabalho do catálogo."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget
from src.ui.layout_utils import fit_initial_size
from src.models.tcc import course_label
from src.ui.text_safety import plain_label


class DetailsDialog(QDialog):
    """Metadados completos e ações permitidas ao perfil."""
    def __init__(self, tcc, parent=None, can_admin=False):
        super().__init__(parent)
        self.setWindowTitle("Detalhes do documento")
        self.resize(760, 620)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 22, 22, 18)
        root.setSpacing(14)

        title = plain_label(tcc.titulo or "Sem título")
        title.setObjectName("detailTitle")
        title.setWordWrap(True)
        root.addWidget(title)

        type_label = plain_label(tcc.tipo_documental or "Outro")
        type_label.setObjectName("typeBadge")
        type_label.setAlignment(Qt.AlignCenter)
        root.addWidget(type_label, 0, Qt.AlignLeft)

        if tcc.status == "REVISAO":
            review_label = QLabel("Revisão pendente")
            review_label.setObjectName("typeBadge")
            root.addWidget(review_label, 0, Qt.AlignLeft)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 6, 0)
        content_layout.setSpacing(14)

        metadata_card = QFrame()
        metadata_card.setObjectName("dialogCard")
        grid = QGridLayout(metadata_card)
        grid.setContentsMargins(18, 16, 18, 16)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(12)
        fields = (
            ("Autores", ", ".join(tcc.autores) or "Não informado"),
            ("Curso", course_label(tcc) or "Não informado"),
            ("Palavras-chave", ", ".join(tcc.palavras_chave) or "Não informado"),
            ("Orientador", tcc.orientador or "Não informado"),
            ("Ano", str(tcc.ano) if tcc.ano else "Não informado"),
            ("Tipo documental", tcc.tipo_documental or "Não informado"),
        )
        for row, (caption, value) in enumerate(fields):
            caption_label = QLabel(caption.upper())
            caption_label.setObjectName("fieldCaption")
            value_label = plain_label(value)
            value_label.setObjectName("detailValue")
            value_label.setWordWrap(True)
            grid.addWidget(caption_label, row, 0, Qt.AlignTop)
            grid.addWidget(value_label, row, 1)
        grid.setColumnStretch(1, 1)
        content_layout.addWidget(metadata_card)

        summary_card = QFrame()
        summary_card.setObjectName("summaryPanel")
        summary_layout = QVBoxLayout(summary_card)
        summary_layout.setContentsMargins(18, 16, 18, 18)
        summary_title = QLabel("Resumo")
        summary_title.setObjectName("detailSection")
        summary_text = plain_label(tcc.resumo or "Resumo não informado.")
        summary_text.setObjectName("detailValue")
        summary_text.setWordWrap(True)
        summary_text.setTextInteractionFlags(Qt.NoTextInteraction)
        summary_layout.addWidget(summary_title)
        summary_layout.addWidget(summary_text)
        content_layout.addWidget(summary_card)
        content_layout.addStretch()
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        actions = QHBoxLayout()
        self.reextract_button = QPushButton("Reprocessar automaticamente")
        self.reextract_button.setAccessibleName("Reprocessar informações automaticamente")
        self.edit_button = QPushButton("Editar informações")
        self.edit_button.setAccessibleName("Editar informações")
        self.consult_button = QPushButton("Consultar")
        self.consult_button.setProperty("variant", "primary")
        self.consult_button.setAccessibleName("Consultar documento")
        actions.addWidget(self.reextract_button)
        self.reextract_button.setVisible(can_admin)
        actions.addStretch()
        actions.addWidget(self.edit_button)
        self.edit_button.setVisible(can_admin)
        actions.addWidget(self.consult_button)
        root.addLayout(actions)
        fit_initial_size(self)
