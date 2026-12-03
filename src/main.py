"""Ponto de entrada: inicialização, modos de linha de comando e encerramento do Qt.

Modos do executável (sem console):
- sem argumentos: interface;
- ``--maintenance backup|verify|restore``: cópia e restauração (não carrega Qt);
- ``--self-test`` e ``--qa-smoke``: verificações do pacote com biblioteca temporária.

Sequência da interface: configuração de implantação, LibraryRoot, contas,
preferências compartilhadas, login, acervo e janela principal. Uma falha em
qualquer etapa vira mensagem amigável e diagnóstico local; nunca há troca
silenciosa para outra biblioteca.
"""

import sys
from multiprocessing import freeze_support

# Os processos auxiliares congelados desviam daqui antes de carregar Qt.
if __name__ == "__main__":
    freeze_support()
    if sys.argv[1:2] == ["--maintenance"]:
        from scripts.backup_library import portable_main
        raise SystemExit(portable_main(sys.argv[2:]))

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QThreadPool, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox, QProgressBar, QPushButton, QVBoxLayout
from shiboken6 import delete, isValid

from src.services import diagnostics
from src.services.log_service import LogService
from src.services.authentication import LocalAuthenticationProvider
from src.services.login_throttle import PROCESS_LOGIN_THROTTLE
from src.services.metadata_extraction_service import MetadataExtractionService
from src.services.settings_service import SettingsService, SharedSettingsService, application_root
from src.services.library_paths import LibraryPaths
from src.services.library_setup import BLOCKED, NORMAL, RECOVER, reject_lost_library, startup_decision
from src.services.tcc_service import TccService
from src.services.user_repository import (AccountStoreUnavailable, BootstrapBlocked, LegacyAccountsMigrationRequired,
                                          UserRepository)
from src.storage.local_storage import LocalFolderStorage
from src.ui.login_dialog import LoginDialog
from src.ui.main_window import MainWindow
from src.ui.setup_dialog import LibrarySetupDialog
from src.ui.styles import apply_theme
from src.services.document_runtime import add_restart_listener, shutdown_document_runtime
from src.ui.workers import OperationWorker, connect_worker


class StageError(RuntimeError):
    """Falha em uma etapa da inicialização, com a exceção original para o diagnóstico."""
    def __init__(self, stage, original):
        super().__init__(str(original))
        self.stage, self.original = stage, original


class LoadingDialog(QDialog):
    """Aviso modal durante acesso a disco/SMB na inicialização, sem congelar o Qt.

    Não pode ser fechado enquanto a operação está em curso: o resultado chega
    pela fila de eventos e precisa encontrar o diálogo vivo.
    """
    def __init__(self, operation, text):
        super().__init__()
        self.value, self.error, self.exception, self.busy = None, None, None, True
        self.setWindowTitle("Biblioteca Fatec")
        self.resize(440, 130)
        layout = QVBoxLayout(self)
        label = QLabel(text); label.setWordWrap(True); layout.addWidget(label)
        progress = QProgressBar(); progress.setRange(0, 0); layout.addWidget(progress)

        def guarded():
            try:
                return operation()
            except Exception as error:
                self.exception = error
                raise

        self.worker = OperationWorker(guarded)
        connect_worker(self.worker.signals.completed, self, self.completed)
        connect_worker(self.worker.signals.failed, self, self.failed)
        QTimer.singleShot(0, lambda: QThreadPool.globalInstance().start(self.worker))

    def completed(self, value):
        self.value, self.busy = value, False
        self.accept()

    def failed(self, detail):
        self.error, self.busy = detail, False
        self.reject()

    def reject(self):
        if not self.busy: super().reject()

    def closeEvent(self, event):
        if self.busy: event.ignore()
        else: super().closeEvent(event)


def load_with_status(operation, text, stage):
    """Executa ``operation`` fora da GUI mostrando ``text``; falhas viram StageError(stage)."""
    dialog = LoadingDialog(operation, text)
    dialog.exec()
    if dialog.error is not None:
        raise StageError(stage, dialog.exception or RuntimeError(dialog.error))
    return dialog.value


def show_failure(title, friendly, stage, error=None):
    """Mensagem amigável com diagnóstico local sanitizado que pode ser copiado."""
    report = diagnostics.record(stage, error)
    box = QMessageBox(QMessageBox.Critical, title, friendly)
    copy = box.addButton("Copiar diagnóstico", QMessageBox.ActionRole)
    box.addButton(QMessageBox.Close)
    box.setDetailedText(report)
    while True:
        box.exec()
        if box.clickedButton() is copy:
            QApplication.clipboard().setText(report)
            continue
        break


def choose_library(settings_service, decision):
    """Configuração inicial da pasta. True quando há um endereço para abrir.

    Exige uma conta Windows que possa gravar na pasta do aplicativo; as demais
    recebem apenas a orientação.
    """
    if not load_with_status(settings_service.can_write, "Verificando a permissão de implantação…", "configuracao"):
        show_failure("Configuração inicial", "Esta instalação ainda não tem uma biblioteca configurada, e a conta Windows atual não pode configurá-la.\n"
                     "Abra o programa com a conta autorizada da implantação ou procure o suporte.", "configuracao_inicial")
        return False
    dialog = LibrarySetupDialog(settings_service, decision.root, notice=decision.message, require_existing=decision.kind == RECOVER)
    return bool(dialog.exec())


def prepare_library(paths, users, shared, settings, settings_service=None):
    """Valida a LibraryRoot antes do login.

    Somente uma instalação nova e autorizada pelas ACLs cria pastas. Uma
    biblioteca existente é apenas conferida: criar pastas aqui esconderia um
    caminho errado ou um compartilhamento vazio e poderia reabrir o primeiro
    acesso administrativo.
    """
    first_installation = users.needs_bootstrap()
    if first_installation:
        record = settings_service.deployment_record() if settings_service else None
        matches = bool(record) and (not record["library_root"] or settings_service.same_root(record["library_root"], paths.library_root))
        reject_lost_library(paths, matches, record)
        paths.ensure_structure()
    else:
        paths.validate_for_consultation()
    users.validate_administrative_store()
    shared.apply(settings)


def main():
    """Inicia a interface e devolve o código de saída do processo."""
    app = QApplication(sys.argv)
    apply_theme(app)
    diagnostics.install_excepthook()
    app.aboutToQuit.connect(drain_workers)
    project_root = application_root()
    try:
        settings_service = SettingsService(project_root / "Data" / "settings.json", project_root / "Library")
        try:
            settings = load_with_status(settings_service.load, "Lendo configurações da biblioteca…", "configuracao")
        except StageError as error:
            show_failure("Configuração", "Não foi possível ler a configuração do aplicativo.", error.stage, error.original)
            return 1
        try:
            decision = load_with_status(lambda: startup_decision(settings_service, settings), "Verificando a instalação…", "configuracao")
            if decision.kind == BLOCKED:
                show_failure("Configuração", decision.message, "configuracao")
                return 1
            if decision.kind != NORMAL:
                if not choose_library(settings_service, decision):
                    return 0
                settings = load_with_status(settings_service.load, "Lendo configurações da biblioteca…", "configuracao")
        except StageError as error:
            show_failure("Configuração", "Não foi possível verificar a instalação.\nVerifique a conexão com a rede ou solicite suporte.", error.stage, error.original)
            return 1
        if settings_service.last_load_warning:
            diagnostics.record("configuracao_aviso", message=settings_service.last_load_warning)
            QMessageBox.warning(None, "Configuração", settings_service.last_load_warning)
        paths = LibraryPaths(settings.library_root)
        users = UserRepository(paths.users_path, paths.courses_path)
        shared = SharedSettingsService(paths.data_root)

        def connect_library():
            prepare_library(paths, users, shared, settings, settings_service)

        try:
            load_with_status(connect_library, "Conectando à biblioteca… Verificando acesso às pastas e às contas.", "pasta_raiz")
        except StageError as error:
            explained = isinstance(error.original, (AccountStoreUnavailable, BootstrapBlocked, LegacyAccountsMigrationRequired))
            message = (str(error.original) if explained or isinstance(error.original, FileNotFoundError) and "Instalação incompleta" in str(error.original)
                       else "Não foi possível acessar a pasta raiz do sistema.\nVerifique a conexão com a rede ou solicite suporte.")
            show_failure("Pasta raiz indisponível", message,
                         error.stage, error.original)
            return 1
        if shared.last_warning:
            diagnostics.record("preferencias_compartilhadas", message=shared.last_warning)
            QMessageBox.warning(None, "Preferências", shared.last_warning)

        def logger_for(session): return LogService(paths.logs_root, session)
        login = LoginDialog(LocalAuthenticationProvider(users, PROCESS_LOGIN_THROTTLE), users, logger_for)
        if not login.exec(): return 0
        if login.first:
            settings_service.mark_initialized(settings.library_root)
        logger = logger_for(login.session)
        logger.event("APP_STARTED")

        def load_catalog():
            storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
            service = TccService(storage, logger, MetadataExtractionService())
            service.catalog_available = storage.available
            return service

        try:
            service = load_with_status(load_catalog, "Carregando o acervo… Os metadados serão mantidos em memória durante a consulta.", "catalogo")
        except StageError as error:
            show_failure("Acervo", "Não foi possível carregar o acervo.", error.stage, error.original)
            return 1
        def runtime_event(event, details):
            diagnostics.record(event.lower(), message=details)
            service.logger.event(event, details=details)  # o logger acompanha a sessão atual
        add_restart_listener(runtime_event)
        window = MainWindow(service, logger, login.session, settings, settings_service, users)
        window.show()
        if login.first:
            QTimer.singleShot(0, window.admin)
        if not service.catalog_available:
            diagnostics.record("catalogo", message="Acervo indisponível após o login.")
            QMessageBox.warning(window, "Acervo indisponível", "O login foi concluído, mas o acervo não está acessível.\nUm administrador pode corrigir o caminho em Configurações.")
        elif getattr(service, "catalog_incomplete", False):
            diagnostics.record("catalogo", message="Leitura parcial do acervo na inicialização.")
            QMessageBox.warning(window, "Acervo incompleto", "Parte do acervo não pôde ser lida (rede ou permissão). O catálogo exibido pode estar incompleto; use Atualizar catálogo.")
        return app.exec()
    except Exception as error:
        show_failure("Inicialização", "Não foi possível iniciar a aplicação. Verifique a configuração e a conexão com a rede.", "inicializacao", error)
        return 1
    finally:
        close_application(app)


def drain_workers():
    """Mantém Qt e o leitor auxiliar vivos até os trabalhos de GUI retornarem."""
    QThreadPool.globalInstance().waitForDone()
    shutdown_document_runtime(wait=True)


def close_application(app):
    """Desmonta a interface em ordem definida, com o Python ainda ativo.

    Sem isso, o PySide apaga no atexit as janelas que sobraram em ordem
    arbitrária, e um destrutor pode acessar um objeto já liberado: o processo
    caía ao fechar (0xc0000005/0xc0000409) com tudo já gravado. Vale para todas
    as saídas, inclusive login cancelado e falha de inicialização.
    """
    if not isValid(app):
        return
    drain_workers()
    for widget in QApplication.topLevelWidgets():
        widget.hide()
        # Listas flutuantes (ex.: sugestões do QCompleter) são destruídas por seus donos.
        if widget.windowType() != Qt.WindowType.Popup:
            widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    delete(app)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        from src.portable_smoke import run
        exit_code = run(sys.argv[2])
        close_application(QApplication.instance())
        raise SystemExit(exit_code)
    if len(sys.argv) == 3 and sys.argv[1] == "--qa-smoke":
        from src.packaged_qa import run
        raise SystemExit(run(sys.argv[2]))
    raise SystemExit(main())
