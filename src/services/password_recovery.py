"""Recuperação assistida de senha com código de uso único (sem e-mail ou internet).

Fluxo: um ADMIN escolhe a conta e gera um código, exibido uma vez e entregue
pessoalmente. O usuário informa RA/e-mail, código e senha nova.

Armazenamento: Contas/recovery.json, ao lado de admins.json (gravado só pela
equipe, lido por todos). Cada registro guarda o PBKDF2 do código, a conta, os
horários de emissão e validade e quem emitiu. Nunca o código.

Uso único sem dar escrita na área administrativa ao aluno: o código vale
apenas enquanto password_changed_at da conta for ANTERIOR à emissão. O
resgate troca a senha (e esse horário) sob o lock das contas, reconferindo o
valor, então uma segunda estação com o mesmo código é recusada. Emitir outro
código substitui o anterior; cancelar o remove.

Limite conhecido: quem tem escrita Windows em Contas/students já pode alterar
contas de alunos diretamente. Este fluxo não cria um caminho mais fraco e
nunca concede ADMIN.
"""
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.services.authentication import LocalAuthenticationProvider
from src.services.identity import mask_identifier, validate_new_password
from src.services.login_throttle import LoginThrottle
from src.storage.path_safety import reject_links
from src.storage.shared_file import read_shared_text, atomic_write_json, shared_file_lock, strict_exists

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sem 0/O/1/I: é lido em voz alta no balcão
CODE_LENGTH = 12  # 32^12 = 2^60 possibilidades, além da espera e da validade
VALIDITY = timedelta(hours=24)
RECOVERY_SCOPE = "RECOVERY"
GENERIC_FAILURE = "Não foi possível recuperar o acesso com os dados informados. Confira o RA/e-mail e o código, ou solicite um novo código à biblioteca."


def generate_code():
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(raw[index:index + 4] for index in range(0, CODE_LENGTH, 4))


def normalize_code(value):
    return "".join(character for character in str(value or "").upper() if character.isalnum())


def _parse(value):
    try:
        parsed = datetime.fromisoformat(str(value))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class PasswordRecovery:
    """Emissão, cancelamento e resgate de códigos. ``clock`` é substituível em testes."""
    def __init__(self, users, logger=None, throttle=None, clock=None):
        self.users = users
        self.path = Path(users.admins_path).with_name(Path(users.admins_path).name.replace("admins.json", "recovery.json"))
        self.logger = logger
        self.throttle = throttle or LoginThrottle()
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    # ----------------------------------------------------------------- store
    def _read(self):
        reject_links(self.path)
        if not strict_exists(self.path):
            return []
        raw = json.loads(read_shared_text(self.path))
        if not isinstance(raw, dict) or not isinstance(raw.get("tickets"), list):
            raise ValueError("O registro de recuperações está inválido. Gere um novo código.")
        return [ticket for ticket in raw["tickets"] if isinstance(ticket, dict) and isinstance(ticket.get("user_id"), str)]

    def _write(self, tickets):
        reject_links(self.path)
        atomic_write_json(self.path, {"version": 1, "tickets": tickets})

    def _event(self, event, **extra):
        if self.logger:
            try:
                self.logger.event(event, **extra)
            except Exception:
                pass

    @staticmethod
    def _require_admin(session):
        if getattr(session, "role", None) != "ADMIN":
            raise PermissionError("Somente a administração pode gerar ou cancelar códigos de recuperação.")

    def _is_live(self, ticket, user, now):
        """Dentro da validade e emitido depois da última troca de senha da conta."""
        expires, issued, changed = _parse(ticket.get("expires_at")), _parse(ticket.get("issued_at")), _parse(user.password_changed_at)
        if not expires or not issued or now >= expires:
            return False
        return changed is None or changed < issued

    # ------------------------------------------------------------ administration
    def issue(self, user_id, session):
        """Devolve (código, validade). O código aparece uma vez e nunca é gravado."""
        self._require_admin(session)
        user = self.users.get(user_id)
        if user is None:
            raise ValueError("Usuário não encontrado. Atualize a lista.")
        if not user.active:
            raise ValueError("A conta está inativa. Ative-a antes de gerar um código de recuperação.")
        code = generate_code()
        digest, salt = LocalAuthenticationProvider.hash_password(normalize_code(code))
        now = self.clock()
        issuer = getattr(session, "nome", "") or getattr(session, "email", "") or "Administrador"
        ra_suffix = f" ({session.ra})" if getattr(session, "ra", "") else ""
        ticket = {"id": str(uuid.uuid4()), "user_id": user.id, "code_hash": digest, "code_salt": salt,
                  "issued_at": now.isoformat(), "expires_at": (now + VALIDITY).isoformat(),
                  "issued_by": f"{issuer}{ra_suffix}".strip()}
        reject_links(self.path)
        try:
            with shared_file_lock(self.path):
                tickets = [item for item in self._read() if item["user_id"] != user.id]  # substitui o código anterior
                self._write(tickets + [ticket])
        except PermissionError as error:
            raise PermissionError("Sem permissão para gravar em Contas/. Use a conta Windows autorizada da biblioteca.") from error
        self._event("PASSWORD_RECOVERY_ISSUED", targetUserId=user.id, details=f"expira={ticket['expires_at']}")
        return code, ticket["expires_at"]

    def cancel(self, user_id, session):
        """Remove o código da conta; False quando não havia."""
        self._require_admin(session)
        reject_links(self.path)
        with shared_file_lock(self.path):
            tickets = self._read()
            remaining = [item for item in tickets if item["user_id"] != user_id]
            if len(remaining) == len(tickets):
                return False
            self._write(remaining)
        self._event("PASSWORD_RECOVERY_CANCELLED", targetUserId=user_id)
        return True

    def pending(self, users=None):
        """{conta: validade} dos códigos ainda utilizáveis, para a tela Usuários."""
        try:
            tickets = self._read()
        except (OSError, ValueError):
            return {}
        now = self.clock()
        by_id = {user.id: user for user in (users if users is not None else self.users.list())}
        return {ticket["user_id"]: ticket["expires_at"] for ticket in tickets
                if ticket["user_id"] in by_id and self._is_live(ticket, by_id[ticket["user_id"]], now)}

    # ------------------------------------------------------------------ redeem
    def redeem(self, identifier, code, new_password, confirmation):
        """Consome o código e define a senha nova. As falhas são deliberadamente genéricas."""
        validate_new_password(new_password, confirmation)
        self.throttle.check(RECOVERY_SCOPE, identifier)
        masked = mask_identifier(identifier)
        user = self.users.find(identifier)
        ticket = None
        try:
            tickets = self._read()
        except (OSError, ValueError):
            tickets = []
        if user is not None:
            ticket = next((item for item in tickets if item["user_id"] == user.id), None)
        live = user is not None and user.active and ticket is not None and self._is_live(ticket, user, self.clock())
        normal_code = normalize_code(code)
        if live:
            valid = LocalAuthenticationProvider.verify_password(normal_code, ticket.get("code_hash", ""), ticket.get("code_salt", ""))
        else:
            LocalAuthenticationProvider.hash_password(normal_code)
            valid = False
        if not valid:
            delay = self.throttle.failure(RECOVERY_SCOPE, identifier)
            self._event("PASSWORD_RECOVERY_FAILED", details=f"id={masked}" + (f"; espera={delay}s" if delay else ""))
            raise ValueError(GENERIC_FAILURE + (f" Aguarde {delay} segundos antes de tentar novamente." if delay else ""))
        try:
            # Reconferido sob o lock das contas: só uma estação consome o código.
            self.users._set_password(user, new_password, must_change=False, expected_changed_at=user.password_changed_at,
                                     minimum_change=_parse(ticket["issued_at"]))
        except ValueError:
            self._event("PASSWORD_RECOVERY_FAILED", targetUserId=user.id, details=f"id={masked}; motivo=código já utilizado")
            raise ValueError(GENERIC_FAILURE) from None
        self.throttle.success(RECOVERY_SCOPE, identifier)
        try:
            # Limpeza de melhor esforço (o aluno em geral não grava aqui): o código já morreu
            # porque password_changed_at avançou.
            with shared_file_lock(self.path, retries=3):
                self._write([item for item in self._read() if item != ticket])
        except (OSError, ValueError, TimeoutError):
            pass
        self._event("PASSWORD_RECOVERY_COMPLETED", targetUserId=user.id)
        return user
