"""Acervo: tabela paginada, Central de Revisão e Aprovação Contínua e reprocessamento.

Toda ação trabalha sobre o id estável do registro. Editar e revisar alteram
apenas o metadata.json; os bytes originais do PDF/DOCX nunca são reescritos.
"""
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from src.models.tcc import course_label, plausible_year
from src.services.catalog_export import export_inventory
from src.storage.local_storage import CATALOG_CONFLICT_MESSAGE
from src.ui.admin_common import (
    FIELD_LABELS, STATUS_LABELS, as_text, document_format, extraction_evidence_rows,
    field_attention, field_notes, format_day, iso_day, origin_summary, review_category, review_details, review_fields,
    review_reason,
)
from src.ui.admin_table import AdminTable, ChoiceFilter, Column, DateFilter, FlagFilter
from src.ui.combo import ComboBox, SearchableComboBox
from src.ui.import_dialog import _format_duration
from src.ui.layout_utils import fit_initial_size
from src.ui.metadata_dialog import MetadataDialog, populate_course_combo
from src.ui.styles import apply_theme
from src.ui.text_safety import plain_label, plain_notice, plain_question, plain_text_prompt, plain_tooltip

SITUATION_LABELS = {
    "manual": "Preservado (edição manual)",
    "igual": "Sem mudança",
    "altera": "Será alterado",
    "esvazia": "FICARÁ VAZIO",
    "preenche": "Será preenchido",
}


def catalog_columns():
    return [
        Column("Título", lambda tcc: tcc.titulo or "Sem título", width=-1),
        Column("Autores", lambda tcc: ", ".join(tcc.autores), width=170),
        Column("Curso", course_label, width=150),
        Column("Ano", lambda tcc: tcc.ano, width=60),
        Column("Orientador", lambda tcc: tcc.orientador, width=140),
        Column("Tipo", lambda tcc: tcc.tipo_documental, width=90),
        Column("Situação", lambda tcc: STATUS_LABELS.get(tcc.status, tcc.status), width=120),
        Column("Formato", document_format, width=70),
        Column("Importado em", lambda tcc: format_day(tcc.importado_em), sort_key=lambda tcc: tcc.importado_em or "", width=100),
    ]


def catalog_filters():
    return [
        ChoiceFilter("curso", "Curso", course_label),
        ChoiceFilter("ano", "Ano", lambda tcc: tcc.ano, options=lambda rows: sorted({tcc.ano for tcc in rows if tcc.ano}, reverse=True)),
        ChoiceFilter("orientador", "Orientador", lambda tcc: tcc.orientador),
        ChoiceFilter("status", "Situação", lambda tcc: STATUS_LABELS.get(tcc.status, tcc.status)),
        ChoiceFilter("palavra", "Palavra-chave", lambda tcc: tcc.palavras_chave),
        ChoiceFilter("tipo", "Tipo documental", lambda tcc: tcc.tipo_documental),
        ChoiceFilter("formato", "Formato", document_format),
        DateFilter("importado", "Importado em", lambda tcc: iso_day(tcc.importado_em)),
        FlagFilter("revisao", "Somente revisão pendente", lambda tcc: tcc.status == "REVISAO"),
    ]


def catalog_text(tcc):
    return " ".join((
        str(tcc.id), tcc.titulo, " ".join(tcc.autores), course_label(tcc), tcc.curso,
        tcc.orientador, " ".join(tcc.palavras_chave), getattr(tcc, "nome_arquivo_original", "") or "",
    ))


class CatalogTab(QWidget):
    """Aba Acervo: consulta, edição, reprocessamento, arquivamento e Lixeira."""
    def __init__(self, console):
        super().__init__()
        self.console = console
        layout = QVBoxLayout(self)
        hint = QLabel(
            "Confira e corrija as informações do acervo. Os alunos podem consultar os trabalhos depois da aprovação. "
            "Editar ou reprocessar altera as informações do cadastro e preserva o documento original."
        )
        hint.setWordWrap(True); hint.setObjectName("sectionHint"); layout.addWidget(hint)
        top = QGridLayout()
        self.top_buttons = {}
        specs = (
            ("add", "Adicionar documentos", lambda: console.open_import(), "primary",
             "Abre a central de importação; você pode continuar em segundo plano e revisar enquanto importa"),
            ("entry", "Sincronizar Entrada", console.sync_entry, "",
             "Importa os documentos colocados na pasta compartilhada Entrada"),
            ("review", "Fila de revisão", self.open_review_queue, "",
             "Abre a Central de Revisão para conferir, abrir o documento e aprovar trabalhos pendentes"),
            ("reload", "Atualizar lista", self.refresh_catalog, "",
             "Busca as alterações salvas por outras estações"),
        )
        for index, (key, label, callback, variant, tip) in enumerate(specs):
            button = QPushButton(label); button.clicked.connect(callback)
            button.setToolTip(tip)
            if variant:
                button.setProperty("variant", variant)
            self.top_buttons[key] = button
            top.addWidget(button, index // 3, index % 3)
        self.review_button = self.top_buttons["review"]
        batches = QPushButton("Lotes interrompidos")
        batches.clicked.connect(lambda: console.open_interrupted_batches())
        top.addWidget(batches, 1, 1)
        export = QPushButton("Exportar inventário…")
        export.setToolTip("Salva os metadados do acervo em CSV para conferência e inventário no Excel.")
        export.clicked.connect(self.export)
        top.addWidget(export, 1, 2)
        layout.addLayout(top)
        self.table = AdminTable(
            catalog_columns(),
            text=catalog_text,
            filters=catalog_filters(),
            empty_text="Nenhum trabalho cadastrado.",
            search_placeholder="Pesquisar código, título, autor, curso, orientador ou palavra-chave",
        )
        self.table.activated.connect(lambda _tcc: self.edit())
        layout.addWidget(self.table, 1)
        actions = QGridLayout()
        buttons = (
            ("Consultar", self.consult, "", "Abre o trabalho selecionado no visualizador protegido"),
            ("Editar metadados", self.edit, "", "Edita informações do metadata.json sem alterar o arquivo original"),
            ("Reprocessar…", self.reprocess, "", "Relê o documento para sugerir campos não editados manualmente"),
            ("Arquivar / Restaurar", self.archive, "", "Oculta dos alunos sem enviar para a Lixeira, ou restaura ao acervo"),
            ("Enviar para Lixeira", self.trash, "danger", "Move o trabalho do acervo para a Lixeira reversível (nada é apagado)"),
        )
        for index, (label, callback, variant, tip) in enumerate(buttons):
            button = QPushButton(label); button.clicked.connect(callback); button.setToolTip(tip)
            if variant:
                button.setProperty("variant", variant)
            actions.addWidget(button, index // 3, index % 3)  # duas linhas: cabe em 1024x768 a 150%
        layout.addLayout(actions)
        footer_row = QHBoxLayout()
        self.review_counter_label = plain_label("Nenhuma revisão pendente")
        self.review_counter_label.setObjectName("sectionHint")
        self.status = plain_label(""); self.status.setWordWrap(True)
        footer_row.addWidget(self.review_counter_label)
        footer_row.addWidget(self.status, 1)
        layout.addLayout(footer_row)
        self.reload()

    def update_review_badge(self, pending=None):
        if pending is None:
            try:
                pending = sum(1 for item in self.console.service.list() if getattr(item, "status", "") == "REVISAO")
            except Exception:
                pending = 0
        if pending == getattr(self, "pending_count", None):
            return
        self.pending_count = pending
        if pending > 0:
            self.review_button.setText(f"Fila de revisão ({pending})")
            self.review_button.setProperty("attention", "true")
            self.review_counter_label.setText(f"Revisões pendentes: {pending}")
        else:
            self.review_button.setText("Fila de revisão")
            self.review_button.setProperty("attention", "false")
            self.review_counter_label.setText("Nenhuma revisão pendente")
        self.review_button.style().unpolish(self.review_button)
        self.review_button.style().polish(self.review_button)

    # ----------------------------------------------------------------- data
    def reload(self, *_args):
        records = self.console.service.list()
        self.table.set_records(records, keep_page=True)
        invalid = getattr(self.console.service, "invalid_records", [])
        self.status.setText(
            f"Atenção: {len(invalid)} metadata.json inválido(s) não aparecem no acervo. Veja a aba Integridade."
            if invalid else ""
        )
        self.update_review_badge(sum(1 for item in records if getattr(item, "status", "") == "REVISAO"))

    def refresh_catalog(self):
        def completed(_):
            self.console.reload_catalog()
            review = getattr(self.console, "_review_dialog", None)
            if review is not None and review.isVisible():
                review.sync_queue()
            self.console.notify("Lista do acervo atualizada.")

        self.console.task(self.console.service.refresh, completed)

    def export(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Exportar inventário")
        dialog.setText("Use o CSV para conferir e inventariar o acervo no Excel. Escolha quais trabalhos incluir.")
        filtered = dialog.addButton("Resultados filtrados", QMessageBox.ActionRole)
        complete = dialog.addButton("Acervo completo", QMessageBox.ActionRole)
        dialog.addButton(QMessageBox.Cancel)
        dialog.exec()
        choice = dialog.clickedButton()
        if choice not in {filtered, complete}:
            return
        predicate = self.table.snapshot_predicate() if choice is filtered else None
        path, _ = QFileDialog.getSaveFileName(self, "Salvar inventário do acervo", "inventario.csv", "CSV (*.csv)")
        if path:
            target = Path(path)
            if not target.suffix:
                target = target.with_suffix(".csv")
            service, session = self.console.service, self.console.logger.session
            self.console.task(lambda: export_inventory(service, session, target, predicate),
                              lambda count: self.console.notify(f"Inventário exportado com {count} registro(s)."))

    def _selected(self):
        tcc = self.table.selected()
        if tcc is None:
            QMessageBox.information(self, "Acervo", "Selecione um trabalho na lista.")
        return tcc

    def courses_for_editor(self):
        try:
            return self.console.service.courses()
        except (OSError, ValueError):
            return []

    def create_course(self, name):
        return self.console.service.storage.add_course(name, self.console.logger.session)

    # -------------------------------------------------------------- actions
    def consult(self, tcc=None):
        tcc = tcc or self._selected()
        parent = self.console.parent()
        if tcc and parent is not None and hasattr(parent, "open"):
            parent.open(tcc)

    def edit(self, tcc=None, done=None):
        tcc = tcc or self._selected()
        if not tcc:
            return
        working = deepcopy(tcc)
        dialog = MetadataDialog(working, self, courses=self.courses_for_editor(), create_course=self.create_course)
        if dialog.exec():
            values, reviewed = dialog.values(), dialog.mark_reviewed()
            def finished(updated):
                # Outras telas abertas ainda podem referenciar o objeto editado.
                vars(tcc).update(vars(updated))
                self.reload()
                if hasattr(self.console, "update_review_badge"):
                    self.console.update_review_badge()
                self.console.notify("Informações salvas. O documento original não foi alterado.")
                if done:
                    done()
            self.console.task(lambda: self.console.service.update(working, values, mark_reviewed=reviewed), finished)

    def reprocess(self, tcc=None, done=None):
        tcc = tcc or self._selected()
        if not tcc:
            return
        tcc = deepcopy(tcc)
        def preview_ready(result):
            working, changes = result
            dialog = ReprocessPreviewDialog(tcc, changes, self)
            if dialog.exec():
                def applied(_value):
                    self.reload()
                    if hasattr(self.console, "update_review_badge"):
                        self.console.update_review_badge()
                    self.console.notify("Reprocessamento aplicado. Campos editados manualmente foram preservados.")
                    if done:
                        done()
                self.console.task(lambda: self.console.service.apply_reextract(tcc, working), applied)
        self.console.task(lambda: self.console.service.preview_reextract(tcc), preview_ready)

    def archive(self, tcc=None, done=None):
        tcc = tcc or self._selected()
        if not tcc:
            return
        tcc = deepcopy(tcc)
        restoring = tcc.status == "ARQUIVADO"
        verb = "Restaurar" if restoring else "Arquivar"
        message = (
            f'{verb} o trabalho “{tcc.titulo or "Sem título"}”?\n'
            + ("Voltará à situação anterior ou à revisão, conforme seus metadados."
               if restoring else "O documento será preservado e ficará oculto para os alunos.")
        )
        if plain_question(self, verb, message) != QMessageBox.Yes:
            return
        method = self.console.service.restore if restoring else self.console.service.archive
        def finished(value):
            self.reload()
            if hasattr(self.console, "update_review_badge"):
                self.console.update_review_badge()
            self.console.audit_notice(value, f"Trabalho {'restaurado' if restoring else 'arquivado'}.")
            if done:
                done()
        self.console.task(lambda: method(tcc, self.console.logger.session), finished)

    def trash(self, tcc=None, done=None):
        tcc = tcc or self._selected()
        if not tcc:
            return
        tcc = deepcopy(tcc)
        reason, ok = plain_text_prompt(
            self,
            "Enviar para Lixeira",
            f'Trabalho: {tcc.titulo or "Sem título"}\n'
            "A pasta do trabalho (documento e metadados) será movida para a Lixeira e deixará de aparecer no acervo.\n"
            "Nada é apagado e é possível restaurar depois.\n\nMotivo (opcional):",
        )
        if ok:
            def finished(_info):
                self.reload()
                self.console.reload_trash()
                if hasattr(self.console, "update_review_badge"):
                    self.console.update_review_badge()
                self.console.audit_notice(tcc, f'"{tcc.titulo or "Sem título"}" foi enviado para a Lixeira.')
                if done:
                    done()
            self.console.task(lambda: self.console.service.trash(tcc, self.console.logger.session, reason), finished)

    def open_review_queue(self):
        existing = getattr(self.console, "_review_dialog", None)
        if existing is None:
            existing = ReviewQueueDialog(self, self.console)
            self.console._review_dialog = existing
        existing.setModal(False)
        existing.reload()
        snap = getattr(self.console, "active_import_snapshot", None)
        if snap is not None:
            existing.update_import_status(snap)
        existing.show()
        existing.raise_()
        existing.activateWindow()
        return existing


class ReprocessPreviewDialog(QDialog):
    """Mostra valores atuais e sugeridos antes de gravar qualquer coisa."""

    def __init__(self, tcc, changes, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Reprocessar informações")
        self.resize(900, 520)
        layout = QVBoxLayout(self)
        title = plain_label(f"Reprocessamento de “{tcc.titulo or 'Sem título'}”"); title.setObjectName("sectionTitle"); title.setWordWrap(True)
        layout.addWidget(title)
        emptied = [FIELD_LABELS[item["campo"]] for item in changes if item["situacao"] == "esvazia"]
        altered = [FIELD_LABELS[item["campo"]] for item in changes if item["situacao"] in {"altera", "preenche"}]
        summary = []
        if altered:
            summary.append("Serão alterados/preenchidos: " + ", ".join(altered) + ".")
        if emptied:
            summary.append("ATENÇÃO: ficarão vazios (a nova análise não confirmou o valor atual): " + ", ".join(emptied) + ".")
        summary.append("Campos editados manualmente são preservados. Valores sugeridos não são marcados como revisados. O documento não é alterado.")
        info = plain_label("\n".join(summary)); info.setWordWrap(True); layout.addWidget(info)
        self.table = QTableWidget(len(changes), 4)
        self.table.setHorizontalHeaderLabels(["Campo", "Valor atual", "Sugestão", "Resultado"])
        self.table.verticalHeader().hide(); self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        colors = {"esvazia": QColor("#fde8e8"), "altera": QColor("#fff4d6"), "preenche": QColor("#e6f4ea")}
        for row, item in enumerate(changes):
            values = (
                FIELD_LABELS[item["campo"]],
                as_text(item["atual"]),
                as_text(item["sugerido"]) if item["situacao"] != "manual" else as_text(item["atual"]),
                SITUATION_LABELS[item["situacao"]],
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value); cell.setToolTip(plain_tooltip(value))
                if item["situacao"] in colors:
                    cell.setBackground(QBrush(colors[item["situacao"]]))
                self.table.setItem(row, column, cell)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch); header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        layout.addWidget(self.table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Aplicar alterações"); buttons.button(QDialogButtonBox.Ok).setProperty("variant", "primary")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        nothing = all(item["situacao"] in {"manual", "igual"} for item in changes)
        buttons.button(QDialogButtonBox.Ok).setEnabled(not nothing)
        if nothing:
            layout.addWidget(QLabel("A nova análise não traz mudanças."))
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        fit_initial_size(self)


class ReviewQueueDialog(QDialog):
    """Central de Revisão e Aprovação Contínua (não bloqueante durante importação).

    Invariantes: o formulário pertence a ``_current_tcc_id``; edições não salvas
    (``_dirty``) nunca são descartadas por uma atualização da fila; a gravação usa
    a revisão carregada (``_current_revision``) e um conflito devolve o rascunho
    ao operador em vez de sobrescrever a outra estação.
    """

    def __init__(self, catalog_tab, parent=None):
        super().__init__(parent)
        apply_theme(QApplication.instance())
        self.catalog = catalog_tab
        self._loading_form = False
        self._syncing = False
        self._dirty = False
        self._busy = False
        self._current_tcc_id = None
        self._current_revision = None
        self._force_closing = False
        self._conflict_draft = None

        self.setWindowTitle("Central de revisão e aprovação • Biblioteca Fatec")
        self.resize(1160, 740)
        self.setMinimumSize(620, 440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 10)
        layout.setSpacing(8)

        title = QLabel("Central de revisão e aprovação")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        self.hint = QLabel(
            "Trabalhos nesta fila ainda NÃO ficam visíveis aos alunos. Confira os campos destacados consultando o documento "
            "e clique em \"Aprovar\" (ou \"Corrigir e aprovar\") para publicar no catálogo. Durante uma importação, novos itens chegam automaticamente à fila."
        )
        self.hint.setWordWrap(True); self.hint.setObjectName("sectionHint"); layout.addWidget(self.hint)

        self.import_status_banner = plain_label("")
        self.import_status_banner.setObjectName("statusBanner")
        self.import_status_banner.setWordWrap(True)
        self.import_status_banner.setVisible(False)
        layout.addWidget(self.import_status_banner)
        self.copy_draft_button = QPushButton("Copiar rascunho da revisão")
        self.copy_draft_button.setToolTip("Copia os campos que você preencheu antes do conflito para que possa compará-los ao cadastro atualizado.")
        self.copy_draft_button.clicked.connect(self._copy_conflict_draft)
        self.copy_draft_button.hide()
        layout.addWidget(self.copy_draft_button)

        self.splitter = splitter = QSplitter(Qt.Horizontal)
        self.table = AdminTable([
            Column("Título / Arquivo", lambda tcc: tcc.titulo or getattr(tcc, "nome_arquivo_original", "") or "Sem título", width=140),
            Column("Situação", review_category, width=112),
            Column("Conferir", review_fields, width=118),
            Column("Motivo", review_reason, width=-1),
        ], text=catalog_text, filters=[
            ChoiceFilter("curso", "Curso", course_label),
            ChoiceFilter("ano", "Ano", lambda tcc: tcc.ano or "(sem ano)"),
            ChoiceFilter("faltando", "Campo a conferir", lambda tcc: [FIELD_LABELS[field] for field in field_notes(tcc)]),
            ChoiceFilter("classificacao", "Situação", review_category),
        ], empty_text="Não há trabalhos aguardando revisão.", search_placeholder="Pesquisar na fila", page_size=25)
        self.table.selectionChanged.connect(self._on_table_selection_changed)
        self.table.activated.connect(lambda _tcc: self.edit_current())
        splitter.addWidget(self.table)

        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(8, 0, 0, 0)
        side_layout.setSpacing(8)

        header_row = QHBoxLayout()
        self.position = plain_label("0 na fila")
        self.position.setObjectName("resultCount")
        self.file_badge = plain_label("")
        self.file_badge.setObjectName("sectionHint")
        header_row.addWidget(self.position)
        header_row.addStretch()
        header_row.addWidget(self.file_badge)
        side_layout.addLayout(header_row)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setMinimumHeight(80)
        form_container = QWidget()
        form_root = QVBoxLayout(form_container)
        form_root.setContentsMargins(2, 2, 6, 2)
        form_root.setSpacing(8)

        self.reason_box = plain_label("Selecione um trabalho para revisar.")
        self.reason_box.setObjectName("reviewNotice")
        self.reason_box.setWordWrap(True)
        form_root.addWidget(self.reason_box)

        card = QFrame()
        card.setObjectName("dialogCard")
        form = QFormLayout(card)
        form.setContentsMargins(12, 10, 12, 10)
        form.setVerticalSpacing(6)
        form.setHorizontalSpacing(12)

        self.fields = {}
        self.field_hints = {}
        self._suggestion_buttons = []

        def add_field_row(field_name, label, widget, placeholder=""):
            if placeholder and hasattr(widget, "setPlaceholderText"):
                widget.setPlaceholderText(placeholder)
            widget.setAccessibleName(label)
            holder = QWidget()
            v = QVBoxLayout(holder)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(2)
            v.addWidget(widget)
            hint_lbl = plain_label("")
            hint_lbl.setProperty("role", "fieldHint")
            hint_lbl.setWordWrap(True)
            hint_lbl.setVisible(False)
            v.addWidget(hint_lbl)
            self.field_hints[field_name] = hint_lbl
            form.addRow(label + ":", holder)
            return widget

        self.fields["titulo"] = add_field_row("titulo", "Título", QLineEdit(), "Título completo do trabalho")
        self.fields["autores"] = add_field_row("autores", "Autores", QLineEdit(), "Separe os autores com ponto e vírgula")

        course_holder = QWidget()
        course_row = QHBoxLayout(course_holder)
        course_row.setContentsMargins(0, 0, 0, 0)
        self.course = SearchableComboBox(); self.course.setAccessibleName("Curso")
        self.new_course_button = QPushButton("+ Curso")
        self.new_course_button.setToolTip("Cadastrar novo curso sem sair da revisão")
        self.new_course_button.clicked.connect(self._create_course)
        course_row.addWidget(self.course, 1)
        course_row.addWidget(self.new_course_button)
        add_field_row("curso", "Curso", course_holder)

        self.fields["orientador"] = add_field_row("orientador", "Orientador", QLineEdit(), "Nome do orientador")
        self.fields["ano"] = add_field_row("ano", "Ano", QLineEdit(), "Ex.: 2024")
        self.document_type = ComboBox()
        add_field_row("tipo_documental", "Tipo documental", self.document_type)
        self.fields["palavras_chave"] = add_field_row("palavras_chave", "Palavras-chave", QLineEdit(), "Separe com ponto e vírgula")
        self.summary = QPlainTextEdit(); self.summary.setMinimumHeight(88)
        add_field_row("resumo", "Resumo", self.summary)

        for name, widget in self.fields.items():
            widget.textChanged.connect(self._mark_dirty)
        self.course.currentIndexChanged.connect(self._mark_dirty)
        self.document_type.currentIndexChanged.connect(self._mark_dirty)
        self.summary.textChanged.connect(self._mark_dirty)

        form_root.addWidget(card)

        self.evidence_frame = QFrame()
        self.evidence_frame.setObjectName("evidenceBox")
        evidence_layout = QVBoxLayout(self.evidence_frame)
        evidence_layout.setContentsMargins(10, 8, 10, 8)
        evidence_layout.setSpacing(4)
        ev_header = QHBoxLayout()
        ev_title = QLabel("Evidências da extração automática")
        ev_title.setObjectName("fieldCaption")
        self.evidence_toggle = QPushButton("Ocultar evidências")
        self.evidence_toggle.setCheckable(True); self.evidence_toggle.setChecked(True)
        self.evidence_toggle.toggled.connect(self._toggle_evidence)
        ev_header.addWidget(ev_title); ev_header.addStretch(); ev_header.addWidget(self.evidence_toggle)
        evidence_layout.addLayout(ev_header)

        self.evidence_body = QWidget()
        self.evidence_body_layout = QVBoxLayout(self.evidence_body)
        self.evidence_body_layout.setContentsMargins(0, 4, 0, 0)
        self.evidence_body_layout.setSpacing(4)
        self.details = plain_label("Selecione um trabalho.")
        self.details.setWordWrap(True); self.details.setAlignment(Qt.AlignTop)
        self.evidence_body_layout.addWidget(self.details)
        self.suggestion_bar = QVBoxLayout()  # lado a lado alargavam o formulário além da tela
        self.evidence_body_layout.addLayout(self.suggestion_bar)
        evidence_layout.addWidget(self.evidence_body)
        form_root.addWidget(self.evidence_frame)
        form_root.addStretch(1)

        scroll.setWidget(form_container)
        side_layout.addWidget(scroll, 1)

        self.actions_grid = QGridLayout()
        self.actions_grid.setHorizontalSpacing(6); self.actions_grid.setVerticalSpacing(6)
        self.previous_button = QPushButton("‹ Anterior")
        self.next_button = QPushButton("Próximo ›")
        self.open_doc_button = QPushButton("Abrir documento")
        self.open_doc_button.setToolTip("Abre o PDF/DOCX no visualizador protegido sem fechar esta fila nem perder edições")
        self.save_later_button = QPushButton("Salvar p/ depois")
        self.save_later_button.setToolTip("Salva alterações mantendo o trabalho em revisão (oculto aos alunos)")
        self.approve_button = QPushButton("Aprovar")
        self.approve_button.setProperty("variant", "primary")
        self.approve_button.setToolTip("Confirma os dados e publica o trabalho no catálogo visível aos alunos")

        self.reprocess_button = QPushButton("Reprocessar…")
        self.reprocess_button.setToolTip("Relê o arquivo para sugerir campos automáticos sem sobrescrever edições manuais")
        self.archive_button = QPushButton("Arquivar")
        self.archive_button.setToolTip("Preserva o documento fora da consulta pública dos alunos")
        self.trash_button = QPushButton("Enviar p/ Lixeira")
        self.trash_button.setProperty("variant", "danger")
        self.trash_button.setToolTip("Move para a Lixeira reversível (nunca apaga arquivos)")
        self.close_button = QPushButton("Fechar")

        self.previous_button.clicked.connect(lambda: self.move(-1))
        self.next_button.clicked.connect(lambda: self.move(1))
        self.open_doc_button.clicked.connect(self.open_document)
        self.save_later_button.clicked.connect(self.save_for_later)
        self.approve_button.clicked.connect(self.approve_current)
        self.reprocess_button.clicked.connect(self.reprocess_current)
        self.archive_button.clicked.connect(self.archive_current)
        self.trash_button.clicked.connect(self.trash_current)
        self.close_button.clicked.connect(self.accept)

        self._all_action_buttons = (
            self.previous_button, self.next_button, self.open_doc_button,
            self.save_later_button, self.approve_button,
            self.reprocess_button, self.archive_button, self.trash_button, self.close_button,
        )
        for btn in self._all_action_buttons:
            btn.setMinimumHeight(28)
        self._action_columns = 0
        self._layout_review_actions(5)
        side_layout.addLayout(self.actions_grid)

        splitter.addWidget(side)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, 1)

        self.reload()
        fit_initial_size(self)

    def _layout_review_actions(self, columns):
        if columns == getattr(self, "_action_columns", 0):
            return
        while self.actions_grid.count():
            self.actions_grid.takeAt(0)
        for index, btn in enumerate(self._all_action_buttons):
            row, col = divmod(index, columns)
            self.actions_grid.addWidget(btn, row, col)
        self._action_columns = columns

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.height() < 560 or self.width() < 860
        if hasattr(self, "hint"):
            self.hint.setVisible(not compact)
        vertical = self.width() < 820
        if hasattr(self, "splitter"):
            self.splitter.setOrientation(Qt.Vertical if vertical else Qt.Horizontal)
        if hasattr(self, "table"):
            stacked = vertical and self.height() < 560
            self.table.setMinimumHeight(156 if stacked else 0)
            self.table.setMaximumHeight(168 if stacked else 16777215)
        cols = 5 if (self.width() >= 1080 or (vertical and self.width() >= 640)) else 3
        self._layout_review_actions(cols)

    # -------------------------------------------------------------- state
    def pending(self):
        return [tcc for tcc in self.catalog.console.service.list() if tcc.status == "REVISAO"]

    def current_tcc(self):
        return self.table.selected()

    def update_import_status(self, snap):
        if snap and snap.get("running"):
            eta = f" • Estimativa: ~{_format_duration(snap['eta'])}" if snap.get("eta") is not None else ""
            self.import_status_banner.setText(
                f"Importação em andamento em segundo plano: {snap['position']} de {snap['total']} ({snap['percent']}%) • "
                f"Aprovados: {snap['integrated']} • Para revisão: {snap['review']}{eta} — "
                "novos trabalhos que precisarem de revisão entram nesta fila sem apagar suas edições."
            )
            self.import_status_banner.setVisible(True)
        else:
            self.import_status_banner.setVisible(False)

    def sync_queue(self, new_tcc_id=None):
        """Atualiza a fila durante importação em andamento sem descartar edições atuais."""
        selected = self.table.selected()
        keep_id = self._current_tcc_id or (selected.id if selected else None)
        remaining = self.pending()
        self._syncing = True
        self.table.blockSignals(True)
        try:
            self.table.set_records(remaining, keep_page=True)
            if keep_id and not self.table.select_key(keep_id):
                keep_id = None
            if keep_id is None and new_tcc_id:
                self.table.select_key(new_tcc_id)
            if self.table.selected() is None and self.table.visible_records():
                self.table.view.selectRow(0)
        finally:
            self.table.blockSignals(False)
            self._syncing = False
        new_selected = self.table.selected()
        if new_selected is not None and new_selected.id == self._current_tcc_id and self._dirty:
            rows = self.table.filtered
            index = rows.index(new_selected) + 1 if new_selected in rows else 0
            self.position.setText(f"Trabalho {index} de {len(rows)} na fila (edição em andamento)")
            return
        if new_selected is None or new_selected.id != self._current_tcc_id:
            self.show_details()

    def reload(self, select_id=None):
        self._syncing = True
        self.table.blockSignals(True)
        try:
            self.table.set_records(self.pending(), keep_page=True)
            if select_id is not None:
                self.table.select_key(select_id)
            if self.table.selected() is None and self.table.visible_records():
                self.table.view.selectRow(0)
        finally:
            self.table.blockSignals(False)
            self._syncing = False
        self.show_details()

    def _on_table_selection_changed(self):
        if self._syncing or self._loading_form:
            return
        selected = self.table.selected()
        selected_id = selected.id if selected else None
        if selected_id == self._current_tcc_id:
            return
        if self._current_tcc_id and selected_id != self._current_tcc_id and self._dirty:
            choice = self._prompt_unsaved()
            if choice == "cancel":
                self._syncing = True
                self.table.blockSignals(True)
                try:
                    self.table.select_key(self._current_tcc_id)
                finally:
                    self.table.blockSignals(False)
                    self._syncing = False
                return
            if choice == "save":
                self._save_current(mark_reviewed=False, after_id=selected_id)
                return
        self.show_details()

    def _prompt_unsaved(self):
        """Pergunta sobre edições não salvas: "save", "discard" ou "cancel"."""
        box = QMessageBox(
            QMessageBox.Question,
            "Alterações não salvas",
            "Você editou informações deste trabalho e ainda não salvou.\nDeseja salvar para revisar depois antes de trocar de trabalho?",
            QMessageBox.NoButton,
            self,
        )
        save_btn = box.addButton("Salvar e continuar", QMessageBox.AcceptRole)
        discard_btn = box.addButton("Descartar alterações", QMessageBox.DestructiveRole)
        box.addButton("Cancelar", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save_btn:
            return "save"
        if clicked is discard_btn:
            return "discard"
        return "cancel"

    def _toggle_evidence(self, checked):
        self.evidence_body.setVisible(checked)
        self.evidence_toggle.setText("Ocultar evidências" if checked else "Mostrar evidências")

    def _mark_dirty(self, *_args):
        if self._loading_form or not self._current_tcc_id:
            return
        self._dirty = True
        self._update_action_buttons()

    def _set_attention(self, widget, active):
        widget.setProperty("attention", "true" if active else "false")
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def show_details(self):
        tcc = self.table.selected()
        total = len(self.table.filtered)
        self._loading_form = True
        try:
            self._clear_suggestion_buttons()
            if tcc is None:
                self._current_tcc_id = None
                self._current_revision = None
                self._dirty = False
                self.position.setText(f"{total} na fila")
                self.file_badge.setText("")
                self.reason_box.setText("Não há trabalhos aguardando revisão." if not total else "Selecione um trabalho na lista à esquerda.")
                self.details.setText("Nenhum trabalho selecionado.")
                for name, widget in self.fields.items():
                    widget.clear()
                    self._set_attention(widget, False)
                    self.field_hints[name].setVisible(False)
                self.course.clear()
                self._set_attention(self.course, False)
                self.field_hints["curso"].setVisible(False)
                self.document_type.clear()
                self._set_attention(self.document_type, False)
                self.field_hints["tipo_documental"].setVisible(False)
                self.summary.clear()
                self._set_attention(self.summary, False)
                self.field_hints["resumo"].setVisible(False)
                self._update_action_buttons()
                return

            self._current_tcc_id = tcc.id
            self._current_revision = getattr(tcc, "_metadata_revision", None)
            self._dirty = False
            index = self.table.filtered.index(tcc) + 1 if tcc in self.table.filtered else 0
            self.position.setText(f"Trabalho {index} de {total} na fila")
            original = getattr(tcc, "nome_arquivo_original", "") or "Arquivo sem nome"
            self.file_badge.setText(f"Arquivo: {original} ({document_format(tcc)})")

            attention = field_attention(tcc)
            self.reason_box.setText(
                "Por que está em revisão:\n"
                + "\n".join(f"• {line}" for line in review_details(tcc))
                + ("\nConfira se este documento pertence ao acervo antes de aprovar."
                   if review_category(tcc) == "Possivelmente não acadêmico" else "")
                + ("\nSó os campos destacados precisam de conferência; os demais foram identificados." if attention else "")
            )

            self.fields["titulo"].setText(tcc.titulo or "")
            self.fields["autores"].setText("; ".join(tcc.autores or []))
            populate_course_combo(self.course, tcc, self.catalog.courses_for_editor())
            self.fields["orientador"].setText(tcc.orientador or "")
            self.fields["ano"].setText(str(tcc.ano or ""))
            self.document_type.clear()
            self.document_type.addItems([
                item for item in dict.fromkeys(
                    ["TCC", "Artigo", "Manual", "Relatório", "Monografia", "Projeto", "Outro", tcc.tipo_documental]
                ) if item
            ])
            self.document_type.setCurrentText(tcc.tipo_documental or "TCC")
            self.fields["palavras_chave"].setText("; ".join(tcc.palavras_chave or []))
            self.summary.setPlainText(tcc.resumo or "")

            widget_map = {
                **self.fields,
                "curso": self.course,
                "tipo_documental": self.document_type,
                "resumo": self.summary,
            }
            for field_name, widget in widget_map.items():
                needs = field_name in attention
                self._set_attention(widget, needs)
                hint_lbl = self.field_hints[field_name]
                if needs:
                    hint_lbl.setText(attention[field_name])
                    hint_lbl.setVisible(True)
                else:
                    hint_lbl.setVisible(False)

            ev_rows = extraction_evidence_rows(tcc)
            ev_lines = [
                "Origem dos campos: " + ", ".join(f"{label}: {origin}" for label, origin in origin_summary(tcc)),
                "",
            ]
            for row in ev_rows:
                parts = [f"• {row['label']}: {row['status']}"]
                if row["page"]:
                    parts.append(f"({row['page']})")
                if row["reason"]:
                    parts.append(f"— {row['reason']}")
                elif row["excerpt"]:
                    parts.append(f"— \"{row['excerpt'][:140]}\"")
                ev_lines.append(" ".join(parts))
                suggested = row.get("suggested")
                if suggested not in (None, "", []):
                    preview = as_text(suggested)[:45]
                    btn = QPushButton(f"Usar sugestão de {row['label']}: {preview}")
                    btn.setToolTip(f"Preenche o campo {row['label']} com o texto extraído para conferência antes de aprovar")
                    btn.clicked.connect(lambda _c=False, f=row["field"], val=suggested: self._apply_suggestion(f, val))
                    self.suggestion_bar.addWidget(btn)
                    self._suggestion_buttons.append(btn)
            self.details.setText("\n".join(ev_lines))
        finally:
            self._loading_form = False
        self._update_action_buttons()

    def _clear_suggestion_buttons(self):
        for btn in self._suggestion_buttons:
            self.suggestion_bar.removeWidget(btn)
            btn.deleteLater()
        self._suggestion_buttons.clear()

    def _apply_suggestion(self, field_name, suggested):
        text = as_text(suggested)
        if field_name == "resumo":
            self.summary.setPlainText(text)
        elif field_name == "curso":
            idx = self.course.findData(text)
            if idx < 0:
                idx = self.course.findText(text)
            if idx >= 0:
                self.course.setCurrentIndex(idx)
        elif field_name == "tipo_documental":
            idx = self.document_type.findText(text)
            if idx >= 0:
                self.document_type.setCurrentIndex(idx)
        elif field_name in self.fields:
            self.fields[field_name].setText(text)

    def _update_action_buttons(self):
        has_item = self.table.selected() is not None
        enabled = has_item and not self._busy
        for btn in (self.open_doc_button, self.save_later_button, self.approve_button,
                    self.reprocess_button, self.archive_button, self.trash_button,
                    self.previous_button, self.next_button):
            btn.setEnabled(enabled)
        self.approve_button.setText("Corrigir e aprovar" if self._dirty else "Aprovar")
        tcc = self.table.selected()
        if tcc is not None:
            self.archive_button.setText("Restaurar" if tcc.status == "ARQUIVADO" else "Arquivar")

    def _form_values(self):
        return {
            "titulo": self.fields["titulo"].text().strip(),
            "autores": [v.strip() for v in self.fields["autores"].text().split(";") if v.strip()],
            "curso": self.course.currentData() or "",
            "orientador": self.fields["orientador"].text().strip(),
            "ano": self.fields["ano"].text().strip(),
            "tipo_documental": self.document_type.currentText().strip() or "TCC",
            "palavras_chave": [v.strip() for v in self.fields["palavras_chave"].text().split(";") if v.strip()],
            "resumo": self.summary.toPlainText().strip(),
        }

    def _validate_for_approval(self, values):
        problems = []
        if not values["titulo"]:
            problems.append("Título")
        if not values["autores"]:
            problems.append("Autores")
        if not values["curso"]:
            problems.append("Curso")
        if not plausible_year(values["ano"]):
            problems.append("Ano (informe um ano válido)")
        if problems:
            QMessageBox.warning(
                self,
                "Campos obrigatórios pendentes",
                "Para aprovar e liberar o trabalho para consulta dos alunos, preencha: " + ", ".join(problems) + ".",
            )
            return False
        return True

    def _create_course(self):
        name, ok = plain_text_prompt(self, "Criar curso", "Nome do novo curso:")
        if not ok or not name.strip():
            return
        try:
            created = self.catalog.create_course(name)
        except (ValueError, PermissionError, OSError) as error:
            plain_notice(self, "Cursos", str(error))
            return
        idx = self.course.findData(created)
        if idx < 0:
            self.course.addItem(created, created)
            idx = self.course.count() - 1
        self.course.setCurrentIndex(idx)

    # -------------------------------------------------------------- actions
    def move(self, delta):
        rows = self.table.filtered
        if not rows:
            return
        current = self.table.selected()
        index = rows.index(current) if current in rows else -1
        target = max(0, min(len(rows) - 1, index + delta))
        if target == index:
            return
        if self._dirty:
            choice = self._prompt_unsaved()
            if choice == "cancel":
                return
            if choice == "save":
                self._save_current(mark_reviewed=False, after_id=self.table.key(rows[target]))
                return
        self.table.page = target // self.table.page_size
        self.table._show_page(self.table.key(rows[target]))
        self.show_details()

    def edit_current(self):
        if self.table.selected() is not None:
            self.fields["titulo"].setFocus()

    def open_document(self):
        tcc = self.table.selected()
        if not tcc:
            return
        parent = self.catalog.console.parent()
        if parent is not None and hasattr(parent, "open"):
            parent.open(tcc)

    def approve_current(self):
        tcc = self.table.selected()
        if not tcc or self._busy:
            return
        values = self._form_values()
        if not self._validate_for_approval(values) or not self._confirm_empty(tcc, values):
            return
        self._save_current(mark_reviewed=True)

    def _confirm_empty(self, tcc, values):
        """Campo opcional destacado e vazio: a ausência é confirmada conscientemente.

        Ao aprovar, todos os campos passam a ser decisão humana e o reprocessamento
        não volta a preenchê-los nem a alertar sobre eles.
        """
        empty = [FIELD_LABELS[field] for field in field_notes(tcc) if not values.get(field)]
        return not empty or plain_question(
            self, "Confirmar campos vazios",
            "Estes campos ficarão vazios: " + ", ".join(empty) + ".\n\nVocê conferiu o documento e confirma que essa informação não existe nele?") == QMessageBox.Yes

    def save_for_later(self):
        tcc = self.table.selected()
        if not tcc or self._busy:
            return
        self._save_current(mark_reviewed=False)

    def _save_current(self, mark_reviewed, after_id=None):
        """Grava a revisão em segundo plano; ``mark_reviewed`` aprova.

        Trabalha sobre uma cópia, para que uma falha não altere o registro exibido.
        ``after_id`` é o próximo trabalho a selecionar.
        """
        tcc = self.table.selected()
        if not tcc or self._busy:
            return
        values = self._form_values()
        rows = self.table.filtered
        position = rows.index(tcc) if tcc in rows else 0
        tcc = deepcopy(tcc)
        tcc._metadata_revision = self._current_revision
        self._busy = True
        self._update_action_buttons()

        def operation():
            return self.catalog.console.service.update(tcc, values, mark_reviewed=mark_reviewed)

        def completed(updated):
            self._busy = False
            self._dirty = False
            self.catalog.reload()
            if hasattr(self.catalog.console, "update_review_badge"):
                self.catalog.console.update_review_badge()
            if mark_reviewed:
                self.catalog.console.audit_notice(
                    updated,
                    f'"{updated.titulo or "Sem título"}" aprovado e publicado no acervo.',
                )
            else:
                self.catalog.console.notify(
                    f'Alterações de "{updated.titulo or "Sem título"}" salvas; o trabalho segue em revisão.'
                )
            remaining = self.pending()
            self._syncing = True
            self.table.blockSignals(True)
            try:
                self.table.set_records(remaining, keep_page=True)
                rows_after = self.table.filtered
                if rows_after:
                    if after_id and self.table.select_key(after_id):
                        pass
                    elif not mark_reviewed and self.table.select_key(updated.id):
                        pass
                    else:
                        target = min(position, len(rows_after) - 1)
                        self.table.page = target // self.table.page_size
                        self.table._show_page(self.table.key(rows_after[target]))
            finally:
                self.table.blockSignals(False)
                self._syncing = False
            self.show_details()
            self._update_action_buttons()

        def failed(detail):
            self._busy = False
            self._update_action_buttons()
            if detail == CATALOG_CONFLICT_MESSAGE:
                self._conflict_draft = values
                self.copy_draft_button.show()
                self._busy = True
                self._update_action_buttons()

                def refreshed(_):
                    self._busy = False
                    self.catalog.reload()
                    self.reload(select_id=tcc.id)
                    plain_notice(self, "Registro atualizado externamente",
                                 detail + "\n\nOs dados atuais foram carregados. Use Copiar rascunho da revisão para recuperar os campos que preencheu.",
                                 QMessageBox.Warning)

                def refresh_failed(message):
                    self._busy = False
                    self._update_action_buttons()
                    plain_notice(self, "Registro atualizado externamente", detail + "\n\n" + message, QMessageBox.Warning)

                self.catalog.console.task(self.catalog.console.service.refresh, refreshed, refresh_failed)
            else:
                plain_notice(self, "Revisão", detail or "Não foi possível salvar a revisão.", QMessageBox.Warning)

        self.catalog.console.task(operation, completed, failed=failed)

    def _copy_conflict_draft(self):
        """Copia o que foi digitado antes de um conflito entre estações."""
        if self._conflict_draft:
            QApplication.clipboard().setText("\n".join(
                f"{FIELD_LABELS[field]}: {as_text(value)}" for field, value in self._conflict_draft.items()
            ))
            self.catalog.console.notify("Campos do rascunho copiados.")

    def reprocess_current(self):
        tcc = self.table.selected()
        if not tcc or self._busy:
            return
        self.catalog.reprocess(tcc, done=lambda: self.reload(select_id=tcc.id))

    def archive_current(self):
        tcc = self.table.selected()
        if not tcc or self._busy:
            return
        self.catalog.archive(tcc, done=self.reload)

    def trash_current(self):
        tcc = self.table.selected()
        if not tcc or self._busy:
            return
        self.catalog.trash(tcc, done=self.reload)

    def force_close(self):
        self._force_closing = True
        self._dirty = False
        self.done(QDialog.Rejected)
        self.hide()

    def closeEvent(self, event):
        if self._busy:
            event.ignore()
            return
        if self._dirty and not self._force_closing:
            choice = self._prompt_unsaved()
            if choice == "cancel":
                event.ignore()
                return
            if choice == "save":
                event.ignore()
                self._save_current(mark_reviewed=False)
                return
        super().closeEvent(event)
