"""Cursos: lista, pesquisa, inclusão, renomeação, apelidos, ativação e remoção sem vínculos."""
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QGridLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from src.services.library_paths import normalize_text
from src.ui.admin_common import format_day
from src.ui.admin_table import AdminTable, ChoiceFilter, Column, FlagFilter
from src.ui.layout_utils import build_dialog_header, fit_initial_size
from src.ui.styles import apply_theme
from src.ui.text_safety import plain_label, plain_notice, plain_question


class CourseDialog(QDialog):
    """Nome e apelidos de um curso."""
    def __init__(self, parent=None, row=None):
        super().__init__(parent)
        apply_theme(QApplication.instance())
        title_text = "Editar curso" if row else "Novo curso"
        self.setWindowTitle(title_text)
        self.resize(500, 390)
        self.setMinimumSize(400, 300)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(build_dialog_header("FATEC  •  CURSOS", title_text))

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(20, 14, 20, 16)
        body_layout.setSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(10)

        note = QLabel("Apelidos fazem trabalhos e alunos com o nome antigo aparecerem sob este curso. "
                      "Não são criados automaticamente: cadastre somente equivalências confirmadas pela biblioteca. "
                      "Renomear não move nem altera documentos; o nome anterior vira apelido.")
        note.setWordWrap(True)
        note.setObjectName("noticeBox")
        content_layout.addWidget(note)

        card = QFrame()
        card.setObjectName("dialogCard")
        form = QFormLayout(card)
        form.setContentsMargins(16, 14, 16, 14)
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)
        form.setVerticalSpacing(8)
        self.name = QLineEdit(row["nome"] if row else "")
        self.name.setAccessibleName("Nome do curso")
        self.name.setPlaceholderText("Ex.: Análise e Desenvolvimento de Sistemas")
        self.aliases = QLineEdit("; ".join(row["aliases"]) if row else "")
        self.aliases.setPlaceholderText("Nomes antigos ou siglas, separados por ponto e vírgula (ex.: DSM)")
        self.aliases.setAccessibleName("Apelidos")
        form.addRow("Nome:", self.name)
        form.addRow("Apelidos:", self.aliases)
        content_layout.addWidget(card)
        content_layout.addStretch(1)
        scroll.setWidget(content)
        body_layout.addWidget(scroll, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("Salvar")
        buttons.button(QDialogButtonBox.Save).setProperty("variant", "primary")
        buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        body_layout.addWidget(buttons)
        outer.addWidget(body, 1)
        fit_initial_size(self)

    def values(self):
        return self.name.text().strip(), [item.strip() for item in self.aliases.text().split(";") if item.strip()]


class CoursesTab(QWidget):
    """Aba Cursos."""
    def __init__(self, console):
        super().__init__()
        self.console = console
        self.catalog = console.service.storage.course_catalog if hasattr(console.service.storage, "course_catalog") else None
        if self.catalog is not None:
            self.catalog.logger = console.logger
        layout = QVBoxLayout(self)
        hint = QLabel("Cursos usados na importação e no editor de metadados. Curso desativado não aparece para novos trabalhos "
                      "nem como opção de importação, mas continua nos trabalhos e contas existentes. Remover só é permitido sem vínculos.")
        hint.setWordWrap(True); hint.setObjectName("sectionHint"); layout.addWidget(hint)
        self.table = AdminTable([
            Column("Nome do curso", lambda row: row["nome"], width=-1),
            Column("Apelidos", lambda row: "; ".join(row["aliases"]), width=200),
            Column("Situação", lambda row: "Ativo" if row["active"] else "Inativo", width=80),
            Column("TCCs", lambda row: row["tccs"], sort_key=lambda row: row["tccs"], width=60),
            Column("Na Lixeira", lambda row: row["lixeira"], sort_key=lambda row: row["lixeira"], width=80),
            Column("Usuários", lambda row: row["usuarios"], sort_key=lambda row: row["usuarios"], width=70),
            Column("Atualizado em", lambda row: format_day(row["updated_at"]), sort_key=lambda row: row["updated_at"], width=110),
        ], key=lambda row: row["id"], text=lambda row: " ".join([row["nome"], *row["aliases"]]),
            filters=[ChoiceFilter("situacao", "Situação", lambda row: "Ativo" if row["active"] else "Inativo"),
                     FlagFilter("vinculos", "Somente sem vínculos", lambda row: not (row["tccs"] or row["lixeira"] or row["usuarios"]))],
            empty_text="Nenhum curso cadastrado. Use Adicionar curso.", search_placeholder="Pesquisar curso ou apelido")
        self.table.activated.connect(lambda _row: self.edit())
        layout.addWidget(self.table, 1)
        actions = QGridLayout()
        for index, (label, callback, variant) in enumerate((("Adicionar curso", self.add, "primary"), ("Editar / renomear", self.edit, ""),
                                                            ("Ativar / Desativar", self.toggle, ""), ("Consultar vínculos", self.show_links, ""),
                                                            ("Remover (sem vínculos)", self.remove, "danger"), ("Atualizar", self.reload, ""))):
            button = QPushButton(label); button.clicked.connect(callback)
            if variant: button.setProperty("variant", variant)
            actions.addWidget(button, index // 3, index % 3)
        layout.addLayout(actions)
        self.reload()

    # ----------------------------------------------------------------- data
    def _rows(self):
        catalog = self.catalog
        rows = catalog.list()
        service, users = self.console.service, self.console.users
        tccs = service.list()
        try:
            trashed = service.list_trash(self.console.logger.session)
        except Exception:
            trashed = []
        accounts = users.list()
        def count(row, values):
            keys = {normalize_text(row["nome"]), *(normalize_text(alias) for alias in row["aliases"])}
            return sum(1 for value in values if normalize_text(value) in keys)
        return [dict(row, tccs=count(row, [tcc.curso for tcc in tccs]), lixeira=count(row, [item.get("curso", "") for item in trashed]),
                     usuarios=count(row, [user.curso for user in accounts])) for row in rows]

    def reload(self, *_args):
        if self.catalog is None:
            return
        self.console.task(self._rows, lambda rows: self.table.set_records(rows, keep_page=True))

    def _selected(self):
        row = self.table.selected()
        if row is None:
            QMessageBox.information(self, "Cursos", "Selecione um curso na lista.")
        return row

    def _after(self, message):
        def done(_value):
            self.reload(); self.console.service.relabel_courses(); self.console.reload_catalog(); self.console.notify(message)
        return done

    # -------------------------------------------------------------- actions
    def add(self):
        dialog = CourseDialog(self)
        if dialog.exec():
            name, aliases = dialog.values()
            session = self.console.logger.session
            self.console.task(lambda: self.catalog.add(name, session, aliases), self._after(f'Curso "{name}" salvo.'))

    def edit(self):
        row = self._selected()
        if not row:
            return
        dialog = CourseDialog(self, row)
        if dialog.exec():
            name, aliases = dialog.values()
            session = self.console.logger.session
            self.console.task(lambda: self.catalog.update(row["id"], session, name=name, aliases=aliases, expected_updated_at=row["updated_at"]),
                              self._after("Curso atualizado. Nenhum documento foi movido ou alterado."))

    def toggle(self):
        row = self._selected()
        if not row:
            return
        active = not row["active"]
        if not active and plain_question(self, "Desativar curso", f'Desativar "{row["nome"]}"?\nEle deixa de aparecer na importação, '
                                         "mas trabalhos e contas existentes continuam vinculados e visíveis.") != QMessageBox.Yes:
            return
        session = self.console.logger.session
        self.console.task(lambda: self.catalog.set_active(row["id"], active, session, expected_updated_at=row["updated_at"]),
                          self._after("Curso ativado." if active else "Curso desativado."))

    def show_links(self):
        row = self._selected()
        if row:
            plain_notice(self, "Vínculos", f'{row["nome"]}\n\nTrabalhos no acervo: {row["tccs"]}\nTrabalhos na Lixeira: {row["lixeira"]}\n'
                         f'Usuários: {row["usuarios"]}\nApelidos: {"; ".join(row["aliases"]) or "nenhum"}', QMessageBox.Information)

    def remove(self):
        row = self._selected()
        if not row:
            return
        links = {"TCCs": row["tccs"], "Lixeira": row["lixeira"], "Usuários": row["usuarios"]}
        if any(links.values()):
            QMessageBox.warning(self, "Remover curso", "Este curso possui vínculos (" + ", ".join(f"{label}: {value}" for label, value in links.items() if value)
                                + ").\nNenhum documento é apagado por causa de um curso. Desative-o em vez de remover.")
            return
        if plain_question(self, "Remover curso", f'Remover o curso "{row["nome"]}" da lista? Ele não possui vínculos.') != QMessageBox.Yes:
            return
        session = self.console.logger.session
        self.console.task(lambda: self.catalog.remove(row["id"], session, links, expected_updated_at=row["updated_at"]), self._after("Curso removido."))
