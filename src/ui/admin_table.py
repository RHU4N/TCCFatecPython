"""Tabela administrativa reutilizável: pesquisa, filtros, ordenação e paginação.

Os registros ficam em memória; só a página visível (25/50/100 linhas) vai ao
QAbstractTableModel, e digitar na pesquisa não recria milhares de widgets. A
seleção usa o ID estável do registro e nunca a linha visual: ordenar ou filtrar
não faz o ADMIN editar o registro errado.
"""
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QAbstractTableModel, QDate, QModelIndex, Qt, QTimer, Signal
from src.ui.combo import ComboBox, SearchableComboBox
from src.ui.text_safety import plain_tooltip
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDateEdit, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy, QTableView, QVBoxLayout, QWidget)

from src.services.library_paths import normalize_text

PAGE_SIZES = (25, 50, 100)


@dataclass
class Column:
    """Coluna: texto exibido e, se necessário, chave de ordenação própria."""
    header: str
    value: Callable
    sort_key: Callable = None
    width: int = 0  # 0 = ajustável; -1 = ocupa o espaço


@dataclass
class ChoiceFilter:
    """Filtro de escolha; um registro pode ter vários valores."""
    key: str
    label: str
    value: Callable                      # registro -> texto (ou lista de textos)
    options: Callable = None             # registros -> lista de textos; padrão: valores distintos


@dataclass
class DateFilter:
    """Filtro por intervalo de datas."""
    key: str
    label: str
    value: Callable                      # registro -> "AAAA-MM-DD" ou ""


@dataclass
class FlagFilter:
    """Filtro sim/não."""
    key: str
    label: str
    predicate: Callable                  # registro -> bool


class PageModel(QAbstractTableModel):
    """Modelo Qt somente da página visível."""
    def __init__(self, columns, parent=None):
        super().__init__(parent)
        self.columns, self.rows = columns, []

    def set_rows(self, rows):
        self.beginResetModel(); self.rows = list(rows); self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            value = self.columns[index.column()].value(self.rows[index.row()])
            text = "" if value is None else str(value)
            return plain_tooltip(text) if role == Qt.ToolTipRole else text
        return None

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.columns[section].header
        return None


class AdminTable(QWidget):
    """Tabela completa, com barra de pesquisa, filtros e paginação."""
    selectionChanged = Signal()
    activated = Signal(object)

    def __init__(self, columns, *, key=lambda record: record.id, text=lambda record: "", filters=(),
                 empty_text="Nenhum registro encontrado.", search_placeholder="Pesquisar", page_size=50, parent=None):
        super().__init__(parent)
        self.columns, self.key, self.text_of, self.filter_specs = list(columns), key, text, list(filters)
        self.records, self.filtered, self.page, self.page_size = [], [], 0, page_size
        self.sort_column, self.sort_order = None, Qt.AscendingOrder
        self._text_cache = {}
        self.empty_text = empty_text
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(6)

        top = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText(search_placeholder); self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName(search_placeholder)
        self.filter_toggle = QPushButton("Filtros"); self.filter_toggle.setCheckable(True)
        self.filter_toggle.setVisible(bool(self.filter_specs)); self.filter_toggle.setAccessibleName("Mostrar ou recolher filtros")
        self.clear_button = QPushButton("Limpar filtros"); self.clear_button.setProperty("variant", "quiet")
        top.addWidget(self.search, 1); top.addWidget(self.filter_toggle); top.addWidget(self.clear_button)
        root.addLayout(top)

        self.filter_panel = QFrame(); self.filter_panel.setObjectName("filterPanel")
        self.filter_grid = QGridLayout(self.filter_panel); self.filter_grid.setContentsMargins(0, 0, 0, 0)
        self.filter_widgets = {}
        for spec in self.filter_specs:
            if isinstance(spec, ChoiceFilter):
                widget = ComboBox() if spec.options else SearchableComboBox()
                widget.setAccessibleName("Filtro " + spec.label); widget.addItem("Todos", ""); widget.currentIndexChanged.connect(self._schedule)
            elif isinstance(spec, DateFilter):
                start, end = QDateEdit(), QDateEdit()
                for edit in (start, end):
                    edit.setCalendarPopup(True); edit.setDisplayFormat("dd/MM/yyyy"); edit.setDate(QDate.currentDate())
                    edit.dateChanged.connect(self._schedule)
                enabled = QCheckBox("Período"); enabled.toggled.connect(self._schedule)
                widget = (enabled, start, end)
            else:
                widget = QCheckBox(spec.label); widget.toggled.connect(self._schedule)
            self.filter_widgets[spec.key] = widget
        # Legendas e células compostas são criadas uma vez e só reposicionadas por
        # _layout_filters (recriá-las deixava rótulos sobrepostos).
        self.filter_cells = {}
        for spec in self.filter_specs:
            widget = self.filter_widgets[spec.key]
            if isinstance(spec, DateFilter):
                cell = QWidget(self.filter_panel); line = QHBoxLayout(cell); line.setContentsMargins(0, 0, 0, 0)
                enabled, start, end = widget
                line.addWidget(enabled); line.addWidget(start); line.addWidget(QLabel("até")); line.addWidget(end)
            else:
                cell = widget
            caption = QLabel(spec.label if not isinstance(spec, FlagFilter) else "", self.filter_panel); caption.setObjectName("fieldCaption")
            self.filter_cells[spec.key] = (caption, cell)
        # Painel rolável de altura limitada: em telas pequenas (1024x768 a 150%) os filtros
        # abertos não espremem a tabela nem se sobrepõem.
        self.filter_scroll = QScrollArea(); self.filter_scroll.setWidgetResizable(True); self.filter_scroll.setFrameShape(QFrame.NoFrame)
        self.filter_scroll.setWidget(self.filter_panel); self.filter_scroll.setVisible(False)
        self.filter_toggle.toggled.connect(self._toggle_filters)
        root.addWidget(self.filter_scroll)
        self._filter_columns = 0

        self.model = PageModel(self.columns, self)
        self.view = QTableView(); self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows); self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.setEditTriggers(QAbstractItemView.NoEditTriggers); self.view.setAlternatingRowColors(True)
        self.view.verticalHeader().hide(); self.view.setWordWrap(False)
        self.view.setSortingEnabled(False)
        header = self.view.horizontalHeader(); header.setSectionsClickable(True); header.setSortIndicatorShown(True)
        header.sectionClicked.connect(self._sort_by)
        for index, column in enumerate(self.columns):
            header.setSectionResizeMode(index, QHeaderView.Stretch if column.width == -1 else QHeaderView.Interactive)
            if column.width > 0:
                self.view.setColumnWidth(index, column.width)
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.view.selectionModel().selectionChanged.connect(lambda *_args: self.selectionChanged.emit())
        self.view.doubleClicked.connect(lambda index: self.activated.emit(self.model.rows[index.row()]) if index.isValid() else None)
        root.addWidget(self.view, 1)

        self.empty = QLabel(empty_text); self.empty.setObjectName("sectionHint"); self.empty.setAlignment(Qt.AlignCenter); self.empty.hide()
        root.addWidget(self.empty)

        pager = QHBoxLayout()
        self.count_label = QLabel(); self.count_label.setObjectName("resultCount")
        self.page_size_box = ComboBox()
        for size in PAGE_SIZES:
            self.page_size_box.addItem(f"{size} por página", size)
        self.page_size_box.setCurrentIndex(max(0, self.page_size_box.findData(page_size)))
        self.page_size_box.currentIndexChanged.connect(self._page_size_changed)
        self.previous_button, self.next_button = QPushButton("‹ Anterior"), QPushButton("Próxima ›")
        self.previous_button.clicked.connect(lambda: self._go(-1)); self.next_button.clicked.connect(lambda: self._go(1))
        pager.addWidget(self.count_label, 1); pager.addWidget(self.page_size_box); pager.addWidget(self.previous_button); pager.addWidget(self.next_button)
        root.addLayout(pager)

        self.debounce = QTimer(self); self.debounce.setSingleShot(True); self.debounce.setInterval(250)
        self.debounce.timeout.connect(self.apply)
        self.search.textChanged.connect(self._schedule)
        self.clear_button.clicked.connect(self.clear_filters)
        self._layout_filters(3)

    # --------------------------------------------------------------- layout
    def _toggle_filters(self, expanded):
        self.filter_scroll.setVisible(expanded)
        self._fit_filter_height()

    def _fit_filter_height(self):
        wanted = self.filter_panel.sizeHint().height() + 4
        limit = max(90, int((self.height() or 400) * .38))
        self.filter_scroll.setFixedHeight(min(wanted, limit))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_filters(4 if self.width() >= 1100 else 3 if self.width() >= 760 else 2)
        if self.filter_scroll.isVisible():
            self._fit_filter_height()

    def _layout_filters(self, columns):
        if columns == self._filter_columns or not self.filter_specs:
            return
        while self.filter_grid.count():
            self.filter_grid.takeAt(0)
        for index, spec in enumerate(self.filter_specs):
            row, column = divmod(index, columns)
            caption, cell = self.filter_cells[spec.key]
            self.filter_grid.addWidget(caption, row * 2, column); self.filter_grid.addWidget(cell, row * 2 + 1, column)
        self._filter_columns = columns

    # ----------------------------------------------------------------- data
    def set_records(self, records, keep_page=False):
        selected = self.selected_key()
        self.records = list(records)
        self._text_cache = {}
        for spec in self.filter_specs:
            if isinstance(spec, ChoiceFilter):
                box = self.filter_widgets[spec.key]; current = box.currentData()
                values = spec.options(self.records) if spec.options else sorted(
                    {value for record in self.records for value in _as_list(spec.value(record)) if value}, key=normalize_text)
                box.blockSignals(True); box.clear(); box.addItem("Todos", "")
                for value in values:
                    box.addItem(str(value), value)
                box.setCurrentIndex(max(0, box.findData(current))); box.blockSignals(False)
        self.apply(keep_page=keep_page, reselect=selected)

    def _schedule(self, *_args):
        self.debounce.start()

    def _searchable(self, record):
        key = self.key(record)
        text = self._text_cache.get(key)
        if text is None:
            text = self._text_cache[key] = normalize_text(self.text_of(record))
        return text

    def _passes(self, record, query):
        if query and query not in self._searchable(record):
            return False
        for spec in self.filter_specs:
            widget = self.filter_widgets[spec.key]
            if isinstance(spec, ChoiceFilter):
                wanted = widget.currentData()
                if wanted and wanted not in _as_list(spec.value(record)):
                    return False
            elif isinstance(spec, DateFilter):
                enabled, start, end = widget
                if enabled.isChecked():
                    day = str(spec.value(record) or "")
                    if not day or not start.date().toString("yyyy-MM-dd") <= day <= end.date().toString("yyyy-MM-dd"):
                        return False
            elif widget.isChecked() and not spec.predicate(record):
                return False
        return True

    def snapshot_predicate(self):
        """Filtros atuais como função pura (sem widgets), segura em outra thread."""
        query = normalize_text(self.search.text())
        checks = []
        for spec in self.filter_specs:
            widget = self.filter_widgets[spec.key]
            if isinstance(spec, ChoiceFilter):
                wanted = widget.currentData()
                if wanted:
                    checks.append(lambda record, spec=spec, wanted=wanted: wanted in _as_list(spec.value(record)))
            elif isinstance(spec, DateFilter):
                enabled, start, end = widget
                if enabled.isChecked():
                    low, high = start.date().toString("yyyy-MM-dd"), end.date().toString("yyyy-MM-dd")
                    checks.append(lambda record, spec=spec, low=low, high=high:
                                  bool(spec.value(record)) and low <= str(spec.value(record)) <= high)
            elif widget.isChecked():
                checks.append(spec.predicate)
        text_of = self.text_of

        def predicate(record):
            if query and query not in normalize_text(text_of(record)):
                return False
            return all(check(record) for check in checks)
        return predicate

    def apply(self, keep_page=False, reselect=None):
        reselect = reselect if reselect is not None else self.selected_key()
        query = normalize_text(self.search.text())
        self.filtered = [record for record in self.records if self._passes(record, query)]
        if self.sort_column is not None:
            column = self.columns[self.sort_column]
            key = column.sort_key or (lambda record: normalize_text(str(column.value(record) or "")))
            self.filtered.sort(key=key, reverse=self.sort_order == Qt.DescendingOrder)
        if not keep_page:
            self.page = 0
        self.page = min(self.page, max(0, (len(self.filtered) - 1) // self.page_size))
        self._show_page(reselect)

    def _show_page(self, reselect=None):
        start = self.page * self.page_size
        rows = self.filtered[start:start + self.page_size]
        self.model.set_rows(rows)
        total = len(self.filtered)
        if total:
            self.count_label.setText(f"Exibindo {start + 1:,}–{start + len(rows):,} de {total:,} registros".replace(",", "."))
        else:
            self.count_label.setText("0 registros" + (f" (de {len(self.records):,} no total)".replace(",", ".") if self.records else ""))
        self.empty.setVisible(total == 0)
        self.empty.setText(self.empty_text if not self.records else "Nenhum registro corresponde à pesquisa ou aos filtros. Use Limpar filtros.")
        self.previous_button.setEnabled(self.page > 0)
        self.next_button.setEnabled(start + len(rows) < total)
        if reselect is not None:
            self.select_key(reselect)

    def _go(self, delta):
        self.page = max(0, self.page + delta)
        self._show_page()

    def _page_size_changed(self, _index):
        self.page_size = self.page_size_box.currentData() or 50
        self.page = 0
        self._show_page()

    def _sort_by(self, column):
        if self.sort_column == column:
            self.sort_order = Qt.DescendingOrder if self.sort_order == Qt.AscendingOrder else Qt.AscendingOrder
        else:
            self.sort_column, self.sort_order = column, Qt.AscendingOrder
        self.view.horizontalHeader().setSortIndicator(column, self.sort_order)
        self.apply(keep_page=False)

    def clear_filters(self):
        self.search.blockSignals(True); self.search.clear(); self.search.blockSignals(False)
        for spec in self.filter_specs:
            widget = self.filter_widgets[spec.key]
            if isinstance(spec, ChoiceFilter):
                widget.blockSignals(True); widget.setCurrentIndex(0); widget.blockSignals(False)
            elif isinstance(spec, DateFilter):
                widget[0].blockSignals(True); widget[0].setChecked(False); widget[0].blockSignals(False)
            else:
                widget.blockSignals(True); widget.setChecked(False); widget.blockSignals(False)
        self.apply()

    def set_choice(self, key, value):
        box = self.filter_widgets[key]
        index = box.findData(value)
        if index < 0:
            box.addItem(str(value), value); index = box.findData(value)
        box.setCurrentIndex(index)
        self.apply()

    # ------------------------------------------------------------ selection
    def selected(self):
        indexes = self.view.selectionModel().selectedRows()
        return self.model.rows[indexes[0].row()] if indexes else None

    def selected_key(self):
        record = self.selected()
        return self.key(record) if record is not None else None

    def select_key(self, key):
        for row, record in enumerate(self.model.rows):
            if self.key(record) == key:
                self.view.selectRow(row)
                return True
        return False

    def visible_records(self):
        return list(self.model.rows)


def _as_list(value):
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value]
    return [str(value)] if value not in (None, "") else []
