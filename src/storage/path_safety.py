"""Conferências de caminho comuns às gravações; as permissões do Windows continuam essenciais.

Estas conferências recusam redirecionamentos existentes (links, junctions,
reparse points). Não substituem ACLs que impeçam um processo hostil de trocar
pastas entre a conferência e a operação.
"""
import os
import re
import stat
from fnmatch import fnmatchcase
from pathlib import Path, PureWindowsPath


def reject_links(path, boundary=None):
    """Recusa o caminho se ele ou algum ancestral for link/junction.

    ``boundary`` limita a subida e exige que o caminho esteja dentro dela.
    Devolve o caminho absoluto. Um componente inexistente é aceito.
    """
    path = Path(os.path.abspath(path))
    boundary = Path(os.path.abspath(boundary)) if boundary is not None else Path(path.anchor)
    try:
        path.relative_to(boundary)
    except ValueError as error:
        raise ValueError("O caminho está fora da pasta controlada.") from error
    for candidate in (path, *path.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            info = None
        if info and (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Links, junctions e redirecionamentos não são permitidos nesta pasta.")
        if candidate == boundary:
            break
    return path


def relative_document_path(value):
    """Valida a referência gravada em metadata.json: relativa, sem "..", unidade ou fluxo NTFS."""
    text = str(value or "")
    windows = PureWindowsPath(text)
    path = Path(text)
    if (not text or windows.drive or windows.root or path.is_absolute() or
            ".." in windows.parts or ".." in path.parts or
            any(":" in part or part.endswith((".", " ")) for part in windows.parts)):
        raise ValueError("Referência de documento inválida.")
    return path


def controlled_path(root, relative):
    """Junta ``relative`` a ``root`` garantindo que o resultado não saia da raiz.

    Toda referência lida de JSON deve passar por aqui: o arquivo pode ter sido
    editado fora do aplicativo.
    """
    root = reject_links(root)
    raw = relative_document_path(relative)
    candidate = reject_links(root / raw, root)
    try:
        candidate.resolve().relative_to(root.resolve())
    except ValueError as error:
        raise ValueError("A referência tenta sair da pasta controlada.") from error
    return candidate


def is_link_entry(info):
    """True para link simbólico, junction ou outro reparse point."""
    return bool(stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def assert_no_links(folder):
    """Recusa mover uma pasta de registro que contenha link ou junction."""
    folder = Path(folder)
    if is_link_entry(folder.lstat()):
        raise ValueError("Links, junctions e redirecionamentos não são permitidos nesta pasta.")
    for current, directories, files in os.walk(folder, topdown=True, followlinks=False):
        for name in (*directories, *files):
            if is_link_entry((Path(current) / name).lstat()):
                raise ValueError("O registro contém link ou junction; nada foi movido.")


def iter_controlled_files(root, pattern="*", onerror=None, onlink=None):
    """Percorre arquivos sem nunca entrar em redirecionamentos (``rglob`` entra em junctions).

    ``os.walk`` ignora em silêncio pastas ilegíveis quando não recebe ``onerror``.
    Quem não pode confundir varredura parcial com completa deve informá-lo.
    """
    root = reject_links(root)
    for current, directories, files in os.walk(root, topdown=True, followlinks=False, onerror=onerror):
        # Confere a pasta e seus ancestrais uma vez por listagem. Cada item ainda recebe
        # um lstat; repetir os ancestrais por arquivo só acrescentaria idas à rede.
        try:
            reject_links(current, root)
        except (OSError, ValueError) as error:
            directories[:] = []
            if isinstance(error, OSError) and not isinstance(error, FileNotFoundError) and onerror:
                onerror(error)
            continue
        for name in list(directories):
            try:
                linked = is_link_entry((Path(current) / name).lstat())
            except OSError as error:
                directories.remove(name)
                if not isinstance(error, FileNotFoundError) and onerror:
                    onerror(error)
                continue
            if linked:
                directories.remove(name)
                if onlink:
                    onlink(Path(current) / name)
        for name in files:
            if not fnmatchcase(name.casefold(), pattern.casefold()):
                continue
            candidate = Path(current) / name
            try:
                if is_link_entry(candidate.lstat()):
                    if onlink:
                        onlink(candidate)
                    continue
            except OSError as error:
                if not isinstance(error, FileNotFoundError) and onerror:
                    onerror(error)
                continue
            yield candidate


def safe_record_id(value):
    """Valida o identificador usado como nome de pasta (sem separadores nem nomes reservados)."""
    text = str(value)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", text):
        raise ValueError("Identificador de TCC inválido.")
    if text.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        raise ValueError("Identificador de TCC reservado no Windows.")
    return text
