"""Configuração de implantação (App/Data) e preferências compartilhadas (Dados).

A pasta App pode ser somente leitura nas estações. Por isso o endereço da
biblioteca fica em App/Data/settings.json, mantido por quem implanta, e as
preferências que o ADMIN altera ficam na LibraryRoot.
"""

import json
import os
import uuid
import sys
from dataclasses import dataclass
from pathlib import Path
from src.services.library_paths import LibraryPaths
from src.storage.shared_file import atomic_write_json, read_shared_text, shared_file_lock, strict_exists
from src.storage.path_safety import reject_links

# Registro em App/Data/instalacao.json. Distingue instalação nova de uma
# configurada que perdeu o settings.json; não substitui as ACLs.
RECORD_NAME = "instalacao.json"
IN_PROGRESS, CONFIGURED, INITIALIZED, UNREADABLE = "em_andamento", "configurada", "inicializada", "ilegivel"


def application_root():
    """Pasta do executável (ou do projeto, em desenvolvimento).

    É a base da configuração. Não depende do diretório de trabalho, portanto o
    campo "Iniciar em" do atalho não muda a biblioteca aberta.
    """
    if getattr(sys, "frozen", False):
        # O caminho do executável já é absoluto, inclusive UNC. Não faz outra
        # consulta à rede só para escolher a pasta de configuração.
        return Path(sys.executable).absolute().parent
    return Path(__file__).resolve().parents[2]


@dataclass
class AppSettings:
    """Configuração efetiva deste processo.

    Precedência da LibraryRoot: TCC_LIBRARY_ROOT > TCC_STORAGE_PATH >
    App/Data/settings.json > App/Library. As preferências (cache do leitor,
    proteção de captura, inatividade) vêm de Dados/app_settings.json; sem ele,
    do settings.json antigo; sem nenhum, dos padrões. Toda alteração exige
    reiniciar o aplicativo.
    """
    library_root: str = ""
    viewer_cache_size: int = 3
    capture_protection_enabled: bool = True
    inactivity_minutes: int = 20  # 0 desativa a expiração por inatividade
    library_root_source: str = "padrão (App/Library)"
    environment_override: str = ""
    preferences_source: str = "padrão"
    deployment_state: str = "ausente"  # ausente, sem_endereco, configurada ou invalida

    @property
    def paths(self):
        return LibraryPaths(self.library_root)


class SetupError(ValueError):
    """A configuração inicial não pôde ser concluída; a mensagem é para o usuário."""


class SetupAlreadyCompleted(SetupError):
    """Outra estação concluiu a configuração primeiro; use a dela."""


class DeploymentConfigReadOnly(PermissionError):
    """App/Data não permite escrita; o endereço da biblioteca não foi alterado."""
    pass


def _cache_size(value, warnings):
    try:
        number = int(value)
        if not 1 <= number <= 20 or isinstance(value, bool):
            raise ValueError
        return number
    except (TypeError, ValueError):
        warnings.append("Tamanho de cache do viewer inválido; usado o padrão 3.")
        return 3


def _inactivity(value, warnings):
    try:
        number = int(value)
        if isinstance(value, bool) or not 0 <= number <= 240:
            raise ValueError
        return number
    except (TypeError, ValueError):
        warnings.append("Tempo de inatividade inválido; usado o padrão de 20 minutos.")
        return 20


def _capture_flag(value, warnings):
    if isinstance(value, bool):
        return value
    # Um valor inválido nunca desliga a proteção.
    warnings.append("Valor inválido para proteção de captura; a proteção permanece ativada.")
    return True


class SettingsService:
    """Lê e, quando permitido, grava App/Data/settings.json.

    Variáveis de ambiente são substituições deliberadas da estação: aparecem no
    diagnóstico e nunca são aplicadas em silêncio.
    """
    MAX_STORAGE_SCAN = 10_000
    def __init__(self, path, default_library_root):
        self.path, self.default_library_root = Path(path).absolute(), Path(default_library_root)
        self.last_load_warning = ""

    def load(self):
        """Monta a configuração efetiva, sem criar pastas.

        Retorna AppSettings; avisos não fatais ficam em ``last_load_warning``. Um
        arquivo inacessível (rede, permissão ou link) gera RuntimeError em vez de
        usar o padrão.
        """
        self.last_load_warning = ""
        warnings = []
        value = AppSettings(library_root=str(self.default_library_root))
        try:
            reject_links(self.path)
            present = strict_exists(self.path)
        except (OSError, ValueError) as error:
            # Nunca cair em App/Library quando a raiz configurada está apenas inacessível:
            # isso abriria (e criaria) outra biblioteca em silêncio.
            raise RuntimeError("Não foi possível ler a configuração de implantação (rede ou permissão).") from error
        if present:
            try:
                raw = json.loads(read_shared_text(self.path))
                if not isinstance(raw, dict):
                    raise TypeError("Configuração deve ser um objeto JSON.")
                library_root = str(raw.get("library_root") or "").strip()
                if not library_root:
                    library_root = self._infer_legacy_root(raw)
                    warnings.append((
                        "Esta versão utiliza uma pasta raiz única. A raiz foi inferida da configuração anterior; "
                        "confirme-a em Administração > Configurações. Nenhum arquivo antigo foi movido."
                    ) if library_root else (
                        "Esta versão utiliza uma pasta raiz única. Selecione a nova pasta raiz em "
                        "Administração > Configurações. Nenhum arquivo antigo foi movido."
                    ))
                value = AppSettings(
                    library_root=library_root or str(self.default_library_root),
                    viewer_cache_size=_cache_size(raw.get("viewer_cache_size", 3), warnings),
                    capture_protection_enabled=_capture_flag(raw.get("capture_protection_enabled", True), warnings),
                    library_root_source="App/Data/settings.json" if library_root else "padrão (App/Library)",
                    preferences_source="App/Data/settings.json (legado)",
                    deployment_state="configurada" if library_root else "sem_endereco",
                )
            except OSError as error:
                raise RuntimeError("Não foi possível ler a configuração de implantação (rede ou permissão).") from error
            except (ValueError, TypeError, UnicodeDecodeError):
                value.deployment_state = "invalida"
                warnings.append("O arquivo de configurações está inválido. Os valores padrão foram usados sem alterar o arquivo original.")
        if os.getenv("TCC_LIBRARY_ROOT"):
            value.library_root = os.environ["TCC_LIBRARY_ROOT"]
            value.library_root_source = value.environment_override = "TCC_LIBRARY_ROOT"
        elif os.getenv("TCC_STORAGE_PATH"):
            storage = Path(os.environ["TCC_STORAGE_PATH"])
            value.library_root = str(storage.parent if storage.name.casefold() == "tccs" else storage)
            value.library_root_source = value.environment_override = "TCC_STORAGE_PATH"
        # Caminho relativo parte da pasta do aplicativo, nunca do diretório do atalho.
        value.library_root = str(self.resolve_root(value.library_root))
        self.last_load_warning = "\n".join(warnings)
        return value

    # ----------------------------------------------- configuração inicial
    @property
    def app_root(self):
        return self.path.parent.parent

    def resolve_root(self, value):
        """Endereço gravado como caminho absoluto, a partir da pasta do aplicativo."""
        path = Path(value)
        return path if path.is_absolute() else (self.app_root / path).absolute()

    def same_root(self, first, second):
        return os.path.normcase(str(self.resolve_root(first))) == os.path.normcase(str(self.resolve_root(second)))

    def stored_value(self, root):
        """App/Library é gravada como caminho relativo, válido por UNC ou unidade mapeada."""
        return self.default_library_root.name if self.same_root(root, self.default_library_root) else str(root)

    def require_reachable(self):
        """Confirma que a pasta do aplicativo responde antes de concluir que não há configuração."""
        try:
            next(os.scandir(self.app_root), None)
        except OSError as error:
            raise RuntimeError("Não foi possível ler a pasta do aplicativo (rede ou permissão).") from error

    def configuration_lock(self):
        """Lock entre estações da configuração de implantação."""
        reject_links(self.path)
        return shared_file_lock(self.path, retries=300)

    def require_unconfigured(self):
        """Chamar sob configuration_lock: outra estação pode ter concluído antes."""
        state = self.load().deployment_state
        if state == "configurada":
            raise SetupAlreadyCompleted("Outra estação concluiu a configuração inicial. O endereço definido por ela será usado.")
        if state == "invalida":
            raise SetupError("O arquivo App/Data/settings.json está corrompido. Solicite suporte; nada foi alterado.")

    def deployment_record(self):
        """Registro de instalação, None se nunca existiu. Ilegível conta como já configurada."""
        path = self.path.with_name(RECORD_NAME)
        reject_links(path)
        if not strict_exists(path):
            return None
        try:
            raw = json.loads(read_shared_text(path))
            if isinstance(raw, dict) and raw.get("estado") in {IN_PROGRESS, CONFIGURED, INITIALIZED} and isinstance(raw.get("library_root"), str):
                return raw
        except (ValueError, UnicodeDecodeError):
            pass
        return {"estado": UNREADABLE, "library_root": ""}

    def write_record(self, state, root):
        path = self.path.with_name(RECORD_NAME)
        reject_links(path)
        atomic_write_json(path, {"version": 1, "estado": state, "library_root": self.stored_value(root)})

    def mark_initialized(self, root):
        """Registra que a biblioteca já tem administrador (melhor esforço: App pode ser somente leitura)."""
        try:
            self.write_record(INITIALIZED, root)
        except (OSError, ValueError):
            pass

    def write_root(self, library_root):
        """Grava só o endereço, preservando as demais chaves. Chamar sob configuration_lock."""
        raw = {}
        if strict_exists(self.path):
            try:
                loaded = json.loads(read_shared_text(self.path))
                raw = loaded if isinstance(loaded, dict) else {}
            except (ValueError, UnicodeDecodeError):
                raw = {}
        raw["library_root"] = library_root
        atomic_write_json(self.path, raw)

    def can_write(self):
        """Testa a escrita em App/Data sem deixar arquivos."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            probe = self.path.with_name(f".tcc-write-test-{uuid.uuid4().hex}.tmp")
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return True
        except OSError:
            return False

    def save_library_root(self, library_root, initialized=False):
        """Altera só o endereço da biblioteca, preservando as demais chaves.

        ``initialized`` indica que o destino já é uma biblioteca com administrador.
        """
        library_root = str(library_root or "").strip()
        if not library_root:
            raise ValueError("Informe a pasta raiz.")
        if not self.can_write():
            raise DeploymentConfigReadOnly(
                "A pasta do aplicativo é somente leitura neste computador. O endereço da biblioteca NÃO foi alterado. "
                f"O responsável pela implantação deve editar {self.path.name} na pasta Data do aplicativo.")
        with self.configuration_lock():
            self.write_root(library_root)
            try:
                self.write_record(INITIALIZED if initialized else CONFIGURED, library_root)
            except OSError:
                pass  # o endereço já foi gravado; o registro só reforça as proteções da abertura

    def save(self, settings):
        """Gravação completa do settings.json antigo (ferramentas de implantação e testes)."""
        if not self.can_write():
            raise DeploymentConfigReadOnly("A pasta do aplicativo é somente leitura; a configuração não foi salva.")
        reject_links(self.path)
        with shared_file_lock(self.path):
            atomic_write_json(self.path, {
                "library_root": settings.library_root,
                "viewer_cache_size": settings.viewer_cache_size,
                "capture_protection_enabled": settings.capture_protection_enabled,
            })


    @staticmethod
    def _infer_legacy_root(raw):
        """Deduz a raiz única a partir de ``storage_root`` antigo; "" quando não há certeza."""
        storage = str(raw.get("storage_root") or "").strip()
        if not storage:
            return ""
        path = Path(storage)
        if path.name.casefold() in {"tccs", "documents"}:
            return str(path.parent)
        return ""

    @staticmethod
    def test_storage(path, require_write=False):
        root = Path(path)
        result = {"exists": root.is_dir(), "readable": False, "writable": None, "pdf_count": 0}
        if not result["exists"]:
            return result
        try:
            result["pdf_count"] = SettingsService._count_limited(root.rglob("*.pdf"), SettingsService.MAX_STORAGE_SCAN)
            result["readable"] = True
        except OSError:
            pass
        if require_write:
            probe = root / f".tcc-write-test-{uuid.uuid4().hex}.tmp"
            try:
                probe.write_text("ok", encoding="utf-8")
                probe.unlink()
                result["writable"] = True
            except OSError:
                result["writable"] = False
                try: probe.unlink(missing_ok=True)
                except OSError: pass
        return result

    @staticmethod
    def _count_limited(items, limit):
        count = 0
        for count, _item in enumerate(items, 1):
            if count > limit:
                return f"mais de {limit}"
        return count

    @staticmethod
    def test_shared_data(path):
        root = Path(path); result = {"exists": root.exists(), "readable": False, "writable": False, "users_accessible": False, "logs_accessible": False}
        try:
            root.mkdir(parents=True, exist_ok=True); result["exists"] = True
            list(root.iterdir()); result["readable"] = True
            probe = root / f".tcc-shared-test-{uuid.uuid4().hex}.tmp"; probe.write_text("ok", encoding="utf-8"); probe.unlink(); result["writable"] = True
            users = root / "users.json"; result["users_accessible"] = not users.exists() or users.is_file()
            logs = root / "logs"; logs.mkdir(exist_ok=True); result["logs_accessible"] = logs.is_dir()
        except OSError: pass
        return result

    @staticmethod
    def test_library_root(path):
        """Leitura e escrita efetivas por pasta, para a tela Configurações.

        Cada teste cria e remove um arquivo próprio: permissões NTFS/SMB só são
        conhecidas tentando a operação com a identidade Windows atual.
        """
        paths = LibraryPaths(path)
        result = {name: {"readable": False, "writable": False} for name in ("root", "entry", "tccs", "logs", "accounts", "data")}
        mapping = {
            "root": paths.library_root,
            "entry": paths.entry_root,
            "tccs": paths.tcc_root,
            "logs": paths.logs_root,
            "accounts": paths.accounts_root,
            "data": paths.data_root,
        }
        for name, folder in mapping.items():
            try:
                reject_links(folder)
                next(folder.iterdir(), None)
                result[name]["readable"] = True
            except (OSError, ValueError):
                continue
            probe = folder / f".tcc-write-test-{uuid.uuid4().hex}.tmp"
            created = False
            try:
                with probe.open("x", encoding="utf-8") as stream:
                    created = True
                    stream.write("ok")
                probe.unlink()
                result[name]["writable"] = True
            except OSError:
                try:
                    if created:
                        probe.unlink(missing_ok=True)
                except OSError:
                    pass
        result["ok"] = all(value["readable"] and value["writable"] for value in result.values())
        return result


class SharedSettingsService:
    """Preferências administrativas comuns a todas as estações, em Dados/.

    Somente a equipe autorizada deve gravar em Dados/ (ACL do Windows); alunos
    apenas leem. A exigência de ADMIN aqui é regra do aplicativo, não barreira do
    sistema de arquivos.
    """
    FILE_NAME = "app_settings.json"

    def __init__(self, data_root, logger=None):
        self.path = Path(data_root).absolute() / self.FILE_NAME
        self.logger = logger
        self.last_warning = ""

    def apply(self, settings):
        """Sobrepõe as preferências compartilhadas. Nunca impede a abertura do aplicativo."""
        warnings = []
        try:
            if not strict_exists(self.path):
                self.last_warning = ""
                return settings
            raw = json.loads(read_shared_text(self.path))
            if not isinstance(raw, dict):
                raise ValueError
        except (OSError, ValueError, UnicodeDecodeError):
            self.last_warning = "As preferências compartilhadas (Dados/app_settings.json) não puderam ser lidas; foram mantidos os valores locais."
            return settings
        if "viewer_cache_size" in raw:
            settings.viewer_cache_size = _cache_size(raw["viewer_cache_size"], warnings)
        if "capture_protection_enabled" in raw:
            settings.capture_protection_enabled = _capture_flag(raw["capture_protection_enabled"], warnings)
        if "inactivity_minutes" in raw:
            settings.inactivity_minutes = _inactivity(raw["inactivity_minutes"], warnings)
        settings.preferences_source = "Dados/app_settings.json"
        self.last_warning = "\n".join(warnings)
        return settings

    def save(self, settings, session):
        """Grava as preferências (somente ADMIN) e registra a alteração no histórico."""
        if getattr(session, "role", None) != "ADMIN":
            raise PermissionError("Somente administradores podem alterar as preferências compartilhadas.")
        values = {"version": 1, "viewer_cache_size": _cache_size(settings.viewer_cache_size, []),
                  "capture_protection_enabled": bool(settings.capture_protection_enabled),
                  "inactivity_minutes": _inactivity(getattr(settings, "inactivity_minutes", 20), [])}
        reject_links(self.path)
        try:
            with shared_file_lock(self.path):
                atomic_write_json(self.path, values)
        except PermissionError as error:
            raise PermissionError("Sem permissão para gravar em Dados/. As preferências não foram salvas.") from error
        if self.logger:
            self.logger.event("SHARED_SETTINGS_CHANGED", details=f"viewer_cache_size={values['viewer_cache_size']}; capture_protection_enabled={values['capture_protection_enabled']}; inactivity_minutes={values['inactivity_minutes']}")
        return values
