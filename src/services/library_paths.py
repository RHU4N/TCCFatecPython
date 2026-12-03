"""Estrutura da LibraryRoot e nomes de pasta seguros no Windows.

É a única fonte dos caminhos gerenciados. Mudar um nome aqui torna ilegível
uma biblioteca já implantada.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path


_INVALID_WINDOWS_CHARS = re.compile(r'[<>:"/\\|?*]+')
_RESERVED_WINDOWS_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


def normalize_text(value: str) -> str:
    """Texto sem acentos, caixa e espaços repetidos, para comparar e ordenar."""
    collapsed = " ".join((value or "").split()).casefold()
    return "".join(
        character
        for character in unicodedata.normalize("NFD", collapsed)
        if unicodedata.category(character) != "Mn"
    )


def safe_course_folder_name(course: str) -> str:
    """Nome de pasta válido e estável para um curso.

    Quando o nome precisa ser adaptado (caracteres inválidos, nomes reservados,
    mais de 120 caracteres), recebe um sufixo do hash do nome normalizado para
    reduzir colisões. Bibliotecas existentes usam esse resultado determinístico
    nos caminhos gravados. Uma alteração exige migração.
    """
    original = " ".join((course or "").split())
    if not original:
        return "SemCurso"
    safe = _INVALID_WINDOWS_CHARS.sub("-", original).strip(" .-")
    changed = safe != original
    if not safe or safe in {".", ".."}:
        safe = "Curso"
        changed = True
    if safe.upper() in _RESERVED_WINDOWS_NAMES:
        changed = True
    if changed or len(safe) > 120:
        suffix = hashlib.sha256(normalize_text(original).encode("utf-8")).hexdigest()[:8]
        prefix = safe[:111].rstrip(" .-") or "Curso"
        safe = f"{prefix}-{suffix}"
    return safe.rstrip(" .") or "SemCurso"


@dataclass(frozen=True)
class LibraryPaths:
    """Caminhos gerenciados a partir da raiz. Não acessa o disco ao ser criado."""
    library_root: Path

    def __init__(self, library_root):
        object.__setattr__(self, "library_root", Path(library_root).expanduser())

    @property
    def tcc_root(self) -> Path:
        return self.library_root / "TCCs"

    @property
    def entry_root(self) -> Path:
        return self.library_root / "Entrada"

    @property
    def trash_root(self) -> Path:
        """Lixeira administrativa, criada na configuração inicial ou no primeiro uso e
        nunca na consulta: o aluno sem permissão de escrita precisa conseguir abrir o aplicativo.
        """
        return self.library_root / "Lixeira"

    @property
    def logs_root(self) -> Path:
        return self.library_root / "Logs"

    @property
    def accounts_root(self) -> Path:
        return self.library_root / "Contas"

    @property
    def data_root(self) -> Path:
        return self.library_root / "Dados"

    @property
    def users_path(self) -> Path:
        """Contas no formato antigo: apenas leitura. Gravações usam os arquivos abaixo."""
        return self.accounts_root / "users.json"

    @property
    def admins_path(self) -> Path:
        return self.accounts_root / "admins.json"

    @property
    def students_path(self) -> Path:
        return self.accounts_root / "students" / "users.json"

    @property
    def courses_path(self) -> Path:
        return self.data_root / "courses.json"

    @property
    def catalog_path(self) -> Path:
        return self.data_root / "catalog.json"

    def ensure_structure(self) -> None:
        """Cria as pastas numa instalação nova. A consulta normal nunca cria pastas."""
        for path in (self.entry_root, self.tcc_root, self.logs_root, self.accounts_root, self.data_root):
            path.mkdir(parents=True, exist_ok=True)

    def validate_for_consultation(self) -> None:
        """Confere, somente por leitura, as pastas exigidas de uma biblioteca existente.

        Não exige Entrada nem Lixeira, às quais o aluno não tem acesso.
        """
        from src.storage.path_safety import reject_links
        for path in (self.library_root, self.tcc_root, self.accounts_root, self.data_root):
            reject_links(path)
            if not path.is_dir():
                raise FileNotFoundError(f"Instalação incompleta: pasta {path.name} ausente. Solicite à equipe a instalação ou restauração da biblioteca.")
            next(path.iterdir(), None)

    def course_root(self, course: str) -> Path:
        return self.tcc_root / safe_course_folder_name(course)
