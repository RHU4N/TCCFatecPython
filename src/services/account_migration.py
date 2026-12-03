"""Migração explícita e não destrutiva do antigo users.json compartilhado.

O operador precisa antes proteger Contas/ e admins.json com as ACLs do
servidor, revisar o plano e escolher cada administrador por ID. Um perfil
marcado no arquivo antigo nunca concede privilégio, nem durante a migração.
"""
import hashlib
import json

from src.models.user import User
from src.services.identity import normalize_email, normalize_admin_identifier
from src.storage.path_safety import reject_links


def _snapshot(repository):
    """(SHA-256, linhas) do arquivo antigo, com IDs presentes e únicos."""
    reject_links(repository.path)
    data = repository.path.read_bytes()
    rows = json.loads(data.decode("utf-8-sig"))
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("O arquivo legado deve conter uma lista de contas.")
    identifiers = [row.get("id") for row in rows]
    if any(not isinstance(value, str) or not value for value in identifiers) or len(set(identifiers)) != len(identifiers):
        raise ValueError("O legado possui IDs ausentes ou duplicados. Revise-o antes de migrar.")
    return hashlib.sha256(data).hexdigest(), rows


def legacy_account_plan(repository):
    """Plano para revisão humana, sem hashes, salts ou senhas."""
    digest, rows = _snapshot(repository)
    # Nunca mostrar hashes, salts ou senhas no plano.
    return {"source_sha256": digest, "accounts": [
        {key: row.get(key, "") for key in ("id", "ra", "nome", "email_institucional", "role", "active")}
        for row in rows
    ]}


def migrate_legacy_accounts(repository, admin_ids, expected_sha256, confirmation):
    """Copia as contas revisadas se o arquivo ainda for o do plano. Nunca apaga a origem."""
    if confirmation != "MIGRAR_CONTAS" or not expected_sha256:
        raise ValueError("Revise o plano, informe seu SHA-256 e confirme com MIGRAR_CONTAS.")
    selected = set(admin_ids)
    with repository._write_lock(administrative=True):
        digest, rows = _snapshot(repository)
        if digest != expected_sha256:
            raise ValueError("O legado mudou desde a revisão. Gere e confira um novo plano.")
        if not selected.issubset({row["id"] for row in rows}):
            raise ValueError("Um ID de administrador selecionado não existe no plano.")
        admins, students = repository._admins(), repository._students()
        proposed_admins, proposed_students = list(admins), list(students)
        skipped = []
        for row in rows:
            ident = row["id"]
            administrative = ident in selected
            if row.get("role") == "ADMIN" and not administrative:
                skipped.append(ident)
                continue
            user = User.from_dict(row)
            user.role = "ADMIN" if administrative else "STUDENT"
            user.account_store = "admin" if administrative else "student"
            user.ra = normalize_admin_identifier(user.ra) if administrative else repository._ra(user.ra)
            user.email_institucional = normalize_email(user.email_institucional)
            try:
                if len(bytes.fromhex(user.password_hash)) != 32 or len(bytes.fromhex(user.password_salt)) != 16:
                    raise ValueError
            except (ValueError, TypeError):
                raise ValueError("Uma conta não possui PBKDF2/salt compatível. Não foi realizada migração.") from None
            target = proposed_admins if administrative else proposed_students
            if any(item.id == ident for item in target):
                # Ao repetir, não sobrescreve mudanças já feitas no destino.
                continue
            if repository._identity_exists(proposed_admins + proposed_students, user.ra, user.email_institucional, exclude_id=ident):
                raise ValueError("Há RA/e-mail duplicado após normalização. Revise antes de migrar.")
            target.append(user)
        if not any(user.active for user in proposed_admins):
            raise ValueError("Selecione ao menos um administrador ativo revisado.")
        identities, identifiers = set(), set()
        for user in proposed_admins + repository._visible_students(proposed_admins, proposed_students):
            keys = repository._identities(user)
            if user.id in identifiers or identities.intersection(keys):
                raise ValueError("Há IDs ou RA/e-mail duplicados após normalização. Revise antes de migrar.")
            identifiers.add(user.id)
            identities.update(keys)
        existed = repository.students_path.exists()
        repository._write(repository.students_path, proposed_students)
        try:
            repository._write(repository.admins_path, proposed_admins)
        except Exception:
            if existed:
                repository._write(repository.students_path, students)
            else:
                reject_links(repository.students_path)
                repository.students_path.unlink()
            raise
        return {"source_sha256": digest, "admins": len(proposed_admins), "students": len(proposed_students), "unapproved_legacy_admin_ids": skipped}
