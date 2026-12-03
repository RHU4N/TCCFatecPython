"""Cadastro de cursos em Dados/courses.json (sem banco de dados).

Formato antigo: lista JSON de nomes. Versão 2:
{"version": 2, "courses": [{"id", "nome", "active", "aliases", "created_at", "updated_at"}]}

A identidade é o "id"; o nome exibido pode mudar. Os documentos mantêm o texto
do curso com que foram gravados: renomear NÃO altera metadata.json nem move
pastas. O nome antigo vira apelido e os registros históricos continuam
reconhecidos. Apelidos são só os digitados pelo ADMIN ou criados na
renomeação; equivalências entre cursos históricos nunca são deduzidas.
"""
import hashlib
import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from src.services.library_paths import normalize_text
from src.storage.path_safety import reject_links
from src.storage.shared_file import read_shared_text, atomic_write_json, shared_file_lock, strict_exists


class CourseConflict(ValueError):
    """O cadastro mudou em outra estação ou o nome já está em uso."""
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _legacy_id(name):
    # ID determinístico para a lista antiga: toda estação vê a mesma identidade antes
    # da primeira gravação administrativa.
    return "c-" + hashlib.sha256(normalize_text(name).encode("utf-8")).hexdigest()[:12]


def _clean_name(value):
    text = " ".join(str(value or "").split())
    if not text:
        raise ValueError("Informe o nome do curso.")
    if len(text) > 120:
        raise ValueError("O nome do curso pode ter no máximo 120 caracteres.")
    return text


class CourseCatalog:
    """Leitura e alteração do cadastro de cursos."""
    def __init__(self, path, logger=None):
        self.path = Path(path).absolute()
        self.logger = logger

    # ------------------------------------------------------------------ read
    def _read(self):
        reject_links(self.path)
        if not strict_exists(self.path):
            return [], "ausente"
        raw = json.loads(read_shared_text(self.path))
        if isinstance(raw, list):
            seen, rows = set(), []
            for value in raw:
                name = " ".join(str(value or "").split())
                if not name or normalize_text(name) in seen:
                    continue
                seen.add(normalize_text(name))
                rows.append({"id": _legacy_id(name), "nome": name, "active": True, "aliases": [], "created_at": "", "updated_at": ""})
            return rows, "legado"
        if not isinstance(raw, dict) or not isinstance(raw.get("courses"), list):
            raise ValueError("A lista de cursos está inválida. Consulte a biblioteca.")
        rows = []
        for item in raw["courses"]:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("active"), bool):
                raise ValueError("A lista de cursos está inválida. Consulte a biblioteca.")
            aliases = item.get("aliases") or []
            if not isinstance(aliases, list):
                raise ValueError("A lista de cursos está inválida. Consulte a biblioteca.")
            rows.append({"id": item["id"], "nome": _clean_name(item.get("nome")), "active": item["active"],
                         "aliases": [" ".join(str(alias).split()) for alias in aliases if str(alias).strip()],
                         "created_at": str(item.get("created_at", "")), "updated_at": str(item.get("updated_at", ""))})
        return rows, "v2"

    def list(self):
        return self._read()[0]

    def active_names(self):
        return sorted((row["nome"] for row in self.list() if row["active"]), key=normalize_text)

    def names(self):
        return sorted((row["nome"] for row in self.list()), key=normalize_text)

    @staticmethod
    def _keys(row):
        return {normalize_text(row["nome"]), *(normalize_text(alias) for alias in row["aliases"])}

    def resolve(self, value, rows=None):
        """Curso correspondente a um nome ou apelido (sem diferenciar caixa/acento), ou None."""
        key = normalize_text(value)
        if not key:
            return None
        for row in (rows if rows is not None else self.list()):
            if key in self._keys(row):
                return row
        return None

    def display_map(self):
        """{nome ou apelido normalizado: nome atual}, para apresentar o catálogo."""
        mapping = {}
        for row in self.list():
            for key in self._keys(row):
                mapping[key] = row["nome"]
        return mapping

    # ------------------------------------------------------------- mutation
    @staticmethod
    def _require_admin(session):
        if session is not None and getattr(session, "role", None) != "ADMIN":
            raise PermissionError("Somente administradores podem alterar cursos.")

    def _mutate(self, change, event, details, session):
        """Relê, altera e grava sob lock; preserva uma cópia da lista antiga."""
        self._require_admin(session)
        reject_links(self.path)
        with shared_file_lock(self.path, retries=100):
            rows, source = self._read()
            result = change(rows)
            if source == "legado":
                # Guarda uma única cópia da lista antiga antes de convertê-la.
                backup = self.path.with_name("courses.v1.backup.json")
                if not strict_exists(backup):
                    shutil.copy2(self.path, backup)
            atomic_write_json(self.path, {"version": 2, "courses": sorted(rows, key=lambda row: normalize_text(row["nome"]))})
        if self.logger:
            self.logger.event(event, details=details)
        return result

    def _ensure_unique(self, rows, names, exclude_id=None):
        for name in names:
            other = self.resolve(name, [row for row in rows if row["id"] != exclude_id])
            if other:
                raise CourseConflict(f"Já existe o curso \"{other['nome']}\" com este nome ou apelido.")

    @staticmethod
    def _find(rows, course_id, expected_updated_at=None):
        for row in rows:
            if row["id"] == course_id:
                if expected_updated_at is not None and row["updated_at"] != expected_updated_at:
                    raise CourseConflict("Este curso foi alterado em outro computador. Atualize a lista antes de salvar.")
                return row
        raise ValueError("Curso não encontrado. Atualize a lista.")

    def add(self, name, session=None, aliases=()):
        name = _clean_name(name)
        aliases = [_clean_name(alias) for alias in aliases if str(alias).strip()]
        def change(rows):
            existing = self.resolve(name, rows)
            if existing:
                return existing  # idempotente: o mesmo curso digitado de novo
            self._ensure_unique(rows, aliases)
            row = {"id": str(uuid.uuid4()), "nome": name, "active": True, "aliases": aliases, "created_at": _now(), "updated_at": _now()}
            rows.append(row)
            return row
        return self._mutate(change, "COURSE_ADDED", f"curso={name}", session)

    def update(self, course_id, session, name=None, aliases=None, expected_updated_at=None):
        """Renomeia e/ou substitui apelidos. O nome anterior é mantido como apelido."""
        def change(rows):
            row = self._find(rows, course_id, expected_updated_at)
            new_name = _clean_name(name) if name is not None else row["nome"]
            new_aliases = [_clean_name(alias) for alias in (aliases if aliases is not None else row["aliases"]) if str(alias).strip()]
            if normalize_text(new_name) != normalize_text(row["nome"]):
                new_aliases.append(row["nome"])
            unique, seen = [], {normalize_text(new_name)}
            for alias in new_aliases:
                if normalize_text(alias) not in seen:
                    seen.add(normalize_text(alias)); unique.append(alias)
            self._ensure_unique(rows, [new_name, *unique], exclude_id=course_id)
            row.update(nome=new_name, aliases=unique, updated_at=_now())
            return dict(row)
        return self._mutate(change, "COURSE_UPDATED", f"curso_id={course_id}; nome={name or ''}", session)

    def set_active(self, course_id, active, session, expected_updated_at=None):
        def change(rows):
            row = self._find(rows, course_id, expected_updated_at)
            row.update(active=bool(active), updated_at=_now())
            return dict(row)
        return self._mutate(change, "COURSE_ENABLED" if active else "COURSE_DISABLED", f"curso_id={course_id}", session)

    def remove(self, course_id, session, links, expected_updated_at=None):
        """Remove um curso somente sem vínculos (documentos nunca são alterados)."""
        if any(links.values()):
            raise CourseConflict("Este curso possui vínculos (" + ", ".join(f"{label}: {count}" for label, count in links.items() if count)
                                 + "). Desative-o em vez de remover.")
        def change(rows):
            row = self._find(rows, course_id, expected_updated_at)
            rows.remove(row)
            return dict(row)
        return self._mutate(change, "COURSE_REMOVED", f"curso_id={course_id}", session)
