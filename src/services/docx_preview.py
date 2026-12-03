"""PDF derivado de um DOCX, gerado uma vez na estação administrativa.

O DOCX continua sendo o documento do acervo e sua identidade (SHA-256). O
derivado serve só para a consulta com imagens e paginação. A conversão usa o
LibreOffice quando ele está instalado na estação que importa; sem ele, ou em
qualquer falha, o leitor DOCX interno continua valendo.
"""
import os
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path

from src.storage.shared_file import shared_file_lock

TIMEOUT_SECONDS = 180
_one_at_a_time = threading.Lock()

# Regravado a cada conversão: sem macros, conteúdo ativo, vínculos ou rede.
_PROFILE = {
    "/org.openoffice.Office.Common/Security/Scripting": {
        "MacroSecurityLevel": "3", "DisableMacrosExecution": "true", "DisableActiveContent": "true", "BlockUntrustedRefererLinks": "true"},
    "/org.openoffice.Office.Writer/Content/Update": {"Link": "0"},
    "/org.openoffice.Inet/Settings": {
        "ooInetProxyType": "2", "ooInetHTTPProxyName": "127.0.0.1", "ooInetHTTPProxyPort": "9",
        "ooInetHTTPSProxyName": "127.0.0.1", "ooInetHTTPSProxyPort": "9"},
}


class ConverterUnavailable(RuntimeError):
    """Não há LibreOffice nesta estação."""


def find_converter():
    """Caminho do LibreOffice instalado, ou None. BIBLIOTECA_LIBREOFFICE aponta outra pasta."""
    folders = [os.environ.get("BIBLIOTECA_LIBREOFFICE", "")]
    folders += [os.path.join(os.environ.get(name, ""), "LibreOffice") for name in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)") if os.environ.get(name)]
    for folder in filter(None, folders):
        for relative in ("program/soffice.exe", "soffice.exe"):
            candidate = Path(folder) / relative
            if candidate.is_file():
                return candidate
    return None


def _neutral_copy(source, target):
    """Cópia sem destinos externos (imagens, modelos, campos), exceto hiperlinks de texto.

    A conversão não deve buscar nada fora do arquivo, nem por UNC. O original
    nunca é alterado.
    """
    def relation(match):
        text = match.group()
        if 'TargetMode="External"' not in text or "/hyperlink" in text:
            return text
        return re.sub(r'Target="[^"]*"', 'Target="about:blank"', text)

    field = re.compile(r"(<w:instrText\b[^>]*>)([^<]*)(</w:instrText>)")
    simple = re.compile(r'(<w:fldSimple\b[^>]*\bw:instr=")([^"]*)(")')

    def blank(match):
        active = re.search(r"INCLUDE|DDE|\bLINK\b|IMPORT", match.group(2), re.IGNORECASE)
        return match.group(1) + ("" if active else match.group(2)) + match.group(3)

    with zipfile.ZipFile(source) as original, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as copy:
        for info in original.infolist():
            data = original.read(info)
            name = info.filename.casefold()
            if name.endswith(".rels"):
                data = re.sub(r"<Relationship\b[^>]*>", relation, data.decode("utf-8")).encode("utf-8")
            elif name.startswith("word/") and name.endswith(".xml"):
                data = simple.sub(blank, field.sub(blank, data.decode("utf-8"))).encode("utf-8")
            copy.writestr(info, data)


def _write_profile(profile):
    items = "".join(
        f'<item oor:path="{path}"><prop oor:name="{name}" oor:op="fuse"><value>{value}</value></prop></item>'
        for path, values in _PROFILE.items() for name, value in values.items())
    (profile / "user").mkdir(parents=True, exist_ok=True)
    (profile / "user" / "registrymodifications.xcu").write_text(
        '<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"{items}</oor:items>", encoding="utf-8")


def _run(converter, document, output, profile):
    _write_profile(profile)
    process = subprocess.Popen(
        [str(converter), f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore", "--nologo", "--nodefault",
         "--convert-to", "pdf:writer_pdf_Export", "--outdir", str(output), str(document)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        process.wait(TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        # soffice.exe delega a soffice.bin: encerra a árvore inteira.
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        raise TimeoutError("A conversão do DOCX demorou demais.") from None


def convert(source, target):
    """Converte a cópia preparada de ``source`` e grava o PDF em ``target``.

    O lock em memória serializa as conversões do processo. Entre processos, o
    lock de arquivo protege o perfil reutilizável. Se ele estiver ocupado, a
    conversão usa um perfil temporário próprio.

    A ausência do conversor gera ``ConverterUnavailable``. O limite de tempo
    gera ``TimeoutError`` e uma saída ausente ou vazia gera ``ValueError``.
    """
    converter = find_converter()
    if converter is None:
        raise ConverterUnavailable("LibreOffice não encontrado nesta estação.")
    base = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "BibliotecaFatec" / "conversor"
    with _one_at_a_time, tempfile.TemporaryDirectory(prefix="biblioteca-docx-") as temporary:
        work = Path(temporary)
        document = work / "documento.docx"
        _neutral_copy(source, document)
        output = work / "saida"
        output.mkdir()
        guard = shared_file_lock(base / "em-uso", retries=2)
        try:
            guard.__enter__()
            profile = base / "perfil"  # reaproveitado: corta o tempo pela metade
        except (TimeoutError, OSError):
            guard, profile = None, work / "perfil"  # outro processo usa o perfil desta estação
        try:
            _run(converter, document, output, profile)
        finally:
            if guard is not None:
                guard.__exit__(None, None, None)
        result = output / "documento.pdf"
        if not result.is_file() or not result.stat().st_size:
            raise ValueError("O LibreOffice não gerou o PDF deste documento.")
        shutil.copyfile(result, target)
