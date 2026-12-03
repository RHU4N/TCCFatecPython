"""Recuperação offline da senha administrativa com chave criptográfica.

- A chave nasce na configuração inicial ou é gerada por um ADMIN em
  Configurações e aparece UMA vez, para ser guardada fora do aplicativo.
- Contas/admin_recovery.json guarda somente PBKDF2-HMAC-SHA256 e salt de 16
  bytes, sob a mesma ACL de admins.json. A chave tem 120 bits (24 símbolos).
- O resgate exige o e-mail de um ADMIN ativo E a chave. A chave usada é
  trocada na mesma operação; chaves, hashes e senhas nunca vão ao histórico.
- ALCANCE: a chave é da INSTALAÇÃO (uma por biblioteca), não de uma conta: com
  ela é possível redefinir a senha de QUALQUER administrador ativo informado.

Consistência entre admin_recovery.json e admins.json (Etapa 13). A troca da
senha e o consumo da chave ficam em arquivos diferentes, então o resgate usa
três fases, sob o lock da chave:
  A. grava a chave NOVA com a marca "pending" (op_id, usuário, password_changed_at
     esperado e o hash da chave antiga): a chave antiga deixa de ser a ativa;
  B. troca a senha em admins.json conferindo password_changed_at;
  C. remove a marca "pending".
Uma interrupção entre as fases é reconciliada na próxima leitura:
  - senha NÃO trocada (password_changed_at igual ao esperado): a operação pode
    ser retomada com a chave antiga — ela ainda não foi consumida;
  - senha trocada: a chave antiga está consumida. Se a chave nova não chegou a
    ser exibida (interrupção entre B e C), ela é desativada; quem acabou de
    definir a senha entra e gera outra chave em Configurações.
Falha de escrita na fase B (exceção) restaura o registro anterior.

Não altere a ordem das fases sem os testes de interrupção em cada ponto.
"""
import json
import os
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path

from src.services.authentication import LocalAuthenticationProvider
from src.services.identity import mask_identifier, normalize_email, validate_new_password
from src.services.login_throttle import LoginThrottle
from src.storage.path_safety import reject_links
from src.storage.shared_file import read_shared_text, atomic_write_json, shared_file_lock, strict_exists

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 32 símbolos, sem 0/O/1/I
KEY_LENGTH = 24  # 32^24 = 2^120 bits de entropia
ADMIN_RECOVERY_SCOPE = "ADMIN_RECOVERY"
GENERIC_FAILURE = (
    "Não foi possível recuperar o acesso administrativo com os dados informados. "
    "Confira o e-mail e a chave de recuperação, ou acione o procedimento local autorizado pela TI."
)


def generate_admin_recovery_key() -> str:
    """Chave aleatória em grupos de quatro, sem caracteres que se confundem."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(KEY_LENGTH))
    return "-".join(raw[index:index + 4] for index in range(0, KEY_LENGTH, 4))


def normalize_recovery_key(value) -> str:
    """Ignora hífens, espaços e caixa digitados pelo usuário."""
    return "".join(character for character in str(value or "").upper() if character.isalnum())


class AdminRecoveryService:
    """Cria, troca e resgata a chave administrativa da instalação.

    ``clock`` e ``throttle`` são substituíveis para testes.
    """
    def __init__(self, users, logger=None, throttle=None, clock=None):
        self.users = users
        self.path = Path(users.admins_path).with_name(
            Path(users.admins_path).name.replace("admins.json", "admin_recovery.json")
        )
        self.logger = logger
        self.throttle = throttle or LoginThrottle()
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    # ----------------------------------------------------------------- store
    def _read_record(self):
        reject_links(self.path)
        if not strict_exists(self.path):
            return None
        raw = json.loads(read_shared_text(self.path))
        if not isinstance(raw, dict) or not raw.get("key_hash") or not raw.get("key_salt"):
            raise ValueError("O arquivo da chave de recuperação administrativa está inválido.")
        return raw

    def _build_record(self, actor_label="", reason="configured"):
        """(chave em claro, registro com hash). A chave em claro nunca é gravada."""
        plain_key = generate_admin_recovery_key()
        digest, salt = LocalAuthenticationProvider.hash_password(normalize_recovery_key(plain_key))
        record = {
            "version": 1,
            "key_id": str(uuid.uuid4()),
            "key_hash": digest,
            "key_salt": salt,
            "active": True,
            "created_at": self.clock().isoformat(),
            "created_by": str(actor_label or "Administrador")[:120],
            "rotated_reason": reason,
        }
        return plain_key, record

    def _write_record(self, record):
        reject_links(self.path)
        atomic_write_json(self.path, record)

    @staticmethod
    def _key_matches(normalized_key, holder):
        return bool(holder) and LocalAuthenticationProvider.verify_password(
            normalized_key, str(holder.get("key_hash") or ""), str(holder.get("key_salt") or ""))

    def _pending_consumed(self, pending):
        """True quando a senha do usuário da operação pendente já mudou."""
        user = self.users.get(str(pending.get("user_id") or ""))
        if user is None:
            return True  # conta removida: a operação não pode ser retomada
        return user.password_changed_at != str(pending.get("expected_changed_at") or "")

    def _reconcile(self, record):
        """Resolve uma operação interrompida. Chamar com o lock da chave."""
        pending = record.get("pending") if record else None
        if not isinstance(pending, dict):
            return record
        if not self._pending_consumed(pending):
            return record  # ainda retomável com a chave antiga
        finished = {key: value for key, value in record.items() if key != "pending"}
        if not pending.get("new_key_delivered"):
            # A chave nova nunca foi entregue a ninguém: desativá-la em vez de
            # manter ativa uma chave que ninguém conhece.
            finished.update(active=False, rotated_reason="interrupted_recovery")
        self._write_record(finished)
        self._event("ADMIN_RECOVERY_RECONCILED", targetUserId=pending.get("user_id"),
                    details="nova_chave_entregue=" + ("sim" if pending.get("new_key_delivered") else "nao"))
        return finished

    def _valid_key_holder(self, record, normalized_key):
        """Registro que aceita esta chave: a chave ativa ou, numa operação
        pendente ainda não consumida, somente a chave anterior."""
        if not record:
            return None
        pending = record.get("pending")
        if isinstance(pending, dict):
            if self._pending_consumed(pending):
                return None
            previous = pending.get("previous") or {}
            return previous if self._key_matches(normalized_key, previous) else None
        if record.get("active", True) and self._key_matches(normalized_key, record):
            return record
        return None

    def _event(self, event, **extra):
        if self.logger:
            try:
                self.logger.event(event, **extra)
            except Exception:
                pass

    @staticmethod
    def _actor_label(actor):
        return (
            getattr(actor, "nome", "")
            or getattr(actor, "email", "")
            or getattr(actor, "email_institucional", "")
            or getattr(actor, "ra", "")
            or "Administrador"
        )

    # ---------------------------------------------------------------- status
    def status(self):
        """Situação da chave para a tela Configurações, sem expor o registro."""
        try:
            record = self._read_record()
        except (OSError, json.JSONDecodeError, ValueError):
            return {"configured": False, "created_at": "", "rotated_reason": "", "corrupted": True}
        if not record or not record.get("active", True):
            reason = str((record or {}).get("rotated_reason") or "")
            return {"configured": False, "created_at": "", "rotated_reason": reason, "corrupted": False}
        pending = record.get("pending")
        if isinstance(pending, dict):
            if self._pending_consumed(pending) and not pending.get("new_key_delivered"):
                # Recuperação interrompida depois da troca de senha: a chave nova
                # nunca foi entregue; é preciso gerar outra em Configurações.
                return {"configured": False, "created_at": "", "rotated_reason": "interrupted_recovery", "corrupted": False}
            return {"configured": True, "created_at": str(record.get("created_at") or ""),
                    "rotated_reason": "pending_recovery", "corrupted": False, "pending": True}
        return {
            "configured": True,
            "created_at": str(record.get("created_at") or ""),
            "rotated_reason": str(record.get("rotated_reason") or ""),
            "corrupted": False,
        }

    # ---------------------------------------------------- bootstrap / rotate
    def initialize_on_bootstrap(self, admin_user):
        """Cria a primeira chave, uma única vez, na instalação nova."""
        plain_key, record = self._build_record(self._actor_label(admin_user), reason="bootstrap")
        reject_links(self.path)
        try:
            with shared_file_lock(self.path):
                self._write_record(record)
        except PermissionError as error:
            raise PermissionError(
                "Sem permissão para gravar a chave administrativa em Contas/. "
                "Use uma conta Windows autorizada."
            ) from error
        self._event("ADMIN_RECOVERY_KEY_CREATED", targetUserId=getattr(admin_user, "id", None), details="motivo=bootstrap")
        return plain_key

    def rotate(self, session):
        """Configura ou substitui a chave (somente ADMIN). Devolve a chave em claro."""
        if getattr(session, "role", None) != "ADMIN":
            self._event("BLOCKED_ACTION", action="ADMIN_RECOVERY_KEY_ROTATE")
            raise PermissionError("Somente administradores podem configurar ou substituir a chave de recuperação.")
        reject_links(self.path)
        try:
            with shared_file_lock(self.path):
                try:
                    existed = self._read_record() is not None
                except (json.JSONDecodeError, ValueError):
                    existed = True
                    # Nunca descartar silenciosamente: o arquivo ilegível fica preservado.
                    backup = self.path.with_name(f"admin_recovery.ilegivel-{self.clock():%Y%m%d%H%M%S}.json")
                    try:
                        os.replace(self.path, backup)
                    except OSError:
                        pass
                plain_key, record = self._build_record(self._actor_label(session), reason="manual_rotation" if existed else "configured")
                self._write_record(record)
        except PermissionError as error:
            raise PermissionError(
                "Sem permissão para gravar em Contas/. Use a conta Windows autorizada da biblioteca."
            ) from error
        event = "ADMIN_RECOVERY_KEY_ROTATED" if existed else "ADMIN_RECOVERY_KEY_CREATED"
        self._event(event, targetUserId=getattr(session, "user_id", None))
        return plain_key

    # ---------------------------------------------------------------- redeem
    def redeem(self, email, recovery_key, new_password, confirmation):
        """Confere e-mail e chave, redefine a senha e troca a chave.

        Devolve (conta, nova chave). A nova chave é None quando a senha mudou, mas a
        última fase não pôde ser gravada. Falhas têm uma mensagem única.
        """
        validate_new_password(new_password, confirmation)
        raw_email = str(email or "").strip()
        normalized_key = normalize_recovery_key(recovery_key)
        if not raw_email or not normalized_key:
            raise ValueError("Informe o e-mail administrativo e a chave de recuperação.")
        try:
            canonical_email = normalize_email(raw_email)
        except ValueError:
            canonical_email = raw_email.casefold()
        self.throttle.check(ADMIN_RECOVERY_SCOPE, canonical_email)
        masked = mask_identifier(canonical_email)

        user = self.users.find_admin(canonical_email) if "@" in canonical_email else None
        try:
            record = self._read_record()
        except (OSError, json.JSONDecodeError, ValueError):
            record = None

        def fail(reason=""):
            delay = self.throttle.failure(ADMIN_RECOVERY_SCOPE, canonical_email)
            self._event("ADMIN_RECOVERY_FAILED", targetUserId=getattr(user, "id", None),
                        details=f"id={masked}" + (f"; motivo={reason}" if reason else "") + (f"; espera={delay}s" if delay else ""))
            return ValueError(GENERIC_FAILURE + (f" Aguarde {delay} segundos antes de tentar novamente." if delay else ""))

        # Verificação prévia sem lock (o custo do PBKDF2 fica fora da seção crítica).
        if record is not None and user is not None and user.active:
            holder = self._valid_key_holder(record, normalized_key)
        else:
            LocalAuthenticationProvider.hash_password(normalized_key)
            holder = None
        if holder is None:
            raise fail()

        try:
            with shared_file_lock(self.path):
                before = self._reconcile(self._read_record())
                holder = self._valid_key_holder(before, normalized_key)
                current = self.users.get(user.id)
                if holder is None or current is None or not current.active:
                    raise ValueError("chave ja utilizada")
                previous = {key: holder[key] for key in ("key_id", "key_hash", "key_salt") if key in holder}
                new_key, rotated = self._build_record(self._actor_label(current), reason="used_recovery")
                pending = {"op_id": str(uuid.uuid4()), "user_id": current.id,
                           "expected_changed_at": current.password_changed_at, "started_at": self.clock().isoformat(),
                           "previous": previous, "new_key_delivered": False}
                self._write_record({**rotated, "pending": pending})                  # fase A
                try:
                    self.users._set_password(current, new_password, must_change=False,
                                             expected_changed_at=pending["expected_changed_at"])  # fase B
                except BaseException:
                    self._write_record(before)  # a conta não mudou: a chave antiga volta a valer
                    raise
                try:
                    self._write_record(rotated)                                           # fase C
                except OSError:
                    # A senha já mudou, mas a marca "pending" ficou: a reconciliação
                    # desativará a chave nova. Ela não é entregue para não criar
                    # uma chave "válida" que deixará de valer.
                    new_key = None
        except PermissionError as error:
            raise PermissionError(
                "Sem permissão para atualizar a conta ou a chave administrativa em Contas/. "
                "Acione o procedimento local autorizado pela TI."
            ) from error
        except ValueError as error:
            raise fail("chave ja utilizada" if "utilizad" in str(error) else "conta alterada") from None

        self.throttle.success(ADMIN_RECOVERY_SCOPE, canonical_email)
        self._event("ADMIN_RECOVERY_COMPLETED", targetUserId=user.id)
        return current, new_key
