"""Edição manual dos metadados de um trabalho."""

from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)
from src.models.tcc import course_label
from src.services.library_paths import normalize_text
from src.ui.combo import ComboBox, SearchableComboBox
from src.ui.layout_utils import build_dialog_header, fit_initial_size
from src.ui.styles import apply_theme
from src.ui.text_safety import plain_notice, plain_text_prompt


def populate_course_combo(combo, tcc, courses):
    """Preenche combo de cursos preservando aliases e curso não cadastrado."""
    combo.clear()
    combo.addItem("Sem curso definido", "")
    stored = getattr(tcc, "curso", "") or ""
    label = course_label(tcc)
    matched = False
    for name in sorted(dict.fromkeys(courses), key=normalize_text):
        same = normalize_text(name) in {normalize_text(stored), normalize_text(label)} and stored
        combo.addItem(name, stored if same else name)
        matched = matched or bool(same)
    if stored and not matched:
        combo.addItem(f"{stored} (não cadastrado)", stored)
    index = combo.findData(stored) if stored else 0
    combo.setCurrentIndex(max(0, index))


class MetadataDialog(QDialog):
    """Edita somente metadata.json; o PDF/DOCX nunca é alterado.

    O curso é escolhido entre os cadastrados: um erro de digitação não cria curso.
    """

    def __init__(self, tcc, parent=None, courses=None, create_course=None):
        super().__init__(parent)
        apply_theme(QApplication.instance())
        self.setWindowTitle("Editar informações")
        self.resize(660, 700)
        self.setMinimumSize(460, 380)
        self._create_course = create_course

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(build_dialog_header("FATEC  •  ACERVO", "Editar informações",
                                            "Campos confirmados são preservados em futuros reprocessamentos."))

        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(20, 14, 20, 16)
        root.setSpacing(10)
        hint = QLabel("Revise os dados extraídos automaticamente. O documento original (PDF ou DOCX) nunca é modificado.")
        hint.setObjectName("noticeBox")
        hint.setWordWrap(True)
        root.addWidget(hint)

        card = QFrame()
        card.setObjectName("dialogCard")
        form = QFormLayout(card)
        form.setContentsMargins(18, 18, 18, 18)
        form.setHorizontalSpacing(20)
        form.setVerticalSpacing(11)
        self.fields = {}
        values = {"titulo": tcc.titulo, "autores": "; ".join(tcc.autores), "orientador": tcc.orientador,
                  "ano": str(tcc.ano), "palavras_chave": "; ".join(tcc.palavras_chave)}
        labels = {"titulo": "Título", "autores": "Autores", "orientador": "Orientador", "ano": "Ano", "palavras_chave": "Palavras-chave"}
        for name in ("titulo", "autores"):
            self.fields[name] = self._line(form, labels[name], values[name], name)
        course_row = QWidget(); course_layout = QHBoxLayout(course_row); course_layout.setContentsMargins(0, 0, 0, 0)
        self.course = SearchableComboBox(); self.course.setAccessibleName("Curso")
        course_layout.addWidget(self.course, 1)
        if create_course is not None:
            create = QPushButton("+ Criar curso"); create.setAccessibleName("Criar curso"); create.clicked.connect(self._new_course)
            course_layout.addWidget(create)
        form.addRow("Curso:", course_row)
        self._fill_courses(tcc, courses or [])
        for name in ("orientador", "ano", "palavras_chave"):
            self.fields[name] = self._line(form, labels[name], values[name], name)
        self.document_type = ComboBox()
        self.document_type.addItems([item for item in dict.fromkeys(["TCC", "Artigo", "Manual", "Relatório", "Monografia", "Projeto", "Outro", tcc.tipo_documental]) if item])
        self.document_type.setCurrentText(tcc.tipo_documental or "TCC")
        self.document_type.setAccessibleName("Tipo documental")
        form.addRow("Tipo documental:", self.document_type)
        self.summary = QPlainTextEdit(tcc.resumo)
        self.summary.setAccessibleName("Resumo")
        self.summary.setMinimumHeight(150)
        form.addRow("Resumo:", self.summary)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(card)
        root.addWidget(scroll, 1)

        self.review_checkbox = QCheckBox("Marcar como revisado")
        self.review_checkbox.setToolTip("Confirma a revisão humana dos campos, inclusive informações opcionais ausentes. Campos confirmados serão preservados em reanálises.")
        self.review_checkbox.setVisible(tcc.status == "REVISAO")
        root.addWidget(self.review_checkbox)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Salvar alterações")
        buttons.button(QDialogButtonBox.Save).setProperty("variant", "primary")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        outer.addWidget(body, 1)
        fit_initial_size(self)

    @staticmethod
    def _line(form, label, value, name):
        field = QLineEdit(value)
        field.setAccessibleName(label)
        if name in ("autores", "palavras_chave"):
            field.setPlaceholderText("Separe os itens com ponto e vírgula")
        form.addRow(label + ":", field)
        return field

    def _fill_courses(self, tcc, courses):
        populate_course_combo(self.course, tcc, courses)

    def _new_course(self):
        name, ok = plain_text_prompt(self, "Criar curso", "Nome do novo curso:")
        if not ok or not name.strip():
            return
        try:
            created = self._create_course(name)
        except (ValueError, PermissionError, OSError) as error:
            plain_notice(self, "Cursos", str(error))
            return
        index = self.course.findData(created)
        if index < 0:
            self.course.addItem(created, created)
            index = self.course.count() - 1
        self.course.setCurrentIndex(index)

    def values(self):
        result = {name: field.text().strip() for name, field in self.fields.items()}
        result["autores"] = [value.strip() for value in result["autores"].split(";") if value.strip()]
        result["palavras_chave"] = [value.strip() for value in result["palavras_chave"].split(";") if value.strip()]
        result["curso"] = self.course.currentData() or ""
        result["tipo_documental"] = self.document_type.currentText().strip() or "Outro"
        result["resumo"] = self.summary.toPlainText().strip()
        return result

    def mark_reviewed(self):
        return self.review_checkbox.isChecked()
