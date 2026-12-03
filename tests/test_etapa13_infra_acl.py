"""Etapa 13 — inicialização do aluno com permissões NTFS reais (pasta temporária).

O teste nega escrita ao usuário atual em TCCs, Contas (exceto students),
Dados, Lixeira e Entrada de uma LibraryRoot TEMPORÁRIA via icacls, executa o
caminho do aluno e restaura as permissões. Nenhuma ACL real é alterada.
Não equivale a um compartilhamento SMB da Fatec.
"""
import getpass
import os
import subprocess
from pathlib import Path

import pymupdf
import pytest

from src.main import prepare_library
from src.services.authentication import LocalAuthenticationProvider
from src.services.library_paths import LibraryPaths
from src.services.log_service import LogService
from src.services.settings_service import AppSettings, SharedSettingsService
from src.services.user_repository import UserRepository
from src.storage.local_storage import LocalFolderStorage

pytestmark = pytest.mark.skipif(os.name != "nt", reason="ACL NTFS")
DENY = "(OI)(CI)(WD,AD,WEA,WA,DC)"  # sem "W": o genérico inclui SYNCHRONIZE e bloquearia a leitura


def _icacls(*args):
    return subprocess.run(["icacls", *map(str, args)], capture_output=True, text=True)


@pytest.fixture
def restricted(tmp_path):
    paths = LibraryPaths(tmp_path / "Library"); paths.ensure_structure()
    storage = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root)
    storage.add_course("ADS")
    users = UserRepository(paths.users_path, paths.courses_path)
    users.bootstrap_admin("admin@exemplo.net", "Senha#Admin2026")
    users.register_student("12345", "Aluno Exemplo", "aluno@aluno.cps.sp.gov.br", "ADS", "Senha#Aluno2026", "Senha#Aluno2026")
    source = tmp_path / "doc.pdf"
    document = pymupdf.open(); document.new_page().insert_text((72, 72), "Documento sintético"); document.save(source); document.close()
    storage.add_tcc(source, curso="ADS")
    paths.trash_root.mkdir(exist_ok=True)
    user = getpass.getuser()
    # Somente leitura para o "aluno" (o próprio usuário do teste) nas pastas administrativas.
    # Regra documentada: Contas\ somente leitura (sem herança, para Contas\students
    # continuar gravável) e DELETE negado nos arquivos — negar só a escrita do
    # arquivo NÃO basta, pois a gravação atômica substitui o arquivo por rename.
    rules = [(path, DENY) for path in (paths.tcc_root, paths.data_root, paths.trash_root, paths.entry_root)]
    rules.append((paths.accounts_root, "(WD,AD,DC)"))
    rules += [(path, "(WD,AD,WEA,WA,DE)") for path in (paths.admins_path, paths.accounts_root / "installation.json")]
    denied = []
    for path, rights in rules:
        if path.exists() and _icacls(path, "/deny", f"{user}:{rights}").returncode == 0:
            denied.append(path)
    if len(denied) < 4:
        pytest.skip("icacls indisponível neste ambiente")
    try:
        yield paths, users
    finally:
        for path in denied:
            _icacls(path, "/remove:d", user)


def test_student_startup_and_login_work_with_read_only_administrative_folders(restricted):
    paths, users = restricted
    with pytest.raises(PermissionError):  # a permissão está realmente negada
        (paths.tcc_root / "teste.txt").write_text("x")
    before = sorted(str(path) for path in paths.library_root.rglob("*") if "Logs" not in path.parts)
    prepare_library(paths, users, SharedSettingsService(paths.data_root), AppSettings(str(paths.library_root)))
    session = LocalAuthenticationProvider(users).authenticate("12345", "Senha#Aluno2026")
    assert session is not None and session.role == "STUDENT"
    catalog = LocalFolderStorage(paths.tcc_root, paths.courses_path, paths.trash_root).refresh()
    assert len(catalog) == 1
    assert LogService(paths.logs_root, session).event("LOGIN_SUCCESS") is True  # Logs continua gravável
    after = sorted(str(path) for path in paths.library_root.rglob("*") if "Logs" not in path.parts)
    assert after == before  # nenhuma pasta/arquivo/lock criado nas áreas administrativas


def test_admin_write_is_refused_with_clear_error_when_acl_blocks(restricted):
    paths, users = restricted
    from src.services.admin_recovery import AdminRecoveryService
    from src.services.authentication import SessionContext
    admin = users.find_admin("admin@exemplo.net")
    with pytest.raises((PermissionError, TimeoutError, OSError)):
        users.reset_password(admin, "Outra#Senha2026")
    assert LocalAuthenticationProvider(users).authenticate_admin("admin@exemplo.net", "Senha#Admin2026") is not None
    assert users.needs_bootstrap() is False
