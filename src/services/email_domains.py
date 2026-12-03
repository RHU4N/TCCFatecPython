"""Domínios aceitos no e-mail dos alunos, mantidos pelo ADMIN em Dados/.

Guarda só a parte após o @. A comparação é exata: subdomínios nunca são
deduzidos. Arquivo ausente indica instalação nova e usa o padrão documentado;
arquivo inválido ou ilegível bloqueia o cadastro em vez de aceitar qualquer
domínio. A ACL de Dados/ deve permitir escrita só à equipe autorizada: a
exigência de perfil abaixo não é barreira do sistema de arquivos.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from src.services.identity import email_domain, normalize_email, normalize_email_domain
from src.storage.path_safety import reject_links
from src.storage.shared_file import read_shared_text, atomic_write_json, shared_file_lock, strict_exists

DEFAULT_DOMAINS = ("aluno.cps.sp.gov.br",)
FILE_NAME = "allowed_email_domains.json"


class EmailDomainPolicyUnavailable(ValueError):
    """A lista existe, mas não pôde ser lida; o cadastro fica bloqueado."""
    pass


class EmailDomainPolicy:
    """Lista de domínios com inclusão, edição e ativação por ADMIN."""
    def __init__(self, path, logger=None):
        self.path = Path(path).absolute()
        self.logger = logger

    @classmethod
    def for_data_root(cls, data_root, logger=None):
        return cls(Path(data_root) / FILE_NAME, logger)

    # ---------- reading
    def _read(self):
        reject_links(self.path)
        try:
            if not strict_exists(self.path):
                now = datetime.now(timezone.utc).isoformat()
                return [{"domain": value, "active": True, "created_at": now, "updated_at": now, "updated_by": "padrão"} for value in DEFAULT_DOMAINS], False
            raw = json.loads(read_shared_text(self.path))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as error:
            raise EmailDomainPolicyUnavailable("A lista de domínios de e-mail não pôde ser lida. Novos cadastros estão suspensos; procure a biblioteca.") from error
        rows = raw.get("domains") if isinstance(raw, dict) else None
        if not isinstance(rows, list):
            raise EmailDomainPolicyUnavailable("A lista de domínios de e-mail está inválida. Novos cadastros estão suspensos; procure a biblioteca.")
        clean, seen = [], set()
        for row in rows:
            try:
                domain = normalize_email_domain(row.get("domain"))
                if domain in seen or not isinstance(row.get("active"), bool):
                    raise ValueError
            except (AttributeError, ValueError):
                raise EmailDomainPolicyUnavailable("A lista de domínios de e-mail está inválida. Novos cadastros estão suspensos; procure a biblioteca.") from None
            seen.add(domain)
            clean.append({"domain": domain, "active": row["active"], "created_at": str(row.get("created_at", "")),
                          "updated_at": str(row.get("updated_at", "")), "updated_by": str(row.get("updated_by", ""))})
        return clean, True

    def list(self):
        return self._read()[0]

    def is_persisted(self):
        return self._read()[1]

    def active_domains(self):
        return [row["domain"] for row in self.list() if row["active"]]

    def require_allowed(self, email):
        """Devolve o e-mail normalizado se o domínio estiver ativo; senão, ValueError."""
        normalized = normalize_email(email)
        domains = self.active_domains()
        if not normalized:
            raise ValueError("Informe o e-mail institucional.")
        if email_domain(normalized) not in domains:
            allowed = ", ".join("@" + value for value in domains) or "nenhum domínio ativo"
            raise ValueError(f"Use um e-mail institucional de domínio autorizado ({allowed}). O cadastro não comprova que o e-mail existe.")
        return normalized

    # ---------- administrative mutations
    @staticmethod
    def _require_admin(session):
        if getattr(session, "role", None) != "ADMIN":
            raise PermissionError("Somente administradores podem alterar os domínios de e-mail.")

    def _mutate(self, session, change, event, domain):
        self._require_admin(session)
        reject_links(self.path)
        with shared_file_lock(self.path):
            rows, _persisted = self._read()
            change(rows)
            if not any(row["active"] for row in rows):
                raise ValueError("Mantenha ao menos um domínio ativo; sem ele nenhum aluno consegue criar acesso.")
            reject_links(self.path)
            atomic_write_json(self.path, {"version": 1, "domains": rows})
        if self.logger:
            self.logger.event(event, details=f"domain={domain}")
        return rows

    def _stamp(self, row, session):
        row["updated_at"] = datetime.now(timezone.utc).isoformat()
        row["updated_by"] = f"{getattr(session, 'nome', '')} ({getattr(session, 'ra', '')})".strip()

    @staticmethod
    def _find(rows, domain):
        for row in rows:
            if row["domain"] == domain:
                return row
        raise ValueError("Domínio não encontrado. Atualize a lista.")

    def add(self, value, session):
        domain = normalize_email_domain(value)
        def change(rows):
            if any(row["domain"] == domain for row in rows):
                raise ValueError("Este domínio já está cadastrado.")
            row = {"domain": domain, "active": True, "created_at": datetime.now(timezone.utc).isoformat()}
            self._stamp(row, session)
            rows.append(row)
            rows.sort(key=lambda item: item["domain"])
        self._mutate(session, change, "EMAIL_DOMAIN_ADDED", domain)
        return domain

    def update(self, old_value, new_value, session):
        old, new = normalize_email_domain(old_value), normalize_email_domain(new_value)
        def change(rows):
            row = self._find(rows, old)
            if new != old and any(item["domain"] == new for item in rows):
                raise ValueError("Este domínio já está cadastrado.")
            row["domain"] = new
            self._stamp(row, session)
            rows.sort(key=lambda item: item["domain"])
        self._mutate(session, change, "EMAIL_DOMAIN_UPDATED", f"{old}->{new}")
        return new

    def set_active(self, value, active, session):
        domain = normalize_email_domain(value)
        def change(rows):
            row = self._find(rows, domain)
            row["active"] = bool(active)
            self._stamp(row, session)
        self._mutate(session, change, "EMAIL_DOMAIN_ENABLED" if active else "EMAIL_DOMAIN_DISABLED", domain)
        return domain

    def remove(self, value, session):
        domain = normalize_email_domain(value)
        def change(rows):
            rows.remove(self._find(rows, domain))
        self._mutate(session, change, "EMAIL_DOMAIN_REMOVED", domain)
        return domain
