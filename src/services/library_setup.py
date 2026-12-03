"""Configuração inicial da pasta de armazenamento e conferência de um destino.

Decide se esta instalação precisa escolher a pasta da biblioteca e classifica o
destino antes de gravar qualquer coisa. Regra central: só é "nova" uma pasta
cuja leitura completa comprove que está vazia ou apenas preparada. Falha de
rede, permissão negada, contas ilegíveis ou restos de uma biblioteca nunca
contam como instalação nova, porque isso permitiria criar outro primeiro
administrador ou uma biblioteca paralela.
"""
from __future__ import annotations

import ctypes
import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from src.services.library_paths import LibraryPaths
from src.services.settings_service import (CONFIGURED, INITIALIZED, IN_PROGRESS, SettingsService, SetupAlreadyCompleted,  # noqa: F401
                                           SetupError)
from src.services.user_repository import (AccountStoreUnavailable, BootstrapBlocked, LegacyAccountsMigrationRequired,
                                          UserRepository)
from src.storage.path_safety import iter_controlled_files, reject_links
from src.storage.shared_file import strict_exists

# Classificação do destino.
NEW, PARTIAL, EXISTING, LEGACY = "nova", "preparada", "existente", "legada"
OCCUPIED, INCONSISTENT, UNAVAILABLE, INVALID = "ocupada", "inconsistente", "inacessivel", "invalida"
USABLE = {NEW, PARTIAL, EXISTING}

# Decisão na abertura do aplicativo.
NORMAL, SETUP, RECOVER, BLOCKED = "normal", "configurar", "recuperar", "bloqueada"

MANAGED = {"entrada", "tccs", "lixeira", "logs", "contas", "dados"}
IGNORED = {"desktop.ini", "thumbs.db"}
SUPPORT = "Nada foi alterado. Procure o responsável pela implantação ou o suporte."


@dataclass(frozen=True)
class LibraryStatus:
    """Situação de um destino, com mensagem pronta para exibir."""
    state: str
    message: str
    root: str = ""

    @property
    def usable(self):
        return self.state in USABLE


@dataclass(frozen=True)
class StartupDecision:
    """O que fazer na abertura. ``root`` é a pasta sugerida ao configurar."""
    kind: str
    root: str = ""
    message: str = ""


def structure_preview(root):
    """Pastas gerenciadas sob a raiz, para a prévia das telas."""
    paths = LibraryPaths(root)
    return "\n".join((f"Entrada: {paths.entry_root}", f"TCCs: {paths.tcc_root}", f"Lixeira: {paths.trash_root}", f"Logs: {paths.logs_root}",
                      f"Contas: {paths.accounts_root}", f"Dados: {paths.data_root}"))


def normalize_root(text, app_root=None):
    """Pasta digitada, como caminho absoluto. Gera SetupError para valores que não servem."""
    value = str(text or "").strip().strip('"').strip()
    if not value:
        raise SetupError("Informe a pasta raiz da biblioteca.")
    path = Path(value)
    if not path.is_absolute():
        raise SetupError("Informe o caminho completo da pasta, por exemplo \\\\SERVIDOR\\BibliotecaTCC\\Library.")
    path = Path(os.path.abspath(path))
    if path == Path(path.anchor):
        raise SetupError("Escolha uma pasta própria para a biblioteca, e não a raiz do disco ou do compartilhamento.")
    if app_root is not None:
        app = Path(os.path.abspath(app_root))
        reserved = [app / name for name in ("_internal", "Data", "docs", "LICENSES")]
        if path == app or any(path == folder or path.is_relative_to(folder) for folder in reserved):
            raise SetupError("Esta pasta pertence ao programa e é substituída nas atualizações. Escolha outra.")
    return path


def has_history(paths):
    """True se há sinais de uma biblioteca em uso, mesmo sem contas legíveis.

    Protege o primeiro administrador: perder a pasta Contas não transforma um
    acervo existente em instalação nova. Erros de leitura são propagados.
    """
    if any(strict_exists(paths.accounts_root / name) for name in
           ("admins.json", "installation.json", "admin_recovery.json", "recovery.json")):
        return True

    def failed(error):
        raise error

    for folder, pattern in ((paths.tcc_root, "*"), (paths.trash_root, "*"), (paths.logs_root, "*.jsonl"),
                            (paths.data_root / "operacoes", "*"), (paths.data_root / "lotes", "*")):
        if strict_exists(folder) and any(True for item in iter_controlled_files(folder, pattern, onerror=failed)
                                         if item.name.casefold() not in IGNORED):
            return True
    return False


def inspect_library(root):
    """Classifica o destino somente por leitura. Nunca gera erro."""
    root = Path(root)
    text = str(root)
    try:
        reject_links(root)
        # A âncora (disco ou compartilhamento) precisa responder: senão "não
        # existe" significaria apenas "não foi possível ler".
        if not strict_exists(root.anchor):
            return LibraryStatus(UNAVAILABLE, "O disco ou compartilhamento não está acessível neste computador. " + SUPPORT, text)
        if not strict_exists(root):
            return LibraryStatus(NEW, "Pasta nova: será criada com a estrutura da biblioteca.", text)
        if not root.is_dir():
            return LibraryStatus(INVALID, "O caminho informado não é uma pasta.", text)
        names = {entry.name.casefold() for entry in os.scandir(root)} - IGNORED
    except ValueError as error:
        return LibraryStatus(INVALID, str(error), text)
    except PermissionError:
        return LibraryStatus(UNAVAILABLE, "A conta Windows atual não tem permissão para ler esta pasta. " + SUPPORT, text)
    except OSError:
        return LibraryStatus(UNAVAILABLE, "Não foi possível ler esta pasta (rede ou permissão). " + SUPPORT, text)
    if not names:
        return LibraryStatus(NEW, "Pasta vazia: receberá a estrutura da biblioteca.", text)
    paths = LibraryPaths(root)
    try:
        if not UserRepository(paths.users_path, paths.courses_path).needs_bootstrap():
            paths.validate_for_consultation()
            return LibraryStatus(EXISTING, "Biblioteca existente: as contas e os dados dela serão usados e o login normal será apresentado.", text)
        if has_history(paths):
            return LibraryStatus(INCONSISTENT, "A pasta contém dados de uma biblioteca, mas a lista de administradores não foi encontrada. "
                                 "Nenhum novo administrador será criado. Restaure Contas a partir de backup. " + SUPPORT, text)
    except LegacyAccountsMigrationRequired:
        return LibraryStatus(LEGACY, "Biblioteca de versão antiga: as contas precisam da migração revisada (scripts/migrate_accounts.py) antes do uso. " + SUPPORT, text)
    except (BootstrapBlocked, AccountStoreUnavailable, FileNotFoundError, ValueError) as error:
        return LibraryStatus(INCONSISTENT, f"{error} {SUPPORT}", text)
    except OSError:
        return LibraryStatus(UNAVAILABLE, "Não foi possível conferir o conteúdo desta pasta (rede ou permissão). " + SUPPORT, text)
    if names - MANAGED:
        return LibraryStatus(OCCUPIED, "A pasta contém outros arquivos. Escolha uma pasta vazia ou uma subpasta nova, por exemplo Library.", text)
    return LibraryStatus(PARTIAL, "Estrutura já preparada, ainda sem administrador: a configuração será retomada.", text)


def is_remote(path):
    """True para caminho UNC ou unidade de rede mapeada."""
    anchor = Path(path).anchor
    if anchor.startswith("\\\\"):
        return True
    return os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(anchor) == 4


def location_advice(root, app_root):
    """Orientação sobre o tipo de caminho. "" quando não há o que observar."""
    root = Path(root)
    if root.anchor.startswith("\\\\"):
        return ""
    if is_remote(root):
        return ("A unidade de rede só funciona nas estações que mapearem a mesma letra. "
                "Prefira o caminho de rede completo, por exemplo \\\\SERVIDOR\\BibliotecaTCC\\Library.")
    if is_remote(app_root) and not root.is_relative_to(app_root):
        return ("ATENÇÃO: o programa está em um compartilhamento, mas esta pasta é local deste computador. "
                "As outras estações não abrirão a mesma biblioteca.")
    return ""


def probe_write(root):
    """Testa criar e remover uma pasta no destino ou no ancestral mais próximo que existe."""
    folder = Path(root)
    while not strict_exists(folder):
        if folder == folder.parent:
            return False
        folder = folder.parent
    probe = folder / f".tcc-write-test-{uuid.uuid4().hex}"
    try:
        probe.mkdir()
    except OSError:
        return False
    try:
        probe.rmdir()
    except OSError:
        return False
    return True


def check_access(root):
    """(situação, texto) para Testar acesso. Não cria a estrutura."""
    status = inspect_library(root)
    if not status.usable:
        return status, status.message
    if status.state == EXISTING:
        result = SettingsService.test_library_root(root)
        labels = (("root", "Raiz"), ("entry", "Entrada"), ("tccs", "TCCs"), ("logs", "Logs"), ("accounts", "Contas"), ("data", "Dados"))
        detail = " | ".join(f"{label}: leitura {'OK' if result[key]['readable'] else 'falha'}, escrita {'OK' if result[key]['writable'] else 'falha'}"
                            for key, label in labels)
        return status, f"{status.message}\n{detail}"
    if not probe_write(root):
        return (LibraryStatus(UNAVAILABLE, "A conta Windows atual não pode gravar neste local. Use uma conta autorizada ou escolha outra pasta.", status.root),
                "A conta Windows atual não pode gravar neste local. Use uma conta autorizada ou escolha outra pasta.")
    return status, f"{status.message}\nLeitura OK, escrita OK com a conta Windows atual."


def startup_decision(service, settings):
    """Decide entre abrir normalmente, configurar, recuperar o endereço ou bloquear.

    A ausência de settings.json não basta para concluir que a instalação é nova:
    também se consulta o registro de instalação em App/Data e a pasta padrão.
    """
    if settings.environment_override or settings.deployment_state == "configurada":
        return StartupDecision(NORMAL)
    if settings.deployment_state == "invalida":
        return StartupDecision(BLOCKED, message="O arquivo App/Data/settings.json está corrompido. O original foi preservado e nenhuma outra biblioteca "
                               "será aberta em seu lugar. Solicite ao responsável pela implantação a correção ou a restauração do arquivo.")
    service.require_reachable()
    record = service.deployment_record()
    if record is not None:
        root = str(service.resolve_root(record["library_root"])) if record.get("library_root") else ""
        if record.get("estado") == IN_PROGRESS:
            return StartupDecision(SETUP, root or str(service.default_library_root))
        return StartupDecision(RECOVER, root, "Esta instalação já foi configurada, mas o arquivo App/Data/settings.json não foi encontrado. "
                               "Confirme a pasta da biblioteca existente para restaurar o endereço. Não é possível criar outra biblioteca aqui.")
    status = inspect_library(service.default_library_root)
    if status.state in {EXISTING, LEGACY}:
        return StartupDecision(NORMAL)  # instalação anterior que usa App/Library sem settings.json
    if status.state in {INCONSISTENT, UNAVAILABLE, INVALID}:
        return StartupDecision(BLOCKED, message=f"Pasta padrão ({service.default_library_root}): {status.message}")
    root = service.default_library_root
    return StartupDecision(SETUP, str(root))


def reject_lost_library(paths, record_root_matches, record):
    """Impede o primeiro administrador quando a biblioteca já teve um."""
    if record and record_root_matches and record.get("estado") not in {IN_PROGRESS, CONFIGURED}:
        raise BootstrapBlocked("A biblioteca deste endereço já foi inicializada, mas não foi encontrada ou está vazia. Nenhum novo administrador será criado. "
                               "Verifique o compartilhamento ou restaure o backup.")
    if has_history(paths):
        raise BootstrapBlocked("Há dados de uma biblioteca neste endereço, mas a lista de administradores não foi encontrada. Nenhum novo administrador "
                               "será criado. O responsável deve restaurar Contas a partir de backup.")


def complete_setup(service, root, expected_state, require_existing=False):
    """Prepara a biblioteca e grava o endereço, sob lock entre estações.

    Ordem: registro "em andamento", estrutura, teste real de escrita,
    settings.json e registro final. Uma interrupção em qualquer ponto é
    retomada na abertura seguinte com a mesma pasta. ``expected_state`` é a
    situação que o usuário confirmou: se o destino mudou, nada é gravado.
    """
    root = normalize_root(root, service.app_root)
    if not service.can_write():
        raise SetupError("A conta Windows atual não pode gravar na pasta do aplicativo. Use a conta autorizada da implantação.")
    with service.configuration_lock():
        service.require_unconfigured()
        status = inspect_library(root)
        if status.state != expected_state:
            raise SetupError("O destino mudou depois da conferência. Teste o acesso novamente.\n" + status.message)
        if not status.usable or (require_existing and not recoverable(service, status)):
            raise SetupError(status.message if not status.usable else "Selecione a pasta da biblioteca existente desta instalação.")
        record = service.deployment_record()
        if record is None or record.get("estado") == IN_PROGRESS:
            service.write_record(IN_PROGRESS, root)
        if status.state != EXISTING:
            paths = LibraryPaths(root)
            paths.ensure_structure()
            # Criadas já aqui para que a TI aplique as ACLs antes do primeiro uso.
            for folder in (paths.trash_root, paths.students_path.parent):
                folder.mkdir(exist_ok=True)
            result = service.test_library_root(root)
            if not result["ok"]:
                raise SetupError("A estrutura foi criada, mas a conta Windows atual não pode gravar em todas as pastas. Revise as permissões e tente novamente.")
        service.write_root(service.stored_value(root))
        service.write_record(INITIALIZED if status.state == EXISTING else CONFIGURED, root)
    return status


def recoverable(service, status):
    """Na recuperação só vale a biblioteca existente ou a pasta preparada do próprio registro."""
    if status.state == EXISTING:
        return True
    record = service.deployment_record() or {}
    return (status.state == PARTIAL and record.get("estado") == CONFIGURED and bool(record.get("library_root"))
            and service.same_root(record["library_root"], status.root))
