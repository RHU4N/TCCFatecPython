"""Conta local de aluno ou administrador."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


@dataclass
class User:
    """Conta gravada em JSON. A senha existe apenas como PBKDF2 e salt.

    ``account_store`` indica o arquivo de origem, define o perfil e nunca é
    gravado nem lido do JSON.
    """
    id: str
    ra: str = ""
    nome: str = ""
    email_institucional: str = ""
    role: str = "STUDENT"
    active: bool = True
    password_hash: str = ""
    password_salt: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    curso: str = ""
    # Etapa 03 (ausente em arquivos antigos): troca obrigatória após senha temporária
    # e momento da última troca, que garante o uso único dos códigos de recuperação.
    must_change_password: bool = False
    password_changed_at: str = ""
    account_store: str = field(default="", repr=False, compare=False)

    @property
    def display_name(self):
        return self.nome or self.email_institucional or self.ra or ("Administrador" if self.role == "ADMIN" else "Usuário")

    def to_dict(self):
        value = asdict(self)
        value.pop("account_store", None)
        return value

    @classmethod
    def from_dict(cls, value):
        """Lê a conta; valores inesperados sempre caem no caso mais restritivo."""
        if not isinstance(value, dict):
            raise ValueError("Conta deve conter um objeto JSON.")
        user = cls(**{key: raw for key, raw in value.items() if key in cls.__dataclass_fields__ and key != "account_store"})
        for name in ("id", "ra", "nome", "email_institucional", "password_hash", "password_salt", "created_at", "updated_at", "curso", "password_changed_at"):
            if not isinstance(getattr(user, name), str):
                raise ValueError("Um campo textual da conta está inválido.")
        if not isinstance(user.active, bool):
            user.active = False
        if not isinstance(user.must_change_password, bool):
            user.must_change_password = True  # na dúvida, a troca nunca é dispensada
        if user.role not in {"STUDENT", "ADMIN"}:
            user.role, user.active = "STUDENT", False
        return user

