"""Importação de documentos: um ou vários arquivos, pastas e a pasta Entrada.

O operador só escolhe o curso (para todos ou por pasta) e inicia; título,
autores, orientador, ano, resumo, palavras-chave e tipo são extraídos
automaticamente. Documentos incertos vão para a fila de revisão; inválidos e
duplicados não são importados e a origem é preservada.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QObject, QRunnable, QSize, QThreadPool, Signal
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from src.services.batch_import_service import (CANCELADO, DUPLICADO, DUPLICADO_LIXEIRA, DUPLICADO_LOTE, ERRO, INTEGRADO, INVALIDO,
                                               REVISAO, STATUS_LABELS, BatchImportService, ImportRequest, collect_documents)
from src.services.import_journal import ImportJournal, PENDING, PROCESSING
from src.storage.local_storage import LocalFolderStorage
from src.ui.combo import SearchableComboBox
from src.ui.layout_utils import fit_initial_size
from src.ui.text_safety import plain_label, plain_notice, plain_tooltip
from src.ui.workers import OperationWorker, connect_worker

COLORS = {INTEGRADO: "#e6f4ea", REVISAO: "#fff4ce", DUPLICADO: "#eceff1", DUPLICADO_LIXEIRA: "#eceff1", DUPLICADO_LOTE: "#eceff1",
          INVALIDO: "#fde7e9", ERRO: "#fde7e9", CANCELADO: "#f3f3f3"}
COLUMNS = ("Arquivo", "Pasta", "Curso", "Situação", "Detalhe")


def _format_duration(seconds):
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total} s"
    minutes, rem = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {rem:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


class BatchSignals(QObject):
    """Sinais do lote, recebidos na GUI por conexão enfileirada."""
    progress = Signal(int, int, str, object, object)
    finished = Signal(object)
    failed = Signal(str)


class BatchWorker(QRunnable):
    """Executa o lote fora da thread da interface.

    O cancelamento usa um Event próprio e só vale entre etapas seguras.
    """

    def __init__(self, run, cancel_event=None):
        super().__init__()
        self.run_batch = run
        self.cancel_event = cancel_event or threading.Event()
        self.signals = BatchSignals()

    def cancel(self):
        self.cancel_event.set()

    def run(self):
        try:
            summary = self.run_batch(lambda *args: self.signals.progress.emit(*args), self.cancel_event.is_set)
        except Exception as error:  # permissão, compartilhamento indisponível...
            self.signals.failed.emit(str(error) or type(error).__name__)
            return
        self.signals.finished.emit(summary)


class ImportDialog(QDialog):
    """Seleção, curso, acompanhamento e retomada de um lote.

    Com ``entry_service``, trabalha sobre a pasta Entrada; com ``recovered``,
    retoma um lote interrompido. Pode continuar oculto em segundo plano. Só um
    lote por sessão.
    """
    catalog_changed = Signal()
    review_requested = Signal()
    item_processed = Signal(object)
    progress_updated = Signal(dict)
    batch_finished = Signal(object)

    def __init__(self, service, session, parent=None, entry_service=None, session_checker=None, recovered=None):
        super().__init__(parent)
        self.service, self.session, self.entry_service = service, session, entry_service
        self._session_checker = session_checker
        self._allow_background = False
        self._closing_for_session = False
        self.entry_mode = entry_service is not None
        self.rows = []  # dict(source, group, course, status, message)
        storage = getattr(service, "storage", None)
        self.journal = ImportJournal(storage) if isinstance(storage, LocalFolderStorage) else None
        self._recovered = recovered is not None
        self._batch_indexes = []
        self._journal_id = None
        self.batch_closed = False
        self.pool = QThreadPool.globalInstance()
        self.worker = None
        self._cancel_event = None
        self._course_tasks = set()
        self._started_at = 0.0
        self._batch_total = 0
        self._current_name = ""
        self._current_stage = ""
        self.setAcceptDrops(not self.entry_mode and not self._recovered)
        heading = ("Importação interrompida" if self._recovered else
                   "Sincronizar pasta Entrada" if self.entry_mode else "Importar documentos")
        self.setWindowTitle(f"{heading} • Biblioteca Fatec")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14); outer.setSpacing(10)
        # Em telas baixas (ex.: 1024x768 a 150%) o conteúdo rola e os botões continuam visíveis.
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(10)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.NoFrame); scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        title = QLabel(heading); title.setObjectName("sectionTitle")
        layout.addWidget(title)
        hint = QLabel(("Consulte o resultado de cada documento e confira se as origens continuam disponíveis."
                       if self._recovered else
                       "Associe cada pasta da Entrada a um curso cadastrado (o nome da pasta é só uma sugestão). Pastas sem curso ficam na Entrada."
                       if self.entry_mode else
                       "Escolha o curso e adicione documentos PDF ou DOCX (ou arraste arquivos e pastas para cá). "
                       "Os metadados são extraídos automaticamente; arquivos originais nunca são alterados, duplicados são ignorados e você pode continuar revisando em segundo plano."))
        hint.setObjectName("sectionHint"); hint.setWordWrap(True); layout.addWidget(hint)

        course_row = QHBoxLayout()
        self.course = SearchableComboBox(); self.course.setAccessibleName("Curso para os documentos"); self.course.setMinimumWidth(220)
        self.course.setToolTip("Única informação obrigatória antes de importar; o curso escolhido sempre prevalece.")
        create = QPushButton("+ Criar curso"); create.clicked.connect(self.create_course)
        create.setToolTip("Cadastra um novo curso caso ainda não exista na lista")
        apply_selected = QPushButton("Aplicar aos selecionados"); apply_selected.clicked.connect(lambda: self.apply_course(selected_only=True))
        apply_selected.setToolTip("Define o curso apenas nos documentos selecionados na tabela")
        apply_all = QPushButton("Aplicar a todos"); apply_all.clicked.connect(lambda: self.apply_course(selected_only=False))
        apply_all.setToolTip("Define o curso em todos os documentos aguardando importação")
        course_row.addWidget(QLabel("Curso:")); course_row.addWidget(self.course, 1)
        for button in (create, apply_selected, apply_all):
            course_row.addWidget(button)
        layout.addLayout(course_row)

        tools = QGridLayout(); tools.setHorizontalSpacing(8); tools.setVerticalSpacing(6)
        self.add_files_button = QPushButton("Adicionar arquivos…"); self.add_files_button.clicked.connect(self.add_files)
        self.add_files_button.setToolTip("Escolhe um ou vários arquivos PDF ou DOCX sem alterar os originais")
        self.add_folder_button = QPushButton("Adicionar pasta…"); self.add_folder_button.clicked.connect(self.add_folder)
        self.add_folder_button.setToolTip("Adiciona todos os documentos PDF e DOCX de uma pasta")
        self.subfolders = QCheckBox("Incluir subpastas"); self.subfolders.setChecked(True)
        self.subfolders.setToolTip("Quando marcado, também procura documentos dentro das subpastas")
        self.remove_button = QPushButton("Remover selecionados"); self.remove_button.clicked.connect(self.remove_selected)
        self.remove_button.setToolTip("Tira os itens selecionados apenas desta fila de importação")
        self.clear_button = QPushButton("Limpar"); self.clear_button.clicked.connect(self.clear_rows)
        self.clear_button.setToolTip("Limpa a lista de documentos desta janela")
        self.group = SearchableComboBox(); self.group.setAccessibleName("Selecionar documentos por pasta"); self.group.activated.connect(self.select_group)
        widgets = ([self.add_files_button, self.add_folder_button, self.subfolders, self.remove_button, self.clear_button]
                   if not self.entry_mode else [])
        for column, widget in enumerate(widgets):
            tools.addWidget(widget, 0, column)
        tools.addWidget(QLabel("Selecionar pasta:"), 1, 0); tools.addWidget(self.group, 1, 1, 1, 3)
        self.use_suggestions = QPushButton("Usar sugestões de curso"); self.use_suggestions.clicked.connect(self.apply_suggestions)
        self.use_suggestions.setVisible(self.entry_mode); tools.addWidget(self.use_suggestions, 1, 4)
        layout.addLayout(tools)

        self.table = QTableWidget(0, len(COLUMNS)); self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers); self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader(); header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in (1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.setAccessibleName("Documentos do lote"); self.table.setMinimumHeight(110)
        self.table.setAlternatingRowColors(True)
        layout.addWidget(self.table, 1)

        self.remove_entry = QCheckBox("Remover da Entrada os arquivos importados (só depois de conferir cadastro e SHA-256)")
        self.remove_entry.setChecked(True); self.remove_entry.setVisible(self.entry_mode)
        layout.addWidget(self.remove_entry)
        self.progress = QProgressBar(); self.progress.setTextVisible(True); self.progress.setVisible(False)
        self.progress.setAccessibleName("Documentos processados no lote")
        layout.addWidget(self.progress)
        self.status = plain_label("Adicione documentos e escolha o curso." if not self.entry_mode else "Carregando a Entrada…")
        self.status.setWordWrap(True); self.status.setAccessibleName("Andamento da importação"); self.status.setObjectName("statusBanner")
        layout.addWidget(self.status)
        self.counters = QLabel(""); self.counters.setWordWrap(True); self.counters.setObjectName("sectionHint"); layout.addWidget(self.counters)

        buttons = QGridLayout()
        buttons.setHorizontalSpacing(6); buttons.setVerticalSpacing(6)
        self.start_button = QPushButton("Importar"); self.start_button.setProperty("variant", "primary"); self.start_button.clicked.connect(self.start)
        self.background_button = QPushButton("Continuar em segundo plano"); self.background_button.clicked.connect(self.continue_in_background)
        self.background_button.setToolTip("Oculta esta janela enquanto a importação continua e libera outras áreas da Administração")
        self.background_button.setEnabled(False)
        self.cancel_button = QPushButton("Cancelar importação"); self.cancel_button.clicked.connect(self.cancel); self.cancel_button.setEnabled(False)
        self.cancel_button.setToolTip("Interrompe os próximos arquivos em ponto seguro, preservando os já gravados")
        self.failures_button = QPushButton("Mostrar só falhas"); self.failures_button.setCheckable(True); self.failures_button.toggled.connect(self.filter_failures)
        self.retry_button = QPushButton("Tentar novamente"); self.retry_button.clicked.connect(self.retry); self.retry_button.setEnabled(False)
        self.retry_button.setToolTip("Reprocessa somente os itens com falha ou cancelados")
        self.review_button = QPushButton("Abrir fila de revisão"); self.review_button.clicked.connect(self.open_review); self.review_button.setEnabled(False)
        self.review_button.setToolTip("Abre a Central de Revisão para conferir e aprovar trabalhos mesmo durante a importação")
        self.close_button = QPushButton("Fechar"); self.close_button.clicked.connect(self.accept)
        self.end_batch_button = QPushButton("Encerrar lote"); self.end_batch_button.clicked.connect(self.end_batch)
        self.end_batch_button.setVisible(self._recovered)
        if self._recovered:
            self.start_button.hide()
            self.retry_button.setProperty("variant", "primary")
            self._action_buttons = (
                self.retry_button, self.background_button, self.cancel_button,
                self.failures_button, self.review_button, self.close_button, self.end_batch_button,
            )
        else:
            self._action_buttons = (
                self.start_button, self.background_button, self.cancel_button,
                self.failures_button, self.retry_button, self.review_button, self.close_button,
            )
        self._button_grid = buttons
        self._button_columns = 0
        self._layout_action_buttons(2)
        outer.addLayout(buttons)
        if self._recovered:
            data, items, _ = recovered
            self._journal_id = data["id"]
            self._batch_indexes = list(range(len(items)))
            self.rows = [dict(source=item.request.source, group=item.request.group, course=item.request.course,
                              status=CANCELADO if item.status in {PENDING, PROCESSING} else item.status,
                              message=item.message, tcc_id=item.tcc_id) for item in items]
            self.retry_button.setText("Retomar importação")
            for index in reversed(range(course_row.count())):
                widget = course_row.itemAt(index).widget()
                if widget:
                    widget.hide()
            for index in range(tools.count()):
                tools.itemAt(index).widget().hide()
            self.remove_entry.hide()
            self.status.setText("Foi encontrada uma importação interrompida. Você pode retomar os documentos pendentes ou encerrar o lote.")
            self.refresh_table()
        else:
            self.reload_courses()
        if self.entry_mode and not self._recovered:
            self._course_task(entry_service.pending_files, self._load_entry)
        self.resize(self.sizeHint().expandedTo(QSize(980, 660)))  # botões em duas linhas, sem sobreposição
        fit_initial_size(self)

    def _layout_action_buttons(self, columns):
        if columns == getattr(self, "_button_columns", 0):
            return
        while self._button_grid.count():
            self._button_grid.takeAt(0)
        for idx, btn in enumerate(self._action_buttons):
            r, c = divmod(idx, columns)
            self._button_grid.addWidget(btn, r, c)
        self._button_columns = columns

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cols = 7 if self.width() >= 1200 else 4 if self.width() >= 850 else 3 if self.width() >= 640 else 2
        self._layout_action_buttons(cols)

    # ------------------------------------------------------------ cursos
    def reload_courses(self, selected=""):
        def done(courses):
            current = selected or self.course.currentText()
            self.course.clear(); self.course.addItems(list(courses))
            if current:
                self.course.setCurrentText(current)
        self._course_task(self.service.active_courses, done)

    def _course_task(self, operation, completed):
        worker = OperationWorker(operation)
        self._course_tasks.add(worker)
        self._update_buttons()

        def finish(value, failed=False):
            self._course_tasks.discard(worker)
            if self._closing_for_session:
                return
            self._update_buttons()
            if failed:
                plain_notice(self, "Importação", value)
            else:
                completed(value)
        connect_worker(worker.signals.completed, self, finish)
        connect_worker(worker.signals.failed, self, lambda detail: finish(detail, True))
        self.pool.start(worker)

    def create_course(self):
        dialog = QDialog(self); dialog.setWindowTitle("Criar curso"); form = QFormLayout(dialog)
        name = QLineEdit(); name.setAccessibleName("Nome do curso"); form.addRow("Nome:", name)
        save = QPushButton("Criar"); form.addRow(save); save.clicked.connect(dialog.accept)
        if dialog.exec() and name.text().strip():
            course_name = name.text()
            self._course_task(lambda: self.service.add_course(course_name), lambda created: self.reload_courses(created))

    def apply_course(self, selected_only):
        course = self.course.currentText().strip()
        if not course:
            return QMessageBox.information(self, "Curso", "Escolha ou crie um curso.")
        indexes = self._selected_indexes() if selected_only else range(len(self.rows))
        if selected_only and not indexes:
            return QMessageBox.information(self, "Curso", "Selecione documentos na lista (ou use \"Selecionar pasta\").")
        for index in indexes:
            if self.rows[index]["status"] in {"", ERRO, CANCELADO}:
                self.rows[index]["course"] = course
        self.refresh_table()

    def apply_suggestions(self):
        catalog = getattr(self.service, "course_catalog", None)
        if catalog is None:
            return
        try:
            rows = catalog.list()
        except (OSError, ValueError):
            return
        for row in self.rows:
            match = catalog.resolve(row["group"], rows) if row["group"] else None
            if match and match.get("active", True) and not row["course"]:
                row["course"] = match["nome"]
        self.refresh_table()

    # ------------------------------------------------------- seleção
    def _add_paths(self, paths):
        known = {str(row["source"]).casefold() for row in self.rows}
        added = 0
        for source, group in collect_documents(paths, self.subfolders.isChecked()):
            if str(source).casefold() in known:
                continue
            known.add(str(source).casefold())
            self.rows.append({"source": Path(source), "group": group, "course": "", "status": "", "message": "", "tcc_id": ""})
            added += 1
        self.refresh_table()
        self.status.setText(f"{len(self.rows)} documento(s) na lista." + ("" if added else " Nenhum documento novo foi adicionado."))

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Selecionar documentos", "", "Documentos (*.pdf *.docx *.doc)")
        if files:
            self._add_paths(files)

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Selecionar pasta com documentos")
        if folder:
            self._add_paths([folder])

    def _load_entry(self, files):
        from src.services.entry_sync_service import get_entry_course
        for source in files:
            try:
                group = get_entry_course(self.entry_service.entry_root, source)
            except ValueError:
                continue
            self.rows.append({"source": Path(source), "group": "" if group == "SemCurso" else group, "course": "", "status": "", "message": "", "tcc_id": ""})
        self.refresh_table()
        self.status.setText(f"{len(self.rows)} documento(s) na Entrada. Escolha o curso de cada pasta." if self.rows else "A pasta Entrada está vazia.")

    def dragEnterEvent(self, event):
        if not self.entry_mode and event.mimeData().hasUrls() and not self.running:
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths and not self.running:
            self._add_paths(paths)
            event.acceptProposedAction()

    def _selected_indexes(self):
        return sorted({index.row() for index in self.table.selectionModel().selectedRows()}
                      if self.table.selectionModel() else set())

    def remove_selected(self):
        self._journal_id = None
        selected = set(self._selected_indexes())
        self.rows = [row for index, row in enumerate(self.rows) if index not in selected]
        self.refresh_table()

    def clear_rows(self):
        self._journal_id = None
        self.rows = []
        self.refresh_table()

    def select_group(self, _index=None):
        group = self.group.currentData()
        self.table.clearSelection()
        model = self.table.selectionModel()
        for index, row in enumerate(self.rows):
            if group is not None and row["group"] == group:
                model.select(self.table.model().index(index, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)

    def _apply_table_row(self, index):
        row = self.rows[index]
        values = (
            row["source"].name,
            row["group"] or "—",
            row["course"] or ("(curso do lote)" if not self.entry_mode else "(escolher)"),
            STATUS_LABELS.get(row["status"], "Aguardando"),
            row["message"],
        )
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(plain_tooltip(str(row["source"]) if column == 0 else value))
            if row["status"] in COLORS:
                item.setBackground(QBrush(QColor(COLORS[row["status"]])))
            self.table.setItem(index, column, item)
        hide = self.failures_button.isChecked() and row["status"] not in {ERRO, INVALIDO, CANCELADO}
        self.table.setRowHidden(index, hide)

    def _update_table_row(self, index):
        if 0 <= index < self.table.rowCount():
            self._apply_table_row(index)
        self._update_counters()
        self._update_buttons()

    def refresh_table(self):
        self.table.setRowCount(len(self.rows))
        for index in range(len(self.rows)):
            self._apply_table_row(index)
        groups = sorted({row["group"] for row in self.rows}, key=str.casefold)
        current = self.group.currentData()
        self.group.blockSignals(True); self.group.clear(); self.group.addItem("—", None)
        for group in groups:
            count = sum(row["group"] == group for row in self.rows)
            self.group.addItem(f"{group or '(arquivos avulsos / raiz)'} — {count} documento(s)", group)
        if current is not None:
            self.group.setCurrentIndex(max(0, self.group.findData(current)))
        self.group.blockSignals(False)
        self._update_counters()
        self._update_buttons()

    def filter_failures(self, _checked):
        self.refresh_table()

    # ----------------------------------------------------------- execução
    @property
    def running(self):
        return self.worker is not None

    def _catalog_review_count(self):
        try:
            return sum(1 for item in self.service.list() if getattr(item, "status", "") == "REVISAO")
        except Exception:
            return 0

    def _update_buttons(self):
        busy = self.running
        for button in (self.add_files_button, self.add_folder_button, self.remove_button, self.clear_button, self.close_button):
            button.setEnabled(not busy)
        self.background_button.setEnabled(busy)
        self.start_button.setEnabled(not busy and not self._course_tasks and any(not row["status"] for row in self.rows))
        self.cancel_button.setEnabled(busy)
        self.retry_button.setEnabled(not busy and any(row["status"] in {ERRO, CANCELADO} for row in self.rows))
        self.end_batch_button.setEnabled(not busy and not self._course_tasks)
        batch_review = sum(row["status"] == REVISAO for row in self.rows)
        pending_review = max(batch_review, self._catalog_review_count())
        self.review_button.setEnabled(pending_review > 0)
        self.review_button.setText(f"Abrir fila de revisão ({pending_review})" if pending_review else "Abrir fila de revisão")

    def _counts_map(self):
        counts = dict.fromkeys(STATUS_LABELS, 0)
        for row in self.rows:
            if row["status"] in counts:
                counts[row["status"]] += 1
        processed = sum(counts.values())
        pending = max(0, len(self.rows) - processed)
        duplicates = counts[DUPLICADO] + counts[DUPLICADO_LIXEIRA] + counts[DUPLICADO_LOTE]
        return counts, processed, pending, duplicates

    def progress_snapshot(self, current_name="", current_stage=""):
        counts, processed, pending, duplicates = self._counts_map()
        total = self._batch_total or len(self.rows)
        batch_done = sum(
            bool(self.rows[index]["status"])
            for index in getattr(self, "_batch_indexes", ())
            if index < len(self.rows)
        ) if self._batch_indexes else processed
        elapsed = (time.monotonic() - self._started_at) if self._started_at else 0.0
        eta = ((elapsed / batch_done) * max(0, total - batch_done)) if batch_done >= 1 and total > batch_done else None
        percent = int(round((batch_done * 100) / total)) if total else 0
        return {
            "running": self.running,
            "position": batch_done,
            "total": total,
            "processed": processed,
            "pending": pending,
            "integrated": counts[INTEGRADO],
            "review": counts[REVISAO],
            "duplicates": duplicates,
            "invalid": counts[INVALIDO],
            "errors": counts[ERRO],
            "cancelled": counts[CANCELADO],
            "percent": percent,
            "elapsed": elapsed,
            "eta": eta,
            "current_name": current_name or self._current_name,
            "current_stage": current_stage or self._current_stage,
        }

    def _update_counters(self):
        counts, processed, pending, duplicates = self._counts_map()
        if not any(counts.values()):
            self.counters.setText(f"Selecionados: {len(self.rows)} • Pendentes: {pending}")
            return
        self.counters.setText(
            f"Selecionados: {len(self.rows)} • Processados: {processed} • Pendentes: {pending} • "
            f"Integrados automaticamente: {counts[INTEGRADO]} • Para revisão: {counts[REVISAO]} • "
            f"Duplicados: {duplicates} • Inválidos: {counts[INVALIDO]} • Falhas: {counts[ERRO]} • Cancelados: {counts[CANCELADO]}"
        )

    def _pending_indexes(self, statuses):
        return [index for index, row in enumerate(self.rows) if row["status"] in statuses]

    def start(self, _checked=False, statuses=("",)):
        indexes = self._pending_indexes(set(statuses))
        if not indexes:
            return QMessageBox.information(self, "Importação", "Não há documentos aguardando importação.")
        fallback = self.course.currentText().strip() if not self.entry_mode else ""
        missing = [index for index in indexes if not (self.rows[index]["course"] or fallback)]
        if missing:
            message = ("Escolha o curso das pastas que serão importadas (ou remova-as da lista)." if self.entry_mode else
                       "Escolha o curso do lote: ele é a única informação que precisa ser informada.")
            return QMessageBox.warning(self, "Curso", message)
        remove = self.entry_mode and self.remove_entry.isChecked()
        requests = [ImportRequest(self.rows[index]["source"], self.rows[index]["course"] or fallback, self.rows[index]["group"], remove)
                    for index in indexes]
        self._journal_id = self.journal.new_id() if self.journal else None
        self._start_worker(indexes, requests, indexes)

    def _start_worker(self, indexes, requests, reset):
        """Monta a execução do lote, com diário quando houver, e a envia ao pool."""
        self._batch_indexes = indexes
        self._batch_total = len(indexes)
        self._started_at = time.monotonic()
        self._current_name = ""
        self._current_stage = ""
        for index in reset:
            self.rows[index].update(status="", message="", tcc_id="")
        for index, request in zip(indexes, requests or ()):
            self.rows[index]["course"] = request.course
        session = self.session
        checker = self._session_checker
        entry_service = self.entry_service
        journal, batch_id = self.journal, self._journal_id
        engine = BatchImportService(self.service)

        def runner(items, progress, cancel):
            if entry_service:
                return entry_service.run_requests(session, items, progress, cancel, is_session_valid=checker)
            return engine.run(items, session, progress, cancel, is_session_valid=checker)

        def run(progress, cancel):
            if journal and batch_id:
                return journal.run(batch_id, session, runner, progress,
                                   lambda: cancel() or (checker is not None and not checker()),
                                   mode="entrada" if entry_service else "manual", requests=requests)
            return runner(requests, progress, cancel)

        self._launch(run, len(indexes))

    def _launch(self, run, total):
        # O QThreadPool pode liberar o QRunnable em C++ ao concluir; manter um
        # Event próprio evita acessar o objeto worker durante cancelamento.
        self._cancel_event = threading.Event()
        self.worker = BatchWorker(run, cancel_event=self._cancel_event)
        connect_worker(self.worker.signals.progress, self, self.on_progress)
        connect_worker(self.worker.signals.finished, self, self.on_finished)
        connect_worker(self.worker.signals.failed, self, self.on_failed)
        self.progress.setRange(0, total); self.progress.setValue(0); self.progress.setVisible(True)
        self.status.setText("Conferindo os arquivos do lote…")
        self.refresh_table()
        self.progress_updated.emit(self.progress_snapshot())
        self.pool.start(self.worker)

    def retry(self):
        indexes = self._pending_indexes({ERRO, CANCELADO})
        if self._journal_id and indexes and not self.running and all(i in self._batch_indexes for i in indexes):
            self._start_worker(self._batch_indexes, None, indexes)
        elif not self.running:
            self.start(statuses=(ERRO, CANCELADO))

    def end_batch(self):
        if self.running or self._course_tasks:
            return
        if QMessageBox.question(self, "Encerrar lote", "Encerrar este lote e manter os documentos já cadastrados?") != QMessageBox.Yes:
            return
        journal, batch_id, session = self.journal, self._journal_id, self.session

        def close():
            if self._session_checker is not None and not self._session_checker():
                raise PermissionError("A sessão administrativa foi encerrada.")
            journal.close(batch_id, session)

        def done(_):
            self.batch_closed = True
            self.accept()

        self._course_task(close, done)

    def continue_in_background(self):
        if self.running:
            self.hide()

    def cancel(self):
        if self._cancel_event is not None:
            self._cancel_event.set()
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelando… o documento atual termina em um ponto seguro.")

    def on_progress(self, position, total, stage, outcome, request):
        """Atualiza uma linha da tabela; ignora sinais de uma sessão já encerrada."""
        if self._closing_for_session or position < 1 or position > len(self._batch_indexes):
            return
        index = self._batch_indexes[position - 1]
        row = self.rows[index]
        name = Path(request.source).name
        self._current_name = name
        self._current_stage = stage
        if outcome is None:
            pct = int(round(((position - 1) * 100) / total)) if total else 0
            elapsed = _format_duration(time.monotonic() - self._started_at) if self._started_at else "0 s"
            self.status.setText(f"{position} de {total} ({pct}%): {name} — {stage}… • Decorrido: {elapsed}")
            self.progress_updated.emit(self.progress_snapshot(name, stage))
            return
        row.update(status=outcome.status, message=outcome.message, tcc_id=outcome.tcc_id)
        self.progress.setValue(position)
        self._update_table_row(index)
        snap = self.progress_snapshot(name, stage)
        eta_text = f" • Estimativa restante: ~{_format_duration(snap['eta'])}" if snap["eta"] is not None else ""
        self.status.setText(
            f"Processados {position} de {total} ({snap['percent']}%): {name} — {STATUS_LABELS[outcome.status]} • "
            f"Decorrido: {_format_duration(snap['elapsed'])}{eta_text}"
        )
        self.progress_updated.emit(snap)
        if outcome.status in {INTEGRADO, REVISAO}:
            self.item_processed.emit(outcome)
            self.catalog_changed.emit()

    def on_finished(self, summary):
        self.worker = None
        for outcome, index in zip(summary.outcomes, self._batch_indexes):
            self.rows[index].update(status=outcome.status, message=outcome.message, tcc_id=outcome.tcc_id)
        if self._closing_for_session:
            return
        self.progress.setValue(self.progress.maximum())
        self.refresh_table()
        counts = summary.counts
        self.status.setText(f"Concluído em {summary.elapsed:.1f} s: {counts[INTEGRADO]} integrado(s) automaticamente, "
                            f"{counts[REVISAO]} para revisão, {counts[DUPLICADO] + counts[DUPLICADO_LIXEIRA] + counts[DUPLICADO_LOTE]} duplicado(s), "
                            f"{counts[INVALIDO]} inválido(s), {counts[ERRO]} falha(s), {counts[CANCELADO]} cancelado(s). As origens foram preservadas"
                            + (" (exceto as cópias de Entrada conferidas e removidas)." if self.entry_mode and self.remove_entry.isChecked() else "."))
        self.progress_updated.emit(self.progress_snapshot())
        self.batch_finished.emit(summary)
        if counts[INTEGRADO] or counts[REVISAO]:
            self.catalog_changed.emit()

    def on_failed(self, detail):
        self.worker = None
        if self._journal_id:
            for index in self._batch_indexes:
                if not self.rows[index]["status"]:
                    self.rows[index].update(status=ERRO, message="Consulte ou retome o lote para conferir o estado deste documento.")
        if self._closing_for_session:
            return
        self.refresh_table()
        self.status.setText("A importação não pôde continuar.")
        self.progress_updated.emit(self.progress_snapshot())
        plain_notice(self, "Importação", detail, QMessageBox.Critical)

    def open_review(self):
        self.review_requested.emit()

    # -------------------------------------------------------- fechamento
    def force_close(self):
        """Sessão encerrada/expirada: interrompe novas gravações em ponto seguro."""
        self._closing_for_session = True
        if self._cancel_event is not None:
            self._cancel_event.set()
        self.done(QDialog.Rejected)
        self.hide()

    def accept(self):
        if not self.running and not self._course_tasks:
            super().accept()

    def reject(self):
        if not self.running and not self._course_tasks:
            super().reject()
        elif self.running and self._allow_background:
            self.hide()

    def closeEvent(self, event):
        if self.running and self._allow_background:
            event.ignore()
            self.hide()
        elif self.running or self._course_tasks:
            event.ignore()
        else:
            super().closeEvent(event)
