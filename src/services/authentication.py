"""Autenticação offline, derivação local e sessões com papel da autoridade persistida."""

import hashlib
import hmac
import os
import platform
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock

from src.services.identity import normalize_ra, normalize_email, normalize_admin_identifier
from src.services.login_throttle import LoginThrottle

ITERATIONS = 310_000
ADMIN_SCOPE, STUDENT_SCOPE = "ADMIN", "STUDENT"


@dataclass
class SessionContext:
    """Sessão da estação, somente em memória.

    ``computer_name`` é o nome do computador que executa o processo. Não há
    arquivo de sessão, portanto estações diferentes são independentes.
    """
    session_id: str
    user_id: str
    ra: str
    nome: str
    email: str
    role: str
    computer_name: str
    login_time: str
    must_change_password: bool = False

    @property
    def display_name(self):
        return self.nome or self.email or self.ra or ("Administrador" if self.role == "ADMIN" else "Usuário")

    @classmethod
    def for_user(cls, user):
        """Cria a sessão a partir da conta já autenticada."""
        ra = (normalize_admin_identifier(user.ra) if str(user.ra or "").strip() else "") if user.role == "ADMIN" else normalize_ra(user.ra, max_length=64)
        return cls(str(uuid.uuid4()), user.id, ra, user.nome, normalize_email(user.email_institucional),
                   user.role, platform.node(), datetime.now(timezone.utc).isoformat(),
                   bool(getattr(user, "must_change_password", False)))


class AuthenticationProvider:
    """Contrato da autenticação local.

    Não há verificação externa (por exemplo, Microsoft Entra ID): ela exigiria
    registro de aplicativo pela TI do CPS. Todo e-mail local permanece
    "não verificado".
    """

    def authenticate(self, identifier, password):
        raise NotImplementedError


_DUMMY = {"lock": Lock(), "value": None}


def _dummy_credentials():
    # Mesmo custo de PBKDF2 para identificadores desconhecidos: o tempo de resposta
    # não revela se o RA ou e-mail tem conta.
    with _DUMMY["lock"]:
        if _DUMMY["value"] is None:
            _DUMMY["value"] = LocalAuthenticationProvider.hash_password(uuid.uuid4().hex)
        return _DUMMY["value"]


class LocalAuthenticationProvider(AuthenticationProvider):
    """Login offline com PBKDF2, comparação em tempo constante e espera progressiva."""
    def __init__(self, users, throttle=None):
        self.users = users
        self.throttle = throttle or LoginThrottle()

    @staticmethod
    def hash_password(password, salt=None):
        """(hash, salt) em hexadecimal. Alterar ITERATIONS invalida as senhas já gravadas,
        porque o número de iterações não é armazenado por conta.
        """
        salt = salt or os.urandom(16)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
        return digest.hex(), salt.hex()

    @staticmethod
    def verify_password(password, password_hash, salt):
        """Confere a senha; um hash ou salt ilegível conta como senha incorreta."""
        try:
            actual, _ = LocalAuthenticationProvider.hash_password(password, bytes.fromhex(salt))
            return hmac.compare_digest(actual, password_hash)
        except (TypeError, ValueError):
            return False

    def _verify(self, scope, identifier, password, finder):
        """Fluxo comum: espera, busca, conferência e registro da tentativa.

        Devolve a sessão ou None. Conta inativa e conta inexistente dão a mesma
        resposta, para não revelar quais identificadores existem.
        """
        # Gera LoginThrottled durante a espera; a senha nem é conferida, então tentar
        # nesse período não traz vantagem.
        self.throttle.check(scope, identifier)
        user = finder(identifier)
        if user is None:
            dummy_hash, dummy_salt = _dummy_credentials()
            self.verify_password(password, dummy_hash, dummy_salt)
            valid = False
        else:
            valid = self.verify_password(password, user.password_hash, user.password_salt) and user.active
        if not valid:
            self.last_failure_delay = self.throttle.failure(scope, identifier)
            return None
        self.throttle.success(scope, identifier)
        self.last_failure_delay = 0
        return SessionContext.for_user(user)

    def authenticate(self, identifier, password):
        """Entrada compatível com ferramentas internas que já conhecem o papel."""
        return self._verify(STUDENT_SCOPE, identifier, password, self.users.find)

    def authenticate_student(self, identifier, password):
        """A tela discente nunca cria uma sessão ADMIN."""
        def find_student(value):
            user = self.users.find(value)
            return user if user is not None and user.role == "STUDENT" else None

        return self._verify(STUDENT_SCOPE, identifier, password, find_student)

    def authenticate_admin(self, identifier, password):
        """Procura somente em Contas/admins.json."""
        return self._verify(ADMIN_SCOPE, identifier, password, self.users.find_admin)
