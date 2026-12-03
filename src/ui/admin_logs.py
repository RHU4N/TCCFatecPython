"""Histórico: visão somente leitura dos eventos JSONL (o UTC fica nos arquivos).

Leitura por período, categorias, histórico por usuário e exportação CSV de
todos os registros filtrados. O histórico nunca é editado ou apagado aqui.
"""
import csv
import json

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (QCheckBox, QDateEdit, QDialog, QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
                               QWidget)

from src.services.spreadsheet import spreadsheet_text
from src.ui.admin_table import AdminTable, ChoiceFilter, Column
from src.ui.log_presentation import TECHNICAL_CATEGORY, event_category, event_label, local_day, log_cells
from src.ui.text_safety import plain_label

EXPORT_FIELDS = ("timestampUtc", "ra", "userName", "eventType", "tccTitle", "computerName", "durationSeconds", "details")


def export_csv(path, rows):
    count = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=EXPORT_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                field: spreadsheet_text(row.get(field, row.get("tcc_title", "") if field == "tccTitle" else ""))
                for field in EXPORT_FIELDS
            })
            count += 1
    return count


def export_complete_rows(logger, start, end, predicate, show_technical):
    """Todos os eventos do período que passam nos filtros (streaming)."""
    for row in logger.iter_period(start, end):
        if not show_technical and event_category(row.get("eventType", row.get("event_type", ""))) == TECHNICAL_CATEGORY:
            continue
        if predicate(row):
            yield row


class LogsTab(QWidget):
    """Aba Histórico, com leitura paginada por cursor."""
    def __init__(self, console):
        super().__init__()
        self.console = console
        layout = QVBoxLayout(self)
        hint = QLabel("Histórico somente para consulta: nada é editado ou apagado. Horários em hora local (os arquivos guardam UTC). "
                      "Escolha o período: só os arquivos desse intervalo são lidos, inclusive registros antigos.")
        hint.setWordWrap(True)
        hint.setObjectName("sectionHint")
        layout.addWidget(hint)

        period = QHBoxLayout()
        today = QDate.currentDate()
        self.start_date, self.end_date = QDateEdit(today.addDays(-30)), QDateEdit(today)
        for caption, widget in (("De:", self.start_date), ("Até:", self.end_date)):
            widget.setCalendarPopup(True)
            widget.setDisplayFormat("dd/MM/yyyy")
            widget.setAccessibleName("Período " + caption)
            period.addWidget(QLabel(caption))
            period.addWidget(widget)
        self.load_button = QPushButton("Carregar período")
        self.load_button.setProperty("variant", "primary")
        self.load_button.clicked.connect(lambda: self.reload())
        period.addWidget(self.load_button)
        self.all_period_button = QPushButton("Todo histórico")
        self.all_period_button.setToolTip("Carrega eventos desde 2000 até hoje")
        self.all_period_button.clicked.connect(self.load_full_period)
        period.addWidget(self.all_period_button)
        self.technical = QCheckBox("Eventos técnicos")
        self.technical.setToolTip("Mostra também eventos de sistema e diagnóstico")
        self.technical.toggled.connect(lambda _checked: self._apply_rows())
        period.addWidget(self.technical)
        period.addStretch()
        layout.addLayout(period)

        self.all_rows = []

        def cell(index):
            return lambda row: log_cells(row)[index]

        def event(row):
            return row.get("eventType", row.get("event_type", ""))

        self.table = AdminTable([
            Column("Data/Hora local", cell(0), sort_key=lambda row: row.get("timestampUtc", row.get("timestamp", "")), width=140),
            Column("Usuário", cell(1), width=180),
            Column("Ação", cell(2), width=220),
            Column("Categoria", lambda row: event_category(event(row)), width=100),
            Column("Documento", cell(3), width=-1),
            Column("Computador", cell(4), width=120),
            Column("Duração", cell(5), width=70),
        ], key=id, text=lambda row: " ".join(str(value) for value in (
            row.get("userId"), row.get("ra"), row.get("userName"), row.get("tccTitle"),
            event_label(event(row)), row.get("computerName"), row.get("details"),
        ) if value),
            filters=[
                ChoiceFilter("categoria", "Categoria", lambda row: event_category(event(row))),
                ChoiceFilter("acao", "Ação", lambda row: event_label(event(row))),
                ChoiceFilter("computador", "Computador", lambda row: row.get("computerName", "")),
                ChoiceFilter("usuario", "Usuário", lambda row: log_cells(row)[1]),
            ],
            empty_text="Nenhum evento registrado.",
            search_placeholder="Pesquisar usuário, RA, documento, ação ou computador",
            page_size=100,
        )
        self.table.activated.connect(self.details)
        layout.addWidget(self.table, 1)

        actions = QHBoxLayout()
        for label, callback in (
            ("Atualizar", self.reload),
            ("Detalhes técnicos", lambda: self.details(self.table.selected())),
            ("Exportar CSV — todos os resultados do filtro", self.export),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        self.older_button = QPushButton("Ver eventos anteriores")
        self.older_button.setToolTip("O período tem mais eventos do que a tela exibe: carrega os anteriores aos mostrados.")
        self.older_button.clicked.connect(self.show_older)
        self.older_button.setVisible(False)
        actions.addWidget(self.older_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.status = plain_label()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.reload()

    def load_full_period(self):
        self.start_date.setDate(QDate(2000, 1, 1))
        self.end_date.setDate(QDate.currentDate())
        self.reload()

    def reload(self, *_args, keep_cursor=False):
        start, end = self.start_date.date().toPython(), self.end_date.date().toPython()
        if start > end:
            start, end = end, start
        self.load_button.setEnabled(False)
        self.all_period_button.setEnabled(False)
        self.status.setText("Carregando histórico do período…")
        if not keep_cursor:
            self.cursor = None
        cursor = self.cursor
        reader = getattr(self.console.logger, "read_period", None)
        if reader is None:
            operation = lambda: (self.console.logger.read(limit=5000)[::-1], False)
        elif cursor is None:
            operation = lambda: reader(start, end)
        else:
            operation = lambda: reader(start, end, before=cursor)
        self.period = (start, end)
        self.console.task(operation, self._loaded, failed=self._failed)

    def _loaded(self, result):
        rows, truncated = result
        self.truncated = bool(truncated)
        self.older_button.setVisible(self.truncated)
        self.load_button.setEnabled(True)
        self.all_period_button.setEnabled(True)
        self.all_rows = list(rows)
        self._apply_rows()
        start, end = self.period
        total = getattr(self.console.logger, "last_period_matches", len(self.all_rows))
        note = (f" O período tem {total:,} eventos; a tela mostra os 200.000 mais recentes. Use 'Ver eventos anteriores' "
                "ou exporte o CSV, que inclui todos os eventos do filtro.").replace(",", ".") if truncated else ""
        self.status.setText(f"{len(self.all_rows):,} eventos de {start:%d/%m/%Y} a {end:%d/%m/%Y}.".replace(",", ".") + note)

    def _failed(self, detail):
        self.load_button.setEnabled(True)
        self.all_period_button.setEnabled(True)
        self.status.setText(f"Não foi possível ler o histórico: {detail}")

    def _apply_rows(self):
        show_technical = self.technical.isChecked()
        rows = [row for row in self.all_rows
                if show_technical or event_category(row.get("eventType", row.get("event_type", ""))) != TECHNICAL_CATEGORY]
        self.table.set_records(rows, keep_page=True)

    def show_user(self, user):
        """Carrega também períodos anteriores ao vir da aba Usuários."""
        self.table.clear_filters()
        self.table.search.setText(user.ra or user.email_institucional or user.nome or user.id)
        self.table.apply()
        created = str(getattr(user, "created_at", "") or "")[:10]
        parsed = QDate.fromString(created, "yyyy-MM-dd") if created else QDate()
        target_start = parsed if parsed.isValid() else QDate(2020, 1, 1)
        if target_start < self.start_date.date():
            self.start_date.setDate(target_start)
        self.end_date.setDate(QDate.currentDate())
        self.reload()

    def details(self, row):
        if not row:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Registro técnico • UTC original")
        dialog.resize(600, 420)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit(json.dumps(row, ensure_ascii=False, indent=2))
        text.setReadOnly(True)
        layout.addWidget(text)
        close = QPushButton("Fechar")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec()

    def show_older(self):
        """Carrega anteriores inclusive quando dois eventos têm o mesmo horário."""
        if not self.all_rows:
            return
        key = getattr(self.console.logger, "last_period_cursor", None)
        if key is not None:
            self.cursor = key
            self.reload(keep_cursor=True)
            return
        from datetime import datetime as _dt
        try:
            stamp = str(self.all_rows[-1].get("timestampUtc", self.all_rows[-1].get("timestamp", "")))
            self.cursor = _dt.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return
        self.reload(keep_cursor=True)

    def _export_complete(self):
        """Período maior que a tela: relê os arquivos em streaming e exporta
        TODOS os eventos que passam nos filtros atuais."""
        start, end = self.period
        predicate = self.table.snapshot_predicate()
        show_technical = self.technical.isChecked()
        path, _ = QFileDialog.getSaveFileName(self, "Exportar histórico", "historico.csv", "CSV (*.csv)")
        if not path:
            return
        self.status.setText(f"Exportando todos os eventos de {start:%d/%m/%Y} a {end:%d/%m/%Y} que correspondem aos filtros…")
        logger = self.console.logger
        self.console.task(
            lambda: export_csv(path, export_complete_rows(logger, start, end, predicate, show_technical)),
            lambda count: self.status.setText(f"{count:,} eventos exportados para {path} (período completo, todas as páginas).".replace(",", ".")),
            failed=lambda detail: self.status.setText(f"Não foi possível exportar: {detail}"),
        )

    def export(self):
        if getattr(self, "truncated", False) and hasattr(self.console.logger, "iter_period"):
            return self._export_complete()
        rows = list(self.table.filtered)
        if not rows:
            self.status.setText("Nada para exportar com os filtros atuais.")
            return
        start, end = getattr(self, "period", (None, None))
        scope = f"período {start:%d/%m/%Y}–{end:%d/%m/%Y}, " if start else ""
        self.status.setText(f"Exportação: {scope}{len(rows):,} eventos que correspondem aos filtros (todas as páginas).".replace(",", "."))
        path, _ = QFileDialog.getSaveFileName(self, "Exportar histórico", "historico.csv", "CSV (*.csv)")
        if not path:
            return
        self.status.setText(f"Exportando {len(rows):,} eventos…".replace(",", "."))
        self.console.task(
            lambda: export_csv(path, rows),
            lambda count: self.status.setText(f"{count:,} eventos exportados para {path}.".replace(",", ".")),
            failed=lambda detail: self.status.setText(f"Não foi possível exportar: {detail}"),
        )
