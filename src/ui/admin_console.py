"""Área administrativa: janela, trabalhos em segundo plano, avisos e Integridade.

Abas (índices estáveis): 0 Acervo, 1 Integridade, 2 Usuários, 3 Histórico,
4 Configurações, 5 Lixeira, 6 Cursos. Todas seguem o mesmo padrão: pesquisa
com espera, filtros, ordenação, paginação, estado vazio, aviso de sucesso e
erro e confirmação das ações importantes.
"""
from PySide6.QtCore import Qt, QObject, QRunnable, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QListWidget, QListWidgetItem, QFrame, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton, QScrollArea,
                               QTabWidget, QVBoxLayout, QWidget)

from src.services.batch_import_service import REVISAO
from src.services.import_journal import ImportJournal
from src.services.integrity_service import IntegrityReport, LibraryIntegrityService
from src.services.library_paths import LibraryPaths
from src.storage.local_storage import LocalFolderStorage
from src.ui.admin_catalog import CatalogTab
from src.ui.admin_courses import CoursesTab
from src.ui.admin_logs import LogsTab
from src.ui.admin_settings import SettingsTab
from src.ui.admin_table import AdminTable, ChoiceFilter, Column
from src.ui.admin_trash import TrashTab
from src.ui.admin_users import UsersTab
from src.ui.import_dialog import ImportDialog, _format_duration
from src.ui.workers import OperationWorker, connect_worker
from src.ui.text_safety import plain_label, plain_notice


class IntegritySignals(QObject):
    """Sinais da verificação de integridade."""
    progress = Signal(int, int)
    completed = Signal(object)
    failed = Signal(str)


class IntegrityWorker(QRunnable):
    """Executa a verificação fora da GUI, com progresso."""
    def __init__(self, operation):
        super().__init__(); self.operation = operation; self.signals = IntegritySignals()

    def run(self):
        try: self.signals.completed.emit(self.operation(self.signals.progress.emit))
        except Exception as error: self.signals.failed.emit(str(error))


class IntegrityTab(QWidget):
    """Aba Integridade: somente leitura; nunca corrige sozinha."""
    def __init__(self, console):
        super().__init__()
        self.console = console
        self.report = None
        layout = QVBoxLayout(self)
        hint = QLabel("Verifica acervo, arquivados e Lixeira: documentos ausentes ou órfãos, metadados e registros inválidos, duplicidades, "
                      "links, cursos não cadastrados e operações interrompidas. Nenhum arquivo é alterado, movido ou apagado.")
        hint.setWordWrap(True); hint.setObjectName("sectionHint"); layout.addWidget(hint)
        actions = QHBoxLayout()
        self.button = QPushButton("Verificar problemas no acervo"); self.button.setProperty("variant", "primary"); self.button.clicked.connect(self.start)
        copy = QPushButton("Copiar resultado"); copy.clicked.connect(self.copy)
        batches = QPushButton("Lotes interrompidos"); batches.clicked.connect(console.open_interrupted_batches)
        operations = QPushButton("Operações interrompidas"); operations.clicked.connect(self.show_operations)
        self.deep = QCheckBox("Conferir o SHA-256 de todos os documentos (mais demorado)")
        self.deep.setToolTip("Lê cada documento do acervo e da Lixeira e compara com o SHA-256 cadastrado. Nada é alterado.")
        actions.addWidget(self.button); actions.addWidget(copy); actions.addStretch(); layout.addLayout(actions)
        recovery = QHBoxLayout()
        recovery.addWidget(batches); recovery.addWidget(operations); recovery.addStretch()
        layout.addLayout(recovery)
        layout.addWidget(self.deep)
        self.status = plain_label("A verificação ainda não foi executada."); self.status.setWordWrap(True); layout.addWidget(self.status)
        labels = dict(IntegrityReport.LABELS)
        self.table = AdminTable([
            Column("Tipo", lambda issue: labels.get(issue.type, issue.type), width=230), Column("TCC", lambda issue: issue.tcc, width=200),
            Column("Caminho", lambda issue: issue.path, width=-1), Column("Detalhe", lambda issue: issue.detail, width=260),
            Column("Orientação", lambda issue: issue.guidance, width=330),
        ], key=id, text=lambda issue: f"{issue.tcc} {issue.path} {issue.detail}",
            filters=[ChoiceFilter("tipo", "Tipo", lambda issue: labels.get(issue.type, issue.type))],
            empty_text="Execute a verificação para ver os problemas.", search_placeholder="Pesquisar TCC, caminho ou detalhe")
        layout.addWidget(self.table, 1)

    def start(self):
        self.button.setEnabled(False); self.status.setText("Verificando acervo...")
        paths = LibraryPaths(self.console.settings.library_root)
        scanner = LibraryIntegrityService(paths.tcc_root, paths.trash_root, paths.data_root / "operacoes", paths.courses_path)
        deep = self.deep.isChecked()
        worker = IntegrityWorker(lambda progress: scanner.scan(progress, verify_hashes=deep))
        connect_worker(worker.signals.progress, self, lambda current, total: self.status.setText(f"Verificando acervo... {current:,} / {total:,}".replace(",", ".")))
        connect_worker(worker.signals.completed, self, self.completed)
        connect_worker(worker.signals.failed, self, self.failed)
        self._worker = worker; QThreadPool.globalInstance().start(worker)

    def completed(self, report):
        self.report = report
        self.button.setEnabled(True); self.status.setText(report.screen_text())
        self.table.set_records(list(report.issues))
        self.console.logger.event("INTEGRITY_CHECK_FINISHED", details=f"tccs={report.total} issues={len(report.issues)}")

    def failed(self, detail):
        self.button.setEnabled(True); self.status.setText("Não foi possível verificar o acervo.")
        if self.console._session_active:
            plain_notice(self, "Integridade", detail)

    def copy(self):
        if self.report:
            QApplication.clipboard().setText(self.report.details_text())

    def show_operations(self):
        self.console.tabs.setCurrentWidget(self.console.trash_tab)
        self.console.trash_tab.operations()


class AdminConsole(QDialog):
    """Janela administrativa da sessão. Uma importação pode continuar em segundo plano."""
    def __init__(self, service, logger, users, settings, settings_service, parent=None):
        super().__init__(parent)
        if getattr(getattr(logger, "session", None), "role", None) != "ADMIN":
            raise PermissionError("Esta ação exige perfil de administrador.")
        self.service, self.logger, self.users = service, logger, users
        self.settings, self.settings_service = settings, settings_service
        self.setWindowTitle("Administração • Biblioteca Fatec")
        self.setMinimumSize(600, 420)  # cabe em 1024x768 a 150% (área lógica ~683x485)
        self._tasks = set()
        self._session_active = True
        self._import_dialog = None
        self._review_dialog = None
        self._unseen_review_count = 0
        self._pending_catalog_reload = False
        self._catalog_reload_timer = QTimer(self)
        self._catalog_reload_timer.setSingleShot(True)
        self._catalog_reload_timer.setInterval(250)
        self._catalog_reload_timer.timeout.connect(self._flush_catalog_reload)

        root = QVBoxLayout(self); root.setContentsMargins(12, 10, 12, 8)
        self.title = title = QLabel("ÁREA ADMINISTRATIVA"); title.setObjectName("sectionTitle"); root.addWidget(title)

        self.import_banner = QFrame(); self.import_banner.setObjectName("importBanner"); self.import_banner.setVisible(False)
        import_banner_layout = QHBoxLayout(self.import_banner); import_banner_layout.setContentsMargins(10, 6, 10, 6)
        self.import_banner_label = plain_label(""); self.import_banner_label.setWordWrap(True)
        self.import_show_button = QPushButton("Ver progresso"); self.import_show_button.clicked.connect(self._show_active_import)
        self.import_cancel_button = QPushButton("Cancelar"); self.import_cancel_button.clicked.connect(self._cancel_active_import)
        import_banner_layout.addWidget(self.import_banner_label, 1)
        import_banner_layout.addWidget(self.import_show_button)
        import_banner_layout.addWidget(self.import_cancel_button)
        root.addWidget(self.import_banner)

        self.review_banner = QFrame(); self.review_banner.setObjectName("reviewBanner"); self.review_banner.setVisible(False)
        review_banner_layout = QHBoxLayout(self.review_banner); review_banner_layout.setContentsMargins(10, 6, 10, 6)
        self.review_banner_label = plain_label(""); self.review_banner_label.setWordWrap(True)
        self.review_now_button = QPushButton("Revisar agora"); self.review_now_button.setProperty("variant", "primary")
        self.review_now_button.clicked.connect(self.open_review_queue)
        self.review_later_button = QPushButton("Revisar depois"); self.review_later_button.clicked.connect(self._dismiss_review_banner)
        review_banner_layout.addWidget(self.review_banner_label, 1)
        review_banner_layout.addWidget(self.review_now_button)
        review_banner_layout.addWidget(self.review_later_button)
        root.addWidget(self.review_banner)

        body = QHBoxLayout(); body.setSpacing(0); root.addLayout(body, 1)
        # Navegação lateral: as áreas continuam sendo páginas do QTabWidget
        # (mesma API), mas a barra de abas dá lugar a uma lista agrupada.
        self.nav = QListWidget(); self.nav.setObjectName("adminNav"); self.nav.setAccessibleName("Áreas da administração")
        self.nav.setFixedWidth(176); self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff); self.nav.setTextElideMode(Qt.ElideRight); body.addWidget(self.nav)
        self.tabs = QTabWidget(); self.tabs.tabBar().hide(); body.addWidget(self.tabs, 1)
        self.feedback = plain_label(""); self.feedback.setObjectName("resultCount"); self.feedback.setWordWrap(True); root.addWidget(self.feedback)
        self.catalog_tab = CatalogTab(self); self.tabs.addTab(self.catalog_tab, "Acervo")
        self.integrity_tab = IntegrityTab(self); self.tabs.addTab(self.integrity_tab, "Integridade")
        self.users_tab = UsersTab(self); self.tabs.addTab(self.users_tab, "Usuários")
        self.logs_tab = LogsTab(self); self.tabs.addTab(self.logs_tab, "Histórico")
        self.settings_tab = SettingsTab(self)
        scroll = QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QFrame.NoFrame); scroll.setWidget(self.settings_tab)
        self.tabs.addTab(scroll, "Configurações")
        self.trash_tab = TrashTab(self); self.tabs.addTab(self.trash_tab, "Lixeira")
        self.courses_tab = CoursesTab(self); self.tabs.addTab(self.courses_tab, "Cursos")
        hints = {"Acervo": "Trabalhos, revisão, edição, reprocessamento, arquivamento e Lixeira",
                 "Integridade": "Verificação não destrutiva do acervo e da Lixeira", "Usuários": "Alunos e equipe; senhas e recuperação",
                 "Histórico": "Acessos, consultas e operações por período", "Configurações": "Pastas, preferências, domínios de e-mail e diagnóstico",
                 "Lixeira": "Itens removidos do acervo; restauração", "Cursos": "Cadastro, apelidos e ativação"}
        for index in (0, 6, 2, 5, 1, 3, 4):  # Acervo, Cursos, Usuários, Lixeira, Integridade, Histórico, Configurações
            label = self.tabs.tabText(index)
            item = QListWidgetItem(label); item.setData(Qt.UserRole, index); item.setToolTip(hints.get(label, ""))
            self.nav.addItem(item)
        self.nav.currentItemChanged.connect(lambda item, _old: item is not None and self.tabs.setCurrentIndex(item.data(Qt.UserRole)))
        self.tabs.currentChanged.connect(self._sync_nav)
        self.nav.setCurrentRow(0)
        self.update_review_badge()
        self._fit_to_screen()
        if isinstance(getattr(service, "storage", None), LocalFolderStorage):
            self._check_batches(self._mention_interrupted)

    def _sync_nav(self, index):
        for row in range(self.nav.count()):
            if self.nav.item(row).data(Qt.UserRole) == index and self.nav.currentRow() != row:
                self.nav.setCurrentRow(row)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Janelas baixas (ex.: 1024x768 a 150%): a altura vai para as tabelas.
        compact = self.height() < 560
        if compact != getattr(self, "_compact", None):
            self._compact = compact
            self.title.setVisible(not compact)
            self.nav.setFixedWidth(128 if compact or self.width() < 760 else 176)
            for label in self.tabs.findChildren(QLabel):
                if label.objectName() == "sectionHint" and label.wordWrap():
                    label.setVisible(not compact)

    def _fit_to_screen(self):
        screen = self.screen()
        if screen is None:
            self.resize(1100, 720); return
        available = screen.availableGeometry()
        self.resize(max(self.minimumWidth(), min(1280, int(available.width() * .92))), max(self.minimumHeight(), min(860, int(available.height() * .9))))

    # ---------------------------------------------------------- background
    def task(self, operation, completed, failed=None):
        """Executa trabalho de disco/rede fora da GUI; erros viram aviso.

        ``completed(valor)`` e ``failed(mensagem)`` são chamados na thread da interface.
        """
        worker = OperationWorker(operation)
        self._tasks.add(worker)
        def finish(value, error=False):
            self._tasks.discard(worker)
            if not self._session_active:
                return
            if error:
                if failed: failed(value)
                else: self.notify(value or "A operação não pôde ser concluída.")
            else:
                completed(value)
        connect_worker(worker.signals.completed, self, finish)
        connect_worker(worker.signals.failed, self, lambda detail: finish(detail, True))
        QThreadPool.globalInstance().start(worker)

    _task = task  # compatibilidade com auxiliares e testes anteriores

    def notify(self, message):
        self.feedback.setText(message)

    def audit_notice(self, record, message):
        if not getattr(record, "audit_succeeded", True):
            QMessageBox.warning(self, "Histórico indisponível", "A alteração foi salva, mas não foi possível registrar a auditoria. Solicite suporte.")
        self.notify(message)

    # ------------------------------------------------------- cross-tab hooks
    @property
    def import_running(self):
        return bool(self._import_dialog is not None and self._import_dialog.running)

    @property
    def operations_running(self):
        """True com gravação em andamento; impede fechar a janela principal."""
        return self.import_running or self._tasks or not self.integrity_tab.button.isEnabled()

    @property
    def active_import_snapshot(self):
        if self._import_dialog is not None and self._import_dialog.running:
            return self._import_dialog.progress_snapshot()
        return None

    def open_import(self, entry_service=None, recovered=None):
        if self.import_running:
            self._show_active_import()
            self.notify("Já existe uma importação em andamento nesta sessão. Acompanhe o progresso ou aguarde o término.")
            return self._import_dialog
        dialog = ImportDialog(
            self.service,
            self.logger.session,
            self,
            entry_service=entry_service,
            session_checker=lambda: self._session_active,
            recovered=recovered,
        )
        dialog._allow_background = True
        dialog.setModal(False)
        dialog.progress_updated.connect(self._on_import_progress)
        dialog.item_processed.connect(self._on_import_item_processed)
        dialog.batch_finished.connect(self._on_import_finished)
        dialog.review_requested.connect(self.open_review_queue)
        self._import_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _check_batches(self, completed):
        storage = getattr(self.service, "storage", None)
        if isinstance(storage, LocalFolderStorage):
            session = self.logger.session
            self.task(lambda: ImportJournal(storage).interrupted(session), completed)

    def _mention_interrupted(self, batches):
        if batches and self._session_active:
            self.notify("Foi encontrada uma importação interrompida. Abra Lotes interrompidos para retomar, consultar resultados ou encerrar o lote.")

    def open_interrupted_batches(self):
        if self.import_running:
            self._show_active_import()
            return

        def select(batches):
            if not self._session_active:
                return
            if not batches:
                self.notify("Nenhuma importação interrompida está disponível.")
                return
            from datetime import datetime
            labels = {f"{datetime.fromisoformat(created).astimezone():%d/%m/%Y %H:%M} — "
                      f"{remaining} de {total} pendente(s) — {ident[:8]}": ident
                      for created, ident, remaining, total in batches}
            choice, ok = QInputDialog.getItem(self, "Lotes interrompidos", "Escolha um lote para consultar os resultados:", list(labels), editable=False)
            if ok:
                journal = ImportJournal(self.service.storage)
                session = self.logger.session
                self.task(lambda: journal.get(labels[choice], session), open_results)

        def open_results(recovered):
            if not self._session_active:
                return
            data, _, closed = recovered
            if closed:
                self.notify("Este lote foi encerrado em outra estação.")
                return
            entry = None
            if data["mode"] == "entrada":
                entry = getattr(self.parent(), "entry_sync_service", None)
                if entry is None:
                    from src.services.entry_sync_service import EntrySyncService
                    paths = LibraryPaths(self.settings.library_root)
                    entry = EntrySyncService(self.service, paths.entry_root, paths.data_root / "import")
            self.open_import(entry_service=entry, recovered=recovered)

        self._check_batches(select)

    def sync_entry(self):
        parent = self.parent()
        entry_service = getattr(parent, "entry_sync_service", None) if parent is not None else None
        if entry_service is not None:
            return self.open_import(entry_service=entry_service)
        if parent and hasattr(parent, "sync_entry"):
            parent.sync_entry()
            self.accept()

    def open_review_queue(self):
        self._unseen_review_count = 0
        self.review_banner.setVisible(False)
        return self.catalog_tab.open_review_queue()

    def _show_active_import(self):
        if self._import_dialog is not None:
            self._import_dialog.show()
            self._import_dialog.raise_()
            self._import_dialog.activateWindow()

    def _cancel_active_import(self):
        if self._import_dialog is not None and self._import_dialog.running:
            self._import_dialog.cancel()
            self.import_cancel_button.setEnabled(False)
            self.notify("Cancelando a importação em segundo plano no próximo ponto seguro…")

    def _dismiss_review_banner(self):
        self._unseen_review_count = 0
        self.review_banner.setVisible(False)

    def _on_import_progress(self, snap):
        if snap.get("running"):
            eta = f" • Estimativa: ~{_format_duration(snap['eta'])}" if snap.get("eta") is not None else ""
            self.import_banner_label.setText(
                f"Importação em segundo plano: {snap['position']} de {snap['total']} ({snap['percent']}%) • "
                f"Aprovados: {snap['integrated']} • Para revisão: {snap['review']}{eta}"
            )
            self.import_cancel_button.setEnabled(
                bool(self._import_dialog and self._import_dialog.cancel_button.isEnabled())
            )
            self.import_banner.setVisible(True)
        else:
            self.import_banner.setVisible(False)
        if self._review_dialog is not None and hasattr(self._review_dialog, "update_import_status"):
            self._review_dialog.update_import_status(snap)

    def _on_import_item_processed(self, outcome):
        if getattr(outcome, "status", "") == REVISAO:
            review_open = bool(self._review_dialog is not None and self._review_dialog.isVisible())
            if not review_open:
                self._unseen_review_count += 1
                n = self._unseen_review_count
                self.review_banner_label.setText(
                    f"{n} documento aguarda revisão. Você pode revisar agora ou continuar a importação."
                    if n == 1
                    else f"{n} documentos aguardam revisão. Você pode revisar agora ou continuar a importação."
                )
                self.review_banner.setVisible(True)
        self._schedule_catalog_reload(getattr(outcome, "tcc_id", None))

    def _on_import_finished(self, summary):
        self.import_banner.setVisible(False)
        self._flush_catalog_reload()
        counts = summary.counts
        self.notify(
            f"Importação concluída em {summary.elapsed:.1f} s: {counts.get('INTEGRADO', 0)} integrado(s), "
            f"{counts.get(REVISAO, 0)} para revisão."
        )
        parent = self.parent()
        if parent is not None and hasattr(parent, "start_entry_count") and self._import_dialog and self._import_dialog.entry_mode:
            parent.start_entry_count()

    def _schedule_catalog_reload(self, new_tcc_id=None):
        self._pending_catalog_reload = True
        self._pending_new_tcc_id = new_tcc_id
        if not self._catalog_reload_timer.isActive():
            self._catalog_reload_timer.start()

    def _flush_catalog_reload(self):
        if not self._pending_catalog_reload:
            return
        self._pending_catalog_reload = False
        self._catalog_reload_timer.stop()
        new_id = getattr(self, "_pending_new_tcc_id", None)
        self._pending_new_tcc_id = None
        self.reload_catalog()
        if self._review_dialog is not None and self._review_dialog.isVisible() and hasattr(self._review_dialog, "sync_queue"):
            self._review_dialog.sync_queue(new_tcc_id=new_id)

    def update_review_badge(self, pending=None, update_catalog_tab=True):
        if pending is None:
            pending = sum(1 for item in self.service.list() if getattr(item, "status", "") == "REVISAO")
        for row in range(self.nav.count()):
            item = self.nav.item(row)
            if item.data(Qt.UserRole) == 0:
                item.setText(f"Acervo ({pending} rev.)" if pending else "Acervo")
                break
        if update_catalog_tab:
            self.catalog_tab.update_review_badge(pending)
        if self._import_dialog is not None and hasattr(self._import_dialog, "_update_buttons"):
            self._import_dialog._update_buttons()
        return pending

    def reload_catalog(self):
        self.catalog_tab.reload()
        self.update_review_badge(self.catalog_tab.pending_count, update_catalog_tab=False)

    def reload_trash(self):
        self.trash_tab.reload()

    def show_user_history(self, user):
        self.tabs.setCurrentWidget(self.logs_tab)
        self.logs_tab.show_user(user)

    # --------------------------------------------------------------- close
    def force_close(self):
        """Saída ou expiração: nunca deixa uma janela administrativa aberta."""
        self._session_active = False
        self._catalog_reload_timer.stop()
        if self._import_dialog is not None:
            self._import_dialog.force_close()
        if self._review_dialog is not None and hasattr(self._review_dialog, "force_close"):
            self._review_dialog.force_close()
        self.done(QDialog.Rejected)
        self.hide()

    def reject(self):
        if self.import_running:
            self.notify("Há uma importação em andamento. Cancele ou aguarde o término antes de fechar a Administração.")
            return
        if not self._tasks and self.integrity_tab.button.isEnabled():
            super().reject()

    def closeEvent(self, event):
        if self.import_running:
            self.notify("Há uma importação em andamento. Cancele ou aguarde o término antes de fechar a Administração.")
            event.ignore()
            return
        if self._tasks or not self.integrity_tab.button.isEnabled():
            event.ignore()
        else:
            super().closeEvent(event)
