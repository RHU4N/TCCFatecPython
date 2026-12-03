"""Configurações: endereço da biblioteca, preferências, domínios de e-mail e diagnóstico.

App/Data/settings.json (implantação) e LibraryRoot/Dados/app_settings.json
(preferências) permanecem separados; o que depende só de Dados funciona com a
pasta App somente leitura.
"""
import platform
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from src.services import diagnostics
from src.services.admin_recovery import AdminRecoveryService
from src.services.email_domains import EmailDomainPolicy
from src.services.library_paths import LibraryPaths
from src.services.library_setup import EXISTING, LEGACY, inspect_library, location_advice, normalize_root, structure_preview
from src.services.docx_preview import find_converter
from src.services.settings_service import AppSettings, SharedSettingsService
from src.ui.admin_common import format_day, format_moment
from src.ui.admin_table import AdminTable, ChoiceFilter, Column
from src.ui.password_dialogs import AdminRecoveryKeyDialog
from src.ui.help_dialog import HelpDialog, show_about
from src.ui.text_safety import plain_label, plain_notice, plain_question, plain_text_prompt
from src.version import build_summary
from src.ui.workers import connect_worker


class _Signals(QObject):
    completed = Signal(object)
    failed = Signal()


class _ProbeWorker(QRunnable):
    def __init__(self, operation):
        super().__init__(); self.operation = operation; self.signals = _Signals()

    def run(self):
        try: self.signals.completed.emit(self.operation())
        except Exception: self.signals.failed.emit()


class SettingsTab(QWidget):
    """Aba Configurações."""
    def __init__(self, console):
        super().__init__()
        self.console = console
        settings = console.settings
        self._access_result = None
        outer = QVBoxLayout(self)
        deploy = QGroupBox("Endereço da biblioteca (configuração de implantação)"); form = QFormLayout(deploy)
        self.library_root = QLineEdit(settings.library_root); self.test_result = plain_label(); self.test_result.setWordWrap(True)
        row = QHBoxLayout(); row.addWidget(self.library_root)
        pick = QPushButton("Selecionar pasta"); pick.clicked.connect(self.select_folder); row.addWidget(pick)
        self.managed_paths = plain_label(); self.managed_paths.setWordWrap(True)
        notice = plain_label(self._deploy_notice()); notice.setWordWrap(True); notice.setObjectName("sectionHint")
        form.addRow(notice); form.addRow("Pasta raiz do sistema:", row); form.addRow("Estrutura gerenciada:", self.managed_paths)
        buttons = QHBoxLayout(); self.test_storage_button = QPushButton("Testar acesso"); self.test_storage_button.clicked.connect(self.test_path)
        save_root = QPushButton("Salvar endereço"); save_root.clicked.connect(self.save_library_root)
        buttons.addWidget(self.test_storage_button); buttons.addWidget(save_root); buttons.addStretch()
        form.addRow(buttons); form.addRow(self.test_result); outer.addWidget(deploy)

        shared = QGroupBox("Preferências compartilhadas (Dados/app_settings.json)"); shared_form = QFormLayout(shared)
        self.capture = QCheckBox("Ocultar o viewer de capturas de tela suportadas pelo Windows"); self.capture.setChecked(settings.capture_protection_enabled)
        self.cache = QSpinBox(); self.cache.setRange(1, 20); self.cache.setValue(settings.viewer_cache_size)
        self.inactivity = QSpinBox(); self.inactivity.setRange(0, 240); self.inactivity.setSuffix(" min")
        self.inactivity.setSpecialValueText("Desativada"); self.inactivity.setValue(getattr(settings, "inactivity_minutes", 20))
        self.inactivity.setToolTip("Tempo sem uso (teclado/mouse) até encerrar a sessão neste computador. 0 = desativada. Um aviso aparece 1 minuto antes.")
        self.shared_result = plain_label(f"Origem atual: {getattr(settings, 'preferences_source', 'padrão')}. Alterações valem para todos os computadores após reiniciar.")
        self.shared_result.setWordWrap(True)
        save_shared = QPushButton("Salvar preferências"); save_shared.setProperty("variant", "primary"); save_shared.clicked.connect(self.save_settings)
        shared_form.addRow("Proteção de captura:", self.capture); shared_form.addRow("Cache do viewer:", self.cache)
        shared_form.addRow("Encerrar sessão sem uso após:", self.inactivity); shared_form.addRow(save_shared); shared_form.addRow(self.shared_result)
        outer.addWidget(shared)
        outer.addWidget(self._build_admin_recovery())
        outer.addWidget(self._build_domains())

        diag = QGroupBox("Diagnóstico"); diag_layout = QVBoxLayout(diag)
        self.diagnostic = plain_label(); self.diagnostic.setWordWrap(True)
        copy = QPushButton("Copiar diagnóstico"); copy.clicked.connect(self.copy_diagnostic)
        export = QPushButton("Exportar diagnóstico"); export.clicked.connect(self.export_diagnostic)
        help_button = QPushButton("Manuais offline"); help_button.clicked.connect(lambda: HelpDialog(self).exec())
        about = QPushButton("Sobre"); about.clicked.connect(lambda: show_about(self))
        diag_layout.addWidget(self.diagnostic)
        for button in (copy, export, help_button, about):
            diag_layout.addWidget(button, 0, Qt.AlignLeft)
        outer.addWidget(diag); outer.addStretch()
        self.library_root.textChanged.connect(self.refresh_paths)
        self.refresh_paths()

    # ------------------------------------------------------------ deployment
    def _deploy_notice(self):
        settings = self.console.settings
        override = getattr(settings, "environment_override", "")
        text = (f"Origem atual: {getattr(settings, 'library_root_source', 'App/Data/settings.json')}. "
                "Este endereço fica na pasta do aplicativo e vale para todos que usam o mesmo executável; normalmente só o responsável pela implantação pode alterá-lo.")
        if override:
            text += f"\nATENÇÃO: a variável de ambiente {override} está sobrescrevendo a configuração neste computador; salvar o endereço não terá efeito enquanto ela existir."
        return text

    def select_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Selecionar pasta", self.library_root.text())
        if path:
            self.library_root.setText(path)

    def test_path(self):
        path = self.library_root.text()
        self.test_storage_button.setEnabled(False); self.test_result.setText("Testando...")
        worker = _ProbeWorker(lambda: self.console.settings_service.test_library_root(path))
        def done(result):
            self.test_storage_button.setEnabled(True)
            self._access_result = result
            labels = (("root", "ROOT"), ("entry", "Entrada"), ("tccs", "TCCs"), ("logs", "Logs"), ("accounts", "Contas"), ("data", "Dados"))
            self.test_result.setText(" | ".join(f"{label}: leitura {'OK' if result[key]['readable'] else 'falha'}, escrita {'OK' if result[key]['writable'] else 'falha'}"
                                                for key, label in labels)
                                     + "\nAlunos precisam apenas de leitura em TCCs e Dados; a escrita listada é a da conta Windows atual.")
            self.console.logger.event("STORAGE_TEST_SUCCESS" if result.get("ok") else "STORAGE_TEST_FAILED")
        def failed():
            self.test_storage_button.setEnabled(True); self.test_result.setText("Não foi possível testar a pasta raiz.")
            self._access_result = None
        connect_worker(worker.signals.completed, self, done)
        connect_worker(worker.signals.failed, self, failed)
        self._worker = worker; QThreadPool.globalInstance().start(worker)

    def save_library_root(self):
        """Confere o destino, explica o efeito e só grava depois da confirmação.

        Nada é movido nem apagado: a biblioteca anterior permanece onde está.
        """
        service = self.console.settings_service
        try:
            root = normalize_root(self.library_root.text(), service.app_root)
        except ValueError as error:
            return self.test_result.setText(str(error))
        if service.same_root(root, self.console.settings.library_root) and not getattr(self.console.settings, "environment_override", ""):
            return self.test_result.setText("Este já é o endereço em uso. Nada foi alterado.")
        self.test_result.setText("Conferindo o destino…")
        def confirm(status):
            if not status.usable:
                return self.test_result.setText(status.message + (" O endereço não foi alterado." if status.state == LEGACY else ""))
            self.test_result.setText("")
            target = ("OUTRA BIBLIOTECA EXISTENTE: serão usadas as contas e os documentos dela." if status.state == EXISTING else
                      "DESTINO SEM BIBLIOTECA: na próxima abertura será pedido um novo primeiro administrador, e o acervo aparecerá vazio.")
            text = "\n\n".join(filter(None, (
                f"Novo endereço: {root}", target, location_advice(root, service.app_root),
                "A alteração vale para todas as estações que usam este mesmo programa, e todas precisam reiniciá-lo.",
                "Nada será movido: contas, documentos, registros e metadados continuam na biblioteca anterior.",
                "Faça um backup antes de continuar. Deseja salvar o novo endereço?")))
            if plain_question(self, "Alterar o endereço da biblioteca", text) == QMessageBox.Yes:
                self._write_library_root(service.stored_value(root), status)
        self.console.task(lambda: inspect_library(root), confirm)

    def _write_library_root(self, value, status):
        def save():
            # O destino pode ter mudado enquanto a pergunta estava aberta.
            if inspect_library(status.root).state != status.state:
                raise ValueError("O destino mudou depois da conferência. O endereço não foi alterado.")
            self.console.settings_service.save_library_root(value, initialized=status.state == EXISTING)
            self.console.logger.event("STORAGE_PATH_CHANGED", details="Endereço da LibraryRoot salvo; reinício necessário")
        def done(_value):
            extra = " A variável de ambiente ainda prevalece neste computador." if getattr(self.console.settings, "environment_override", "") else ""
            self.test_result.setText("Endereço salvo. Reinicie a aplicação para usar a nova pasta raiz." + extra)
        self.console.task(save, done)

    def save_settings(self):
        settings = self.console.settings
        updated = AppSettings(settings.library_root, self.cache.value(), self.capture.isChecked(), self.inactivity.value())
        store = SharedSettingsService(LibraryPaths(settings.library_root).data_root, self.console.logger)
        self.console.task(lambda: store.save(updated, self.console.logger.session),
                          lambda _value: self.shared_result.setText("Preferências salvas em Dados/app_settings.json. Reinicie a aplicação em cada computador para aplicá-las."))

    @staticmethod
    def managed_paths_text(root):
        return structure_preview(root)

    def refresh_paths(self):
        self._access_result = None
        root = self.library_root.text().strip()
        try:
            self.managed_paths.setText(self.managed_paths_text(root))
            self.diagnostic.setText(self.diagnostic_text(root))
        except (OSError, ValueError):
            self.managed_paths.setText("Informe uma pasta raiz válida.")
            self.diagnostic.setText("Diagnóstico indisponível para a raiz informada.")

    def diagnostic_text(self, root=None):
        settings = self.console.settings
        paths = LibraryPaths(root if root is not None else settings.library_root)
        return "\n".join((
            build_summary(), f"Computador: {platform.node()}", f"Sistema: {platform.platform()}",
            f"LibraryRoot (valor exibido): {paths.library_root}", f"EntryRoot: {paths.entry_root}", f"TccRoot: {paths.tcc_root}",
            f"TrashRoot: {paths.trash_root}", f"LogsRoot: {paths.logs_root}", f"AccountsRoot: {paths.accounts_root}", f"DataRoot: {paths.data_root}",
            f"Origem da LibraryRoot: {getattr(settings, 'library_root_source', '—')}",
            f"Override de ambiente: {getattr(settings, 'environment_override', '') or 'nenhum'}",
            f"Origem das preferências: {getattr(settings, 'preferences_source', '—')}",
            f"CaptureProtectionEnabled: {settings.capture_protection_enabled}", f"ViewerCacheSize: {settings.viewer_cache_size}",
            f"Inatividade (min): {getattr(settings, 'inactivity_minutes', 20)}",
            f"Conversor de DOCX (LibreOffice): {'encontrado' if find_converter() else 'não encontrado nesta estação'}",
            f"Registro técnico local: {diagnostics.log_path() or 'indisponível'}",
        ))

    def _shareable_report(self):
        return diagnostics.shareable_report(
            self._access_result, self.console.integrity_tab.report, self.console.import_running,
        )

    def copy_diagnostic(self):
        QApplication.clipboard().setText(self._shareable_report())

    def export_diagnostic(self):
        target, _ = QFileDialog.getSaveFileName(self, "Exportar diagnóstico sanitizado", "diagnostico.txt", "Texto (*.txt)")
        if not target:
            return
        try:
            path = Path(target)
            if path.suffix.casefold() != ".txt":
                path = path.with_suffix(".txt")
            path.write_text(self._shareable_report(), encoding="utf-8")
        except OSError:
            plain_notice(self, "Diagnóstico", "Não foi possível gravar o diagnóstico na pasta escolhida.")

    # ---------------------------------------------------- admin recovery key
    def _build_admin_recovery(self):
        self.admin_recovery = AdminRecoveryService(self.console.users, self.console.logger)
        box = QGroupBox("Chave de recuperação administrativa (offline)")
        layout = QVBoxLayout(box)
        hint = plain_label(
            "Permite redefinir a senha administrativa em \"Esqueci minha senha\" sem internet nem e-mail. "
            "A chave fica guardada somente como hash protegido em Contas/ e deve ser armazenada fora da aplicação."
        )
        hint.setWordWrap(True)
        hint.setObjectName("sectionHint")
        layout.addWidget(hint)
        self.admin_recovery_status = plain_label("Verificando chave de recuperação…")
        self.admin_recovery_status.setWordWrap(True)
        layout.addWidget(self.admin_recovery_status)
        self.admin_recovery_button = QPushButton("Configurar chave de recuperação")
        self.admin_recovery_button.clicked.connect(self.rotate_admin_recovery_key)
        layout.addWidget(self.admin_recovery_button, 0, Qt.AlignLeft)
        self._admin_recovery_configured = False
        self.reload_admin_recovery()
        return box

    def reload_admin_recovery(self):
        def loaded(info):
            self._admin_recovery_configured = bool(info.get("configured"))
            if info.get("corrupted"):
                self.admin_recovery_status.setText("Atenção: o arquivo da chave de recuperação está inválido. Configure uma nova chave.")
                self.admin_recovery_button.setText("Configurar nova chave de recuperação")
                self.admin_recovery_button.setProperty("variant", "primary")
            elif info.get("rotated_reason") == "interrupted_recovery":
                self.admin_recovery_status.setText("A última recuperação administrativa foi interrompida depois da troca de senha; "
                                                   "a chave gerada nela não chegou a ser exibida e não vale. Gere uma nova chave agora.")
                self.admin_recovery_button.setText("Gerar nova chave de recuperação")
                self.admin_recovery_button.setProperty("variant", "primary")
            elif self._admin_recovery_configured:
                moment = format_moment(info.get("created_at"), "data desconhecida")
                self.admin_recovery_status.setText(f"Chave configurada (última geração em {moment}).")
                self.admin_recovery_button.setText("Substituir chave de recuperação")
                self.admin_recovery_button.setProperty("variant", "")
            else:
                self.admin_recovery_status.setText(
                    "Nenhuma chave configurada nesta instalação. Configure uma chave para habilitar a recuperação administrativa offline."
                )
                self.admin_recovery_button.setText("Configurar chave de recuperação")
                self.admin_recovery_button.setProperty("variant", "primary")
            self.admin_recovery_button.style().unpolish(self.admin_recovery_button)
            self.admin_recovery_button.style().polish(self.admin_recovery_button)

        self.console.task(self.admin_recovery.status, loaded)

    def rotate_admin_recovery_key(self):
        if self._admin_recovery_configured:
            confirm = plain_question(
                self,
                "Substituir chave de recuperação",
                "Gerar uma nova chave de recuperação administrativa?\nA chave anterior deixará de funcionar imediatamente.",
            )
            if confirm != QMessageBox.Yes:
                return

        def done(new_key):
            self.reload_admin_recovery()
            self.console.notify("Chave de recuperação administrativa atualizada.")
            AdminRecoveryKeyDialog(new_key, parent=self).exec()

        self.console.task(lambda: self.admin_recovery.rotate(self.console.logger.session), done)

    # ------------------------------------------------------------- domains
    def _build_domains(self):
        policy = getattr(self.console.users, "email_domains", None)
        self.domain_policy = (EmailDomainPolicy(policy.path, self.console.logger) if policy is not None
                              else EmailDomainPolicy.for_data_root(LibraryPaths(self.console.settings.library_root).data_root, self.console.logger))
        box = QGroupBox("Domínios de e-mail permitidos para o Primeiro acesso"); layout = QVBoxLayout(box)
        hint = plain_label("Cadastre somente a parte depois do @ (ex.: aluno.cps.sp.gov.br). A comparação é exata: subdomínios não são incluídos automaticamente. "
                           "Mudanças valem para novos cadastros e alterações de e-mail; contas existentes não são bloqueadas. O domínio não comprova que o e-mail existe.")
        hint.setWordWrap(True); hint.setObjectName("sectionHint"); layout.addWidget(hint)
        self.domain_table = AdminTable([
            Column("Domínio", lambda row: "@" + row["domain"], width=-1),
            Column("Situação", lambda row: "Ativo" if row["active"] else "Inativo", width=90),
            Column("Última alteração", lambda row: f"{format_day(row.get('updated_at'))} {row.get('updated_by', '')}".strip(),
                   sort_key=lambda row: row.get("updated_at", ""), width=220),
        ], key=lambda row: row["domain"], text=lambda row: row["domain"],
            filters=[ChoiceFilter("situacao", "Situação", lambda row: "Ativo" if row["active"] else "Inativo")],
            empty_text="Nenhum domínio cadastrado.", search_placeholder="Pesquisar domínio", page_size=25)
        self.domain_table.setMinimumHeight(240)
        layout.addWidget(self.domain_table)
        actions = QHBoxLayout()
        for label, callback in (("Adicionar", self.add_domain), ("Editar", self.edit_domain), ("Ativar / Desativar", self.toggle_domain),
                                ("Remover", self.remove_domain), ("Atualizar", self.reload_domains)):
            button = QPushButton(label); button.clicked.connect(callback); actions.addWidget(button)
        actions.addStretch(); layout.addLayout(actions)
        self.domain_status = plain_label(""); self.domain_status.setWordWrap(True); layout.addWidget(self.domain_status)
        self.reload_domains()
        return box

    def reload_domains(self):
        def loaded(result):
            rows, persisted = result
            self.domain_table.set_records(rows, keep_page=True)
            if not persisted:
                self.domain_status.setText("Lista padrão ainda não salva em Dados/; a primeira alteração cria o arquivo.")
        self.console.task(lambda: (self.domain_policy.list(), self.domain_policy.is_persisted()), loaded)

    def _selected_domain(self):
        row = self.domain_table.selected()
        if row is None:
            QMessageBox.information(self, "Domínios", "Selecione um domínio na lista.")
        return row

    def _domain_task(self, operation, success):
        def done(_value):
            self.reload_domains(); self.domain_status.setText(success)
        self.console.task(operation, done)

    def add_domain(self):
        value, ok = plain_text_prompt(self, "Adicionar domínio", "Domínio (somente a parte depois do @):")
        if ok and value.strip():
            self._domain_task(lambda: self.domain_policy.add(value, self.console.logger.session), "Domínio adicionado.")

    def edit_domain(self):
        row = self._selected_domain()
        if not row: return
        value, ok = plain_text_prompt(self, "Editar domínio", f"Novo valor para @{row['domain']}:")
        if ok and value.strip():
            self._domain_task(lambda: self.domain_policy.update(row["domain"], value, self.console.logger.session), "Domínio alterado.")

    def toggle_domain(self):
        row = self._selected_domain()
        if not row: return
        self._domain_task(lambda: self.domain_policy.set_active(row["domain"], not row["active"], self.console.logger.session),
                          "Domínio desativado." if row["active"] else "Domínio ativado.")

    def remove_domain(self):
        row = self._selected_domain()
        if not row: return
        if plain_question(self, "Remover domínio", f"Remover @{row['domain']} da lista?\nContas existentes com este domínio continuam funcionando.") != QMessageBox.Yes:
            return
        self._domain_task(lambda: self.domain_policy.remove(row["domain"], self.console.logger.session), "Domínio removido.")
