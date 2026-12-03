"""Lixeira: pesquisa, filtros, ordenação, paginação, diagnóstico e restauração.

O aplicativo nunca apaga itens da Lixeira e não oferece "esvaziar": a remoção
física é uma tarefa manual, fora do programa, do responsável autorizado. O
relatório de itens antigos serve apenas para essa avaliação manual.
"""
import csv
from PySide6.QtCore import Qt
from datetime import datetime, timezone

from PySide6.QtWidgets import (QDialog, QFileDialog, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget, QAbstractItemView, QHeaderView)

from src.storage.local_storage import RestoreConflict
from src.ui.admin_common import STATUS_LABELS, format_moment, iso_day
from src.ui.admin_table import AdminTable, ChoiceFilter, Column, DateFilter, FlagFilter
from src.services.spreadsheet import spreadsheet_text
from src.ui.text_safety import plain_notice, plain_question

INTEGRITY_LABELS = {"integro": "Íntegro", "incompleto": "Incompleto", "ilegivel": "Ilegível"}
OPERATION_LABELS = {"nao_iniciada": "Não iniciada (nada foi movido)", "movida": "Movida, sem conclusão", "manual": "Exige verificação manual",
                    "ilegivel": "Registro ilegível"}


def _owner(row):
    owner = row.get("responsavel") or {}
    return f"{owner.get('nome', '')} {owner.get('ra', '')}".strip() or "—"


def days_in_trash(row, now=None):
    moment = str(row.get("removido_em_utc") or "")
    if not moment:
        return None
    try:
        removed = datetime.fromisoformat(moment.replace("Z", "+00:00"))
    except ValueError:
        return None
    if removed.tzinfo is None:
        removed = removed.replace(tzinfo=timezone.utc)
    return max(0, ((now or datetime.now(timezone.utc)) - removed).days)


def _authors(row):
    authors = row.get("autores") or []
    return "; ".join(authors) if isinstance(authors, list) else str(authors)


def _integrity(row):
    label = INTEGRITY_LABELS.get(row.get("integridade"), "—")
    return label + (" • recuperação pendente" if row.get("recuperacao_pendente") else "")


def export_old_items(path, rows, minimum_days):
    """Relatório CSV de itens antigos para avaliação MANUAL (nada é excluído)."""
    # Data de remoção desconhecida (registro ausente/reconstruído) não é tratada como "antiga".
    selected = [row for row in rows if days_in_trash(row) is not None and days_in_trash(row) >= minimum_days]
    fields = ("trash_id", "titulo", "curso", "removido_em_utc", "dias_na_lixeira", "responsavel", "computador", "motivo", "sha256", "integridade")
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter=";")
        writer.writeheader()
        for row in selected:
            values = (row.get("trash_id", ""), row.get("titulo", ""), row.get("curso", ""),
                      row.get("removido_em_utc", ""), days_in_trash(row), _owner(row),
                      row.get("computador", ""), row.get("motivo", ""), row.get("sha256", ""),
                      INTEGRITY_LABELS.get(row.get("integridade"), ""))
            writer.writerow({field: spreadsheet_text(value) for field, value in zip(fields, values)})
    return len(selected)


class OperationsDialog(QDialog):
    """Operações interrompidas (diário em Dados/operacoes)."""

    def __init__(self, console, rows, parent=None):
        super().__init__(parent)
        self.console = console
        self.setWindowTitle("Operações interrompidas • Lixeira")
        layout = QVBoxLayout(self)
        hint = QLabel("Envios para a Lixeira ou restaurações que não terminaram (queda de rede, energia ou travamento). "
                      "Casos seguros são concluídos ou descartados automaticamente; os demais exigem verificação manual — nada é apagado.")
        hint.setWordWrap(True); hint.setObjectName("sectionHint"); layout.addWidget(hint)
        self.table = QTableWidget(len(rows), 5); self.table.setHorizontalHeaderLabels(["Operação", "ID", "Início", "Situação", "Diagnóstico"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers); self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        for index, row in enumerate(rows):
            values = (row.get("operacao", "—"), row.get("id", row.get("arquivo", "")), format_moment(row.get("iniciado_em")),
                      OPERATION_LABELS.get(row.get("situacao"), row.get("situacao", "")), row.get("diagnostico", ""))
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(str(value)))
        layout.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        recover = QPushButton("Concluir casos seguros"); recover.setProperty("variant", "primary"); recover.clicked.connect(self.recover)
        close = QPushButton("Fechar"); close.clicked.connect(self.accept)
        buttons.addWidget(recover); buttons.addStretch(); buttons.addWidget(close); layout.addLayout(buttons)
        self.resize(820, 360)

    def recover(self):
        def done(results):
            finished = sum(item.get("resultado") in {"concluida", "descartada"} for item in results)
            manual = sum(item.get("resultado") == "manual" for item in results)
            self.console.notify(f"{finished} operação(ões) resolvida(s); {manual} exige(m) verificação manual.")
            self.console.reload_trash(); self.console.reload_catalog(); self.accept()
        self.console.task(lambda: self.console.service.recover_trash_operations(self.console.logger.session), done)


class TrashTab(QWidget):
    def __init__(self, console):
        super().__init__()
        self.console = console
        layout = QVBoxLayout(self)
        hint = QLabel("Trabalhos enviados para a Lixeira ficam fora do acervo e invisíveis aos alunos. O aplicativo não apaga documentos: "
                      "a remoção física é feita manualmente, fora do programa, pelo responsável autorizado.")
        hint.setWordWrap(True); hint.setObjectName("sectionHint"); layout.addWidget(hint)
        self.table = AdminTable([
            Column("Título", lambda row: row.get("titulo") or "Sem título", width=-1),
            Column("Autores", _authors, width=170),
            Column("Curso", lambda row: row.get("curso", ""), width=140),
            Column("Formato", lambda row: row.get("formato", "—"), width=70),
            Column("Removido em", lambda row: format_moment(row.get("removido_em_utc")) or "Desconhecido", sort_key=lambda row: row.get("removido_em_utc", ""), width=130),
            Column("Dias", lambda row: "—" if days_in_trash(row) is None else str(days_in_trash(row)), sort_key=lambda row: days_in_trash(row) or -1, width=55),
            Column("Responsável", _owner, width=150),
            Column("Computador", lambda row: row.get("computador") or "—", width=110),
            Column("Motivo", lambda row: row.get("motivo", ""), width=160),
            Column("Situação anterior", lambda row: STATUS_LABELS.get(row.get("status_original"), row.get("status_original") or "—"), width=110),
            Column("Integridade", _integrity, width=150),
        ], key=lambda row: row["trash_id"], text=lambda row: " ".join((str(row.get("titulo", "")), _authors(row), str(row.get("curso", "")), _owner(row), str(row.get("motivo", "")))),
            filters=[ChoiceFilter("curso", "Curso", lambda row: row.get("curso", "")), ChoiceFilter("responsavel", "Responsável", _owner),
                     ChoiceFilter("integridade", "Integridade", lambda row: INTEGRITY_LABELS.get(row.get("integridade"), "—")),
                     FlagFilter("pendente", "Recuperação pendente", lambda row: bool(row.get("recuperacao_pendente"))),
                     DateFilter("periodo", "Removido em", lambda row: iso_day(row.get("removido_em_utc")))],
            empty_text="A Lixeira está vazia.", search_placeholder="Pesquisar título, autores, curso, responsável ou motivo")
        self.table.activated.connect(self.details)
        layout.addWidget(self.table, 1)
        actions = QGridLayout()  # duas linhas: seis botões não cabem em telas estreitas
        restore = QPushButton("Restaurar"); restore.setProperty("variant", "primary"); restore.clicked.connect(self.restore)
        details = QPushButton("Detalhes"); details.clicked.connect(lambda: self.details(self.table.selected()))
        rebuild = QPushButton("Reconstruir registro"); rebuild.setToolTip("Recria deletion_info.json ausente só com dados comprovados")
        rebuild.clicked.connect(self.rebuild)
        operations = QPushButton("Operações interrompidas"); operations.clicked.connect(self.operations)
        report = QPushButton("Relatório de itens antigos"); report.setToolTip("Exporta CSV para avaliação manual; nada é excluído")
        report.clicked.connect(self.report)
        refresh = QPushButton("Atualizar"); refresh.clicked.connect(self.reload)
        for index, button in enumerate((restore, details, refresh, rebuild, operations, report)):
            actions.addWidget(button, *divmod(index, 3))
        actions.setColumnStretch(3, 1); layout.addLayout(actions)
        self.reload()

    def reload(self, *_args):
        self.console.task(lambda: self.console.service.list_trash(self.console.logger.session), lambda rows: self.table.set_records(rows, keep_page=True))

    def details(self, row):
        if not row:
            return QMessageBox.information(self, "Lixeira", "Selecione um item da Lixeira.")
        days = days_in_trash(row)
        lines = [f"Título: {row.get('titulo') or 'Sem título'}", f"Autores: {_authors(row) or '—'}", f"Curso: {row.get('curso') or '—'}",
                 f"Formato: {row.get('formato') or '—'}", f"Situação anterior: {row.get('status_original') or '—'}",
                 f"Pasta original: {row.get('pasta_original') or '—'}" + (" (estimada)" if row.get("pasta_original_estimada") else ""),
                 f"SHA-256: {row.get('sha256') or '—'}", f"Removido em: {format_moment(row.get('removido_em_utc')) or 'Desconhecido'}",
                 f"Tempo na Lixeira: {'desconhecido' if days is None else f'{days} dia(s)'}",
                 f"Responsável: {_owner(row)}", f"Computador: {row.get('computador') or '—'}", f"Motivo: {row.get('motivo') or '—'}",
                 f"Integridade: {_integrity(row)}"]
        if row.get("problemas"):
            lines.append("Diagnóstico: " + "; ".join(row["problemas"]) + ".")
        if row.get("reconstruido"):
            who = row.get("reconstruido_por") or {}
            lines.append(f"Registro reconstruído em {format_moment(row.get('reconstruido_em_utc'))} por {who.get('nome') or who.get('ra') or '—'} "
                         "(data e responsável originais desconhecidos).")
        if row.get("recuperado"):
            lines.append("Envio concluído pela recuperação de operação interrompida.")
        if row.get("ilegivel"):
            lines.append("Atenção: o item não pôde ser lido. Verifique a pasta manualmente; o aplicativo não o altera.")
        plain_notice(self, "Detalhes do item", "\n".join(lines), QMessageBox.Information)

    def restore(self):
        row = self.table.selected()
        if not row:
            return QMessageBox.information(self, "Lixeira", "Selecione um item da Lixeira.")
        if row.get("integridade") == "ilegivel":
            return plain_notice(self, "Restaurar", "Este item não tem metadata.json válido. Verifique a pasta manualmente; nada será alterado.")
        if plain_question(self, "Restaurar", f'Restaurar "{row.get("titulo") or "Sem título"}" ao acervo?\nO trabalho volta para a pasta e a situação que tinha antes.') != QMessageBox.Yes:
            return
        session = self.console.logger.session

        def operation():
            try:
                return "ok", self.console.service.restore_from_trash(row["trash_id"], session)
            except RestoreConflict as conflict:
                return "conflito", conflict

        def done(result):
            kind, value = result
            if kind == "conflito":
                return self.conflict(value)
            self.reload(); self.console.reload_catalog()
            warning = (getattr(value, "restore_warnings", {}) or {}).get("mensagem", "")
            self.console.audit_notice(value, f'"{value.titulo or "Sem título"}" foi restaurado ao acervo.' + (f" {warning}" if warning else ""))
        self.console.task(operation, done)

    def conflict(self, error):
        box = QMessageBox(QMessageBox.Warning, "Conflito na restauração", "", QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        box.setText(str(error))
        locate = box.addButton("Localizar no Acervo", QMessageBox.ActionRole) if error.conflicting_id else None
        box.exec()
        if locate is not None and box.clickedButton() is locate:
            catalog = self.console.catalog_tab
            self.console.tabs.setCurrentWidget(catalog)
            catalog.table.clear_filters()
            catalog.table.select_key(error.conflicting_id)

    def rebuild(self):
        row = self.table.selected()
        if not row:
            return QMessageBox.information(self, "Lixeira", "Selecione um item da Lixeira.")
        if row.get("registro") == "valido":
            return QMessageBox.information(self, "Lixeira", "Este item já possui registro válido.")
        if plain_question(self, "Reconstruir registro", "Recriar deletion_info.json usando somente o metadata.json e o documento (SHA-256 conferido)?\n"
                          "Data e responsável originais continuarão desconhecidos; a reconstrução fica registrada em seu nome.") != QMessageBox.Yes:
            return
        self.console.task(lambda: self.console.service.rebuild_trash_info(row["trash_id"], self.console.logger.session),
                          lambda _info: (self.reload(), self.console.notify("Registro reconstruído.")))

    def operations(self):
        self.console.task(lambda: self.console.service.trash_operations(self.console.logger.session),
                          lambda rows: OperationsDialog(self.console, rows, self).exec() if rows else
                          QMessageBox.information(self, "Lixeira", "Não há operações interrompidas."))

    def report(self):
        days, ok = QInputDialog.getInt(self, "Itens antigos", "Itens há pelo menos quantos dias na Lixeira?", 180, 0, 10_000)
        if not ok:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Salvar relatório", "lixeira_itens_antigos.csv", "CSV (*.csv)")
        if not path:
            return
        rows = list(self.table.records) if hasattr(self.table, "records") else self.table.visible_records()
        self.console.task(lambda: export_old_items(path, rows, days),
                          lambda count: self.console.notify(f"Relatório com {count} item(ns) salvo. Nada foi excluído."))
