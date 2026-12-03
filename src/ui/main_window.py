"""Janela principal: catálogo, consulta e vida da sessão.

Todo acesso a disco e rede passa por um trabalho em segundo plano. A janela
não fecha nem troca de usuário com uma gravação em andamento.
"""

from PySide6.QtCore import QSize, QThreadPool, QTimer, Qt
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

import threading

from src.models.tcc import course_label
from src.ui.admin_console import AdminConsole
from src.ui.inactivity import InactivityMonitor
from src.ui.combo import ComboBox, SearchableComboBox
from src.ui.details_dialog import DetailsDialog
from src.ui.help_dialog import HelpDialog, show_about
from src.ui.metadata_dialog import MetadataDialog
from src.ui.styles import apply_theme
from src.ui.viewer_view import Viewer
from src.ui.widgets.tcc_card import TccCardWidget
from src.services.authentication import LocalAuthenticationProvider
from src.services.login_throttle import PROCESS_LOGIN_THROTTLE
from src.services.log_service import LogService
from src.services.library_paths import LibraryPaths, normalize_text
from src.services.entry_sync_service import EntrySyncService
from src.ui.login_dialog import LoginDialog
from src.ui.layout_utils import fit_initial_size
from src.ui.text_safety import plain_label, plain_notice
from src.ui.workers import OperationWorker as BackgroundWorker, connect_worker


def sort_filter_values(field, values):
    """Opções de um filtro em ordem, com anos do mais recente para o mais antigo."""
    unique = {str(value).strip() for value in values if str(value).strip()}
    if field != "ano":
        return sorted(unique, key=normalize_text)
    valid = sorted((value for value in unique if value.isdigit()), key=int, reverse=True)
    invalid = sorted((value for value in unique if not value.isdigit()), key=normalize_text)
    return valid + invalid


class MainWindow(QMainWindow):
    """Catálogo da sessão atual. Cada login cria uma janela nova."""
    PAGE_SIZE = 30
    FILTERS = (
        ("curso", "Curso"), ("palavra_chave", "Palavras-chave"),
        ("ano", "Ano"), ("orientador", "Orientador"),
        ("tipo_documental", "Tipo documental"),
    )

    def __init__(self, service, logger, session=None, settings=None, settings_service=None, users=None):
        super().__init__()
        self.service, self.logger, self.session = service, logger, session
        self.settings, self.settings_service, self.users = settings, settings_service, users
        self.rows = []
        self.card_by_item = []
        self._display_limit = self.PAGE_SIZE
        self._sync_running = False
        self._catalog_refresh_running = False
        self._reextract_running = False
        self._metadata_update_running = False
        self._logout_pending = False
        self._logout_timer = QTimer(self)
        self._logout_timer.setSingleShot(True)
        self._logout_timer.timeout.connect(self._finish_logout)
        self.filters = self.FILTERS + (("status", "Status"),) if session and session.role == "ADMIN" else self.FILTERS
        self._apply_theme()
        self.setWindowTitle("Biblioteca de Trabalhos Acadêmicos • Fatec")
        self.resize(1100, 720)
        self.setMinimumSize(620, 460)
        help_menu = self.menuBar().addMenu("&Ajuda")
        help_menu.addAction("Manuais offline", lambda: HelpDialog(self).exec())
        help_menu.addAction("Sobre", lambda: show_about(self))

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame()
        header.setObjectName("headerFrame")
        header_layout = self.header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 8, 16, 8)
        header_layout.setSpacing(10)
        brand = QVBoxLayout(); brand.setSpacing(0)
        title = self.header_title = QLabel("Biblioteca de Trabalhos Acadêmicos")
        title.setObjectName("appTitle")
        subtitle = self.header_subtitle = QLabel("Fatec • consulta protegida do acervo institucional")
        subtitle.setObjectName("appSubtitle")
        brand.addWidget(title); brand.addWidget(subtitle)
        header_layout.addLayout(brand)
        header_layout.addStretch()
        if session:
            display = getattr(session, "display_name", "") or session.nome or getattr(session, "email", "") or session.ra
            id_part = f"RA {session.ra}  •  " if getattr(session, "ra", "") else ""
            identity = self.identity_label = plain_label(f"{display}  •  {id_part}{'Administrador' if session.role == 'ADMIN' else 'Aluno'}")
            identity.setObjectName("headerIdentity")
            identity.setAccessibleName("Usuário conectado")
            header_layout.addWidget(identity)
        self.header_actions = QHBoxLayout(); self.header_actions.setSpacing(6)
        header_layout.addLayout(self.header_actions)
        root.addWidget(header)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(20, 12, 20, 12)
        body_layout.setSpacing(10)

        search_panel = QFrame()
        search_panel.setObjectName("searchPanel")
        search_layout = self.search_layout = QVBoxLayout(search_panel)
        search_layout.setContentsMargins(14, 10, 14, 10)
        search_layout.setSpacing(8)
        search_caption = self.search_caption = QLabel("Pesquisar no acervo")
        search_caption.setObjectName("detailSection")
        search_caption.setVisible(False)
        self.query = QLineEdit()
        self.query.setObjectName("catalogSearch")
        self.query.setPlaceholderText("Digite código, título, autor, curso, assunto ou palavra-chave…")
        self.query.setToolTip("Pesquise por título, autor, orientador, curso, ano, palavras-chave, resumo ou código do TCC")
        self.query.setClearButtonEnabled(True)
        self.query.setAccessibleName("Pesquisar")
        self.query.setAccessibleDescription("Pesquisa por código, título, autor, curso, orientador, ano, palavras-chave, resumo e tipo documental")
        search_layout.addWidget(search_caption)
        search_row = QHBoxLayout(); search_row.setSpacing(8)
        search_row.addWidget(self.query, 1)
        search_layout.addLayout(search_row)

        self.filter_toggle = QPushButton("Ocultar filtros")
        self.filter_toggle.setCheckable(True)
        self.filter_toggle.setChecked(True)
        self.filter_toggle.setToolTip("Mostrar ou recolher curso, palavras-chave, ano, orientador e tipo")
        self.filter_toggle.toggled.connect(self._toggle_filters)
        search_row.addWidget(self.filter_toggle)
        self.filter_section = QWidget()
        filter_grid = self.filter_grid = QGridLayout(self.filter_section)
        filter_grid.setContentsMargins(0, 0, 0, 0)
        filter_grid.setHorizontalSpacing(10)
        filter_grid.setVerticalSpacing(5)
        self.combos = {}
        self.filter_labels = {}
        for name, label in self.filters:
            caption = QLabel(label)
            caption.setObjectName("fieldCaption")
            combo = ComboBox() if name in {"status", "tipo_documental"} else SearchableComboBox()
            combo.addItem("Todos", "")
            combo.setMinimumWidth(0)
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            combo.setAccessibleName("Filtro " + label)
            combo.currentIndexChanged.connect(lambda _index: (self.refresh(), self._toggle_filters(self.filter_toggle.isChecked())))
            self.combos[name] = combo
            self.filter_labels[name] = caption
        clear = self.clear_filters_button = QPushButton("Limpar")
        clear.setToolTip("Limpar pesquisa e filtros")
        clear.setProperty("variant", "quiet")
        clear.setAccessibleName("Limpar filtros")
        clear.clicked.connect(self.clear)
        search_row.addWidget(clear)
        self._filter_columns = 0
        self._layout_filters(3)
        search_layout.addWidget(self.filter_section)
        filter_scroll = self.filter_scroll = QScrollArea()
        filter_scroll.setWidgetResizable(True)
        filter_scroll.setFrameShape(QFrame.NoFrame)
        filter_scroll.setWidget(search_panel)
        filter_scroll.setMaximumHeight(170)
        filter_scroll.setMinimumHeight(50)
        body_layout.addWidget(filter_scroll)

        catalog_heading = QHBoxLayout()
        section = QLabel("Resultados")
        section.setObjectName("sectionTitleSmall")
        self.result_count = QLabel()
        self.result_count.setObjectName("resultCount")
        search_row.insertWidget(1, self.result_count)
        section.hide()

        self.list = QListWidget()
        self.list.setObjectName("catalogList")
        self.list.setAccessibleName("Lista de resultados")
        self.list.setSpacing(5)
        self.list.setSelectionMode(QListWidget.SingleSelection)
        self.list.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self._selection_changed)
        self.list.itemActivated.connect(lambda item: self.details(item.data(Qt.UserRole)))
        body_layout.addWidget(self.list, 1)

        self.load_more_button = QPushButton("Carregar mais")
        self.load_more_button.clicked.connect(self.load_more)
        self.load_more_button.setVisible(False)
        body_layout.addWidget(self.load_more_button, 0, Qt.AlignHCenter)

        self.update_catalog_button = QPushButton("Atualizar catálogo")
        self.update_catalog_button.setAccessibleName("Atualizar catálogo")
        self.update_catalog_button.setToolTip("Relê o acervo compartilhado para exibir novos trabalhos aprovados")
        self.update_catalog_button.clicked.connect(self.refresh_catalog)
        admin = QPushButton("Administração")
        admin.setAccessibleName("Administração")
        admin.setToolTip("Gerencia acervo, importações, revisões, cursos, usuários, histórico, Lixeira e configurações")
        admin.clicked.connect(self.admin)
        self.sync_entry_button = QPushButton("Sincronizar entrada")
        self.sync_entry_button.clicked.connect(self.sync_entry)
# (botões de Histórico na janela principal removidos: o Histórico fica na Administração)
        footer = self.header_actions
        for button in (self.update_catalog_button, admin):
            button.setProperty("variant", "header")
        footer.addWidget(self.update_catalog_button)
        if not session or session.role == "ADMIN":
            footer.addWidget(admin)
        self.sync_entry_button.setToolTip("Importa os documentos colocados na pasta Entrada.")
        if session is not None and users is not None:
            self.password_button = QPushButton("Alterar minha senha")
            self.password_button.setProperty("variant", "header")
            self.password_button.clicked.connect(self.change_password)
            footer.addWidget(self.password_button)
        self.logout_button = QPushButton("Sair")
        self.logout_button.setProperty("variant", "header")
        self.logout_button.clicked.connect(self.logout)
        footer.addWidget(self.logout_button)
        root.addWidget(body, 1)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(250)
        self.search_timer.timeout.connect(self.refresh)
        self.query.textChanged.connect(lambda _text: self.search_timer.start())
        self.populate_filters()
        self.refresh()
        self.statusBar().showMessage("Pronto")
        self.entry_sync_service = None
        if settings is not None:
            paths = LibraryPaths(settings.library_root)
            self.entry_sync_service = EntrySyncService(self.service, paths.entry_root, paths.data_root / "import")
            if not session or session.role == "ADMIN":
                self.start_entry_count()
        storage = getattr(self.service, "storage", None)
        if storage is not None and getattr(storage, "startup_error", None) is not None:
            self.statusBar().showMessage("Acervo indisponível. Um administrador pode corrigir o caminho em Configurações.")
        self._warn_invalid_records()
        self._session_ended = False
        self.inactivity = InactivityMonitor(getattr(settings, "inactivity_minutes", 0) if session is not None else 0, self)
        self.inactivity.warning.connect(self._inactivity_warning)
        self.inactivity.resumed.connect(self._inactivity_resumed)
        self.inactivity.expired.connect(self._expire_session)
        self.inactivity.start(QApplication.instance())
        self._inactivity_box = None
        fit_initial_size(self)

    @staticmethod
    def _apply_theme():
        apply_theme(QApplication.instance())

    def _layout_filters(self, columns):
        if columns == self._filter_columns:
            return
        while self.filter_grid.count():
            self.filter_grid.takeAt(0)
        for column in range(6):
            self.filter_grid.setColumnStretch(column, 0)
        for index, (name, combo) in enumerate(self.combos.items()):
            row, col = divmod(index, columns)
            self.filter_grid.addWidget(self.filter_labels[name], row * 2, col)
            self.filter_grid.addWidget(combo, row * 2 + 1, col)
            self.filter_grid.setColumnStretch(col, 1)
        self._filter_columns = columns

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "filter_grid"):
            self._layout_filters(len(self.combos) if self.width() >= 1150 else 3 if self.width() >= 760 else 2)
        if hasattr(self, "filter_scroll"):
            compact = self.height() < 620
            if compact != getattr(self, "_compact", None):
                self._compact = compact
                self.filter_toggle.setChecked(not compact)
            narrow = self.width() < 900
            very_narrow = self.width() < 860
            if hasattr(self, "header_title"):
                self.header_title.setText("Biblioteca Fatec" if very_narrow else "Biblioteca de Trabalhos Acadêmicos")
            if hasattr(self, "update_catalog_button"):
                self.update_catalog_button.setText("Atualizar" if very_narrow else "Atualizar catálogo")
            if hasattr(self, "password_button"):
                self.password_button.setText("Alterar senha" if very_narrow else "Alterar minha senha")
            self.header_subtitle.setVisible(not compact and not narrow)
            if hasattr(self, "identity_label"):
                self.identity_label.setVisible(self.width() >= 1100)
            self.header_layout.setContentsMargins(16, 5 if compact else 8, 12, 5 if compact else 8)
            self.search_layout.setContentsMargins(10, 6 if compact else 10, 10, 6 if compact else 10)
            self.search_layout.setSpacing(6 if compact else 8)
            self.filter_scroll.setMinimumHeight(44 if compact else 50)
            self.filter_scroll.setMaximumHeight(self._filter_max_height())
        if hasattr(self, "card_by_item"):
            QTimer.singleShot(0, self._resize_cards)

    def _filter_max_height(self):
        if not self.filter_toggle.isChecked():
            return 66
        rows = (len(self.combos) + max(1, self._filter_columns) - 1) // max(1, self._filter_columns)
        return 72 + rows * 62

    def _resize_cards(self):
        width = max(200, self.list.viewport().width() - 2 * self.list.spacing() - 4)
        for item, card in self.card_by_item:
            height = card.layout().totalHeightForWidth(width)
            item.setSizeHint(QSize(0, max(card.minimumHeight(), height)))
        self.list.doItemsLayout()

    def _toggle_filters(self, expanded):
        if hasattr(self, "filter_section"):
            self.filter_section.setVisible(expanded)
        active = sum(bool(combo.currentData()) for combo in getattr(self, "combos", {}).values())
        suffix = f" ({active})" if active else ""
        self.filter_toggle.setText(("Ocultar filtros" if expanded else "Filtros") + suffix)
        self.filter_toggle.setAccessibleName("Mostrar ou ocultar filtros")
        if hasattr(self, "filter_scroll"):
            self.filter_scroll.setMaximumHeight(self._filter_max_height())

    def populate_filters(self):
        allowed = self._allowed_statuses()
        items = [item for item in self.service.list() if str(item.status or "ATIVO").upper() in allowed]
        for field, combo in self.combos.items():
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("Todos", "")
            if field == "status":
                for label, value in (("Ativo", "ATIVO"), ("Revisão", "REVISAO"), ("Arquivado", "ARQUIVADO")):
                    combo.addItem(label, value)
                combo.setCurrentIndex(max(0, combo.findData(current)))
                combo.blockSignals(False)
                continue
            if field == "palavra_chave":
                unique = {}
                for item in items:
                    for keyword in item.palavras_chave:
                        if str(keyword).strip():
                            unique.setdefault(normalize_text(str(keyword)), str(keyword).strip())
                values = sorted(unique.values(), key=normalize_text)
            else:
                value_of = course_label if field == "curso" else (lambda record, name=field: getattr(record, name))
                values = sort_filter_values(field, {str(value_of(item)) for item in items if value_of(item)})
            for value in values:
                combo.addItem(value, value)
            combo.setCurrentIndex(max(0, combo.findData(current)))
            combo.blockSignals(False)

    def refresh(self, reset_limit=True):
        if reset_limit:
            self._display_limit = self.PAGE_SIZE
        selected_id = getattr(self.selected(), "id", None)
        self.rows = self.service.search(
            text=self.query.text(),
            allowed_statuses=self._allowed_statuses(),
            **{key: combo.currentData() for key, combo in self.combos.items()},
        )
        self.list.clear()
        self.card_by_item.clear()
        loaded = min(self._display_limit, len(self.rows))
        self.result_count.setText(f"{loaded} de {len(self.rows)} exibidos")
        self.load_more_button.setVisible(loaded < len(self.rows))
        if not self.rows:
            item = QListWidgetItem()
            item.setFlags(Qt.NoItemFlags)
            item.setSizeHint(QSize(0, 105))
            empty = QLabel("Nenhum trabalho encontrado.\nTente outras palavras ou use \"Limpar\" para remover os filtros.")
            empty.setAlignment(Qt.AlignCenter)
            empty.setObjectName("sectionHint")
            self.list.addItem(item)
            self.list.setItemWidget(item, empty)
            return
        for tcc in self.rows[:loaded]:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, tcc)
            # O cartão é um widget: sem este texto o leitor de tela não anuncia o item.
            item.setData(Qt.AccessibleTextRole, ". ".join(filter(None, (tcc.titulo, ", ".join(tcc.autores), course_label(tcc), str(tcc.ano or "")))))
            card = TccCardWidget(tcc)
            item.setSizeHint(QSize(0, card.sizeHint().height()))
            card.selected_requested.connect(self.select_tcc)
            card.details_requested.connect(self.details)
            card.consult_requested.connect(lambda selected: self.open(selected))
            self.list.addItem(item)
            self.list.setItemWidget(item, card)
            self.card_by_item.append((item, card))
            if tcc.id == selected_id:
                self.list.setCurrentItem(item)
        QTimer.singleShot(0, self._resize_cards)

    def load_more(self):
        self._display_limit += self.PAGE_SIZE
        self.refresh(reset_limit=False)

    def _selection_changed(self, current, _previous):
        for item, card in self.card_by_item:
            card.set_selected(item is current)

    def select_tcc(self, tcc):
        for index in range(self.list.count()):
            item = self.list.item(index)
            candidate = item.data(Qt.UserRole)
            if candidate and candidate.id == tcc.id:
                self.list.setCurrentItem(item)
                return

    def reload(self):
        self.populate_filters()
        self.refresh()

    def refresh_catalog(self):
        """Relê o acervo em segundo plano; em falha, mantém os resultados e avisa."""
        if self._catalog_refresh_running:
            return
        self._catalog_refresh_running = True
        self.update_catalog_button.setEnabled(False)
        self.statusBar().showMessage("Atualizando catálogo...")
        worker = BackgroundWorker(self.service.refresh)
        connect_worker(worker.signals.completed, self, self.catalog_refresh_completed)
        connect_worker(worker.signals.failed, self, self.catalog_refresh_failed)
        self._catalog_refresh_worker = worker
        QThreadPool.globalInstance().start(worker)

    def catalog_refresh_completed(self, _items):
        self._catalog_refresh_running = False
        if self._logout_pending:
            return
        self.update_catalog_button.setEnabled(True)
        self.reload()
        self.statusBar().showMessage("Catálogo atualizado.", 3000)

    def catalog_refresh_failed(self, _detail):
        self._catalog_refresh_running = False
        if self._logout_pending:
            return
        self.update_catalog_button.setEnabled(True)
        self.statusBar().showMessage("Catálogo possivelmente desatualizado: a última atualização falhou.")
        QMessageBox.warning(self, "Catálogo indisponível", "Não foi possível atualizar o catálogo por completo. Verifique a conexão com a rede e tente novamente.\n"
                            "Os resultados anteriores foram preservados e podem estar desatualizados.")

    def start_entry_count(self):
        worker = BackgroundWorker(lambda: self.entry_sync_service.count_pending_entry_files(limit=10_000))
        connect_worker(worker.signals.completed, self, self.entry_count_completed)
        self._entry_count_worker = worker
        QThreadPool.globalInstance().start(worker)

    def entry_count_completed(self, pending):
        if self._logout_pending:
            return
        if pending > 10_000:
            self.statusBar().showMessage("Mais de 10.000 documentos aguardando sincronização.")
        elif pending:
            self.statusBar().showMessage(f"{pending} documento(s) aguardando sincronização em Entrada.")

    def _allowed_statuses(self):
        """Situações visíveis ao perfil: o aluno só vê trabalhos ATIVOS."""
        return {"ATIVO", "REVISAO", "ARQUIVADO"} if self.session and self.session.role == "ADMIN" else {"ATIVO"}

    def clear(self):
        self.query.clear()
        for combo in self.combos.values():
            combo.setCurrentIndex(0)

    def sync_entry(self):
        """Entrada: o operador associa cada pasta a um curso e acompanha o lote."""
        if not self.session or self.session.role != "ADMIN":
            self.logger.event("BLOCKED_ACTION", action="ENTRY_SYNC")
            return QMessageBox.warning(self, "Acesso", "Esta ação exige perfil de administrador.")
        if self._sync_running or self.entry_sync_service is None:
            return
        from src.ui.import_dialog import ImportDialog
        self._sync_running = True
        try:
            dialog = ImportDialog(self.service, self.session, self, entry_service=self.entry_sync_service)
            dialog.exec()
        finally:
            self._sync_running = False
        self.reload()
        self.start_entry_count()

    def _operations_running(self):
        """True quando fechar agora interromperia uma gravação ou abertura."""
        admin_running = any(getattr(widget, "operations_running", False) or getattr(widget, "running", False)
                            for widget in QApplication.topLevelWidgets()
                            if widget is not self and widget.parent() is self)
        return (self._sync_running or self._catalog_refresh_running or self._reextract_running
                or self._metadata_update_running or getattr(self, "_opening_document", False) or admin_running)

    def closeEvent(self, event):
        """Recusa fechar com operação em andamento; senão encerra janelas e registra a saída."""
        if self._logout_pending or self._operations_running():
            event.ignore()
            self.statusBar().showMessage("Aguarde ou cancele a operação em andamento antes de fechar.")
            return
        self._close_children()
        self._end_session("APP_CLOSED")
        super().closeEvent(event)

    # ---------------------------------------------------------- session life
    def _warn_invalid_records(self):
        invalid = getattr(self.service, "invalid_records", []) if self.session and self.session.role == "ADMIN" else []
        if invalid:
            self.statusBar().showMessage(f"{len(invalid)} metadata.json inválido(s) não aparecem no catálogo. Veja Administração > Integridade.")

    def _end_session(self, event_type, details=None):
        """Registra o fim da sessão uma única vez, sem prender o fechamento quando a
        pasta de logs está inacessível (espera de até 2 s).
        """
        if getattr(self, "_session_ended", True) or self.session is None:
            return
        self._session_ended = True
        monitor = getattr(self, "inactivity", None)
        if monitor is not None:
            monitor.stop(QApplication.instance())
        started = getattr(self.session, "login_time", "")
        duration = None
        try:
            from datetime import datetime, timezone
            duration = int((datetime.now(timezone.utc) - datetime.fromisoformat(started)).total_seconds())
        except (TypeError, ValueError):
            pass
        logger = self.logger
        writer = threading.Thread(target=lambda: logger.event(event_type, details=details, durationSeconds=duration), daemon=True)
        writer.start()
        writer.join(2.0)

    def _close_children(self):
        """Fecha leitores e diálogos desta sessão, inclusive a administração."""
        def owned(widget):
            parent = widget.parent()
            while parent is not None:
                if parent is self:
                    return True
                parent = parent.parent()
            return False
        # Do mais interno para o mais externo (editor ou importador aberto na administração,
        # mesmo oculto, e depois a própria administração).
        children = [
            child for child in QApplication.topLevelWidgets()
            if child is not self and owned(child) and (child.isVisible() or hasattr(child, "force_close"))
        ]
        def depth(widget):
            level, parent = 0, widget.parent()
            while parent is not None:
                level, parent = level + 1, parent.parent()
            return level
        for child in sorted(children, key=depth, reverse=True):
            if hasattr(child, "force_close"):
                child.force_close()
            elif hasattr(child, "done"):
                child.done(0); child.hide()
            else:
                child.close()

    def _inactivity_warning(self, seconds):
        box = QMessageBox(QMessageBox.Warning, "Sessão inativa",
                          f"Sem uso há algum tempo. A sessão será encerrada em cerca de {seconds} segundos para proteger seus dados neste computador compartilhado.",
                          QMessageBox.NoButton, self)
        box.addButton("Continuar usando", QMessageBox.AcceptRole)
        box.setModal(False)
        box.buttonClicked.connect(lambda _button: self.inactivity.touch())
        box.show()
        self._inactivity_box = box

    def _inactivity_resumed(self):
        if self._inactivity_box is not None:
            self._inactivity_box.close(); self._inactivity_box = None

    def _expire_session(self):
        if self._inactivity_box is not None:
            self._inactivity_box.close(); self._inactivity_box = None
        self.logout(reason="Sessão encerrada por inatividade. Entre novamente para continuar.")

    def change_password(self):
        from src.ui.password_dialogs import ChangePasswordDialog
        dialog = ChangePasswordDialog(self.users, self.session, self.logger, self)
        if dialog.exec():
            QMessageBox.information(self, "Senha", "Senha alterada. Use a nova senha no próximo acesso.")

    def selected(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def details(self, tcc=None):
        tcc = tcc or self.selected()
        if not tcc:
            return QMessageBox.information(self, "Detalhes", "Selecione um TCC.")
        self.select_tcc(tcc)
        can_admin = bool(self.session and self.session.role == "ADMIN")
        dialog = DetailsDialog(tcc, self, can_admin=can_admin)
        dialog.consult_button.clicked.connect(lambda: self.open(tcc, dialog))
        dialog.edit_button.clicked.connect(lambda: self.edit(tcc, dialog))
        dialog.reextract_button.clicked.connect(lambda: self.reextract(tcc, dialog))
        dialog.exec()
        self.list.setFocus()

    def reextract(self, tcc, details_dialog):
        if not self.session or self.session.role != "ADMIN":
            self.logger.event("BLOCKED_ACTION", tcc, action="TCC_REPROCESS")
            return QMessageBox.warning(self, "Acesso", "Esta ação exige perfil de administrador.")
        if self._reextract_running:
            return
        details_dialog.accept()
        self._reextract_running = True
        self.centralWidget().setEnabled(False)
        self.statusBar().showMessage("Analisando o documento novamente (nada é salvo antes da confirmação)…")
        worker = BackgroundWorker(lambda: self.service.preview_reextract(tcc))
        connect_worker(worker.signals.completed, self, lambda result: self._reextract_preview(tcc, result))
        connect_worker(worker.signals.failed, self, self.reextract_failed)
        self._reextract_worker = worker
        QThreadPool.globalInstance().start(worker)

    def _reextract_preview(self, tcc, result):
        if self._logout_pending:
            self._reextract_running = False
            return
        from src.ui.admin_catalog import ReprocessPreviewDialog
        working, changes = result
        self.statusBar().clearMessage()
        if not ReprocessPreviewDialog(tcc, changes, self).exec():
            self._reextract_running = False
            self.centralWidget().setEnabled(True)
            return
        worker = BackgroundWorker(lambda: self.service.apply_reextract(tcc, working))
        connect_worker(worker.signals.completed, self, self.reextract_completed)
        connect_worker(worker.signals.failed, self, self.reextract_failed)
        self._reextract_worker = worker
        QThreadPool.globalInstance().start(worker)

    def reextract_completed(self, _tcc):
        self._reextract_running = False
        if self._logout_pending:
            return
        self.centralWidget().setEnabled(True)
        self.reload()
        self.statusBar().clearMessage()
        QMessageBox.information(self, "Informações", "Reprocessamento aplicado. Correções manuais foram preservadas e o documento não foi alterado.")

    def reextract_failed(self, _detail):
        self._reextract_running = False
        if self._logout_pending:
            return
        self.centralWidget().setEnabled(True)
        self.statusBar().clearMessage()
        QMessageBox.critical(self, "Informações", "Não foi possível reprocessar as informações.")

    def edit(self, tcc, details_dialog):
        if not self.session or self.session.role != "ADMIN":
            self.logger.event("BLOCKED_ACTION", tcc, action="TCC_EDIT")
            return QMessageBox.warning(self, "Acesso", "Esta ação exige perfil de administrador.")
        storage = getattr(self.service, "storage", None)
        create = (lambda name: storage.add_course(name, self.session)) if hasattr(storage, "add_course") else None
        try:
            courses = self.service.courses()
        except (OSError, ValueError):
            courses = []
        editor = MetadataDialog(tcc, self, courses=courses, create_course=create)
        if editor.exec():
            values, mark_reviewed = editor.values(), editor.mark_reviewed()
            if details_dialog: details_dialog.accept()
            self._metadata_update_running = True
            self.centralWidget().setEnabled(False)
            self.statusBar().showMessage("Salvando as informações…")
            worker = BackgroundWorker(lambda: self.service.update(tcc, values, mark_reviewed=mark_reviewed))
            connect_worker(worker.signals.completed, self, lambda updated: self._edit_completed(updated, mark_reviewed))
            connect_worker(worker.signals.failed, self, self._edit_failed)
            self._edit_worker = worker
            QThreadPool.globalInstance().start(worker)

    def _edit_completed(self, updated, mark_reviewed):
        self._metadata_update_running = False
        if self._logout_pending:
            return
        self.centralWidget().setEnabled(True)
        self.statusBar().clearMessage()
        self.reload()
        if mark_reviewed and not getattr(updated, "review_audit_succeeded", True):
            QMessageBox.warning(self, "Auditoria", "Documento revisado e salvo, mas a auditoria está indisponível.")
        else:
            QMessageBox.information(self, "Informações", "Informações atualizadas.")

    def _edit_failed(self, detail):
        self._metadata_update_running = False
        if self._logout_pending:
            return
        self.centralWidget().setEnabled(True)
        self.statusBar().clearMessage()
        plain_notice(self, "Informações", detail or "Não foi possível salvar as informações. Verifique a conexão com a rede.")

    def open(self, tcc, details_dialog=None):
        if self._logout_pending or getattr(self, "_opening_document", False):
            return
        self._opening_document = True
        self.statusBar().showMessage("Carregando documento para consulta…")
        worker = BackgroundWorker(lambda: self._open_descriptor(tcc))
        connect_worker(worker.signals.completed, self, lambda descriptor: self._open_ready(tcc, details_dialog, descriptor))
        connect_worker(worker.signals.failed, self, self._open_failed)
        self._open_worker = worker
        QThreadPool.globalInstance().start(worker)

    def _open_descriptor(self, tcc):
        return self.service.open_for_viewer(tcc, self.session)

    def _open_ready(self, tcc, details_dialog, descriptor):
        """Abre o leitor com o documento já carregado no processo auxiliar."""
        from src.services.document_runtime import RemoteDocument
        self._opening_document = False
        self.statusBar().clearMessage()
        document = RemoteDocument(descriptor)
        if self._logout_pending:
            document.close()
            return
        try:
            if details_dialog:
                details_dialog.accept()
            Viewer(
                document, tcc.titulo,
                lambda duration: self.logger.event("TCC_CLOSE", tcc, durationSeconds=duration),
                self.logger, tcc, self,
                cache_limit=getattr(self.settings, "viewer_cache_size", 3),
                capture_enabled=getattr(self.settings, "capture_protection_enabled", True),
                reopen=lambda: self.open(tcc),
            ).exec()
        except Exception:
            document.close()
            QMessageBox.critical(self, "Falha ao abrir", "Não foi possível abrir este documento.")

    def _open_failed(self, detail):
        self._opening_document = False
        if self._logout_pending:
            return
        self.statusBar().clearMessage()
        plain_notice(self, "Falha ao abrir", detail or "Não foi possível abrir este documento. Verifique a rede.", QMessageBox.Critical)

    def admin(self):
        if not self.session or self.session.role != "ADMIN":
            self.logger.event("BLOCKED_ACTION", action="ADMIN")
            return QMessageBox.warning(self, "Acesso", "Esta ação exige perfil de administrador.")
        dialog = AdminConsole(self.service, self.logger, self.users, self.settings, self.settings_service, self)
        dialog.exec()
        if self._logout_pending:
            return
        self.reload()
        self.list.setFocus()

    def show_logs(self):
        if not self.session or self.session.role != "ADMIN":
            self.logger.event("BLOCKED_ACTION", action="LOGS")
            return QMessageBox.warning(self, "Acesso", "Esta ação exige perfil de administrador.")
        dialog = AdminConsole(self.service, self.logger, self.users, self.settings, self.settings_service, self)
        dialog.tabs.setCurrentIndex(3)
        dialog.exec()

    def logout(self, reason=None):
        """Encerra a sessão; ``reason`` indica expiração por inatividade.

        Na saída voluntária, recusa com operação em andamento. Na expiração, oculta
        tudo imediatamente e espera as operações terminarem antes do novo login.
        """
        if self._logout_pending or (self._operations_running() and not reason):
            return
        self._logout_pending = True
        self._logout_reason = reason
        self.hide()
        self._close_children()
        if reason:
            self._end_session("SESSION_EXPIRED", details="inatividade")
            # Deixa os loops modais retornarem antes de reabrir o login.
            self._logout_timer.start(0)
        else:
            self._end_session("LOGOUT")
            self._finish_logout()

    def _finish_logout(self):
        """Abre o login seguinte quando não há operações em curso.

        Evita trocar o logger e destruir a sessão enquanto um trabalho ainda os usa.
        """
        if self._operations_running() or (
            self._logout_reason and QThreadPool.globalInstance().activeThreadCount()
        ):
            self._logout_timer.start(75)
            return
        paths = LibraryPaths(self.settings.library_root)
        logger_factory = lambda session: LogService(paths.logs_root, session)
        login = LoginDialog(LocalAuthenticationProvider(self.users, PROCESS_LOGIN_THROTTLE), self.users, logger_factory)
        if self._logout_reason:
            login.show_notice(self._logout_reason)
        # Nada do usuário anterior continua acessível nesta janela.
        self.session = None
        self.list.clear(); self.card_by_item.clear(); self.rows = []
        app = QApplication.instance()
        if login.exec():
            logger = logger_factory(login.session)
            self.service.logger = logger
            replacement = MainWindow(self.service, logger, login.session, self.settings, self.settings_service, self.users)
            replacement.show()
            # Só a janela atual é mantida viva: nenhuma cadeia de janelas antigas entre logouts.
            app._biblioteca_current_window = replacement
        elif getattr(app, "_biblioteca_current_window", None) is self:
            app._biblioteca_current_window = None
        self._logout_pending = False
        if self.close():
            self.deleteLater()
