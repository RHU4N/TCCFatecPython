"""Build onedir e inventário de uma candidata Windows identificada por hash."""

import argparse
import hashlib
from collections import defaultdict
from datetime import datetime, timezone
from email.parser import BytesParser
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
from zipfile import ZipFile

from src.version import VERSION


ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "requirements-build.txt"
MANUALS = ("DEPLOY_FATEC.md", "MANUAL_USUARIO.md", "RUNBOOK_FATEC.md", "BUILD_FATEC.md")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def pe_details(path, *directories):
    """(versão e arquitetura, DLLs importadas) de um binário Windows."""
    from pefile import DIRECTORY_ENTRY, PE, PEFormatError
    try:
        pe = PE(str(path), fast_load=True)
    except PEFormatError:
        return {}, set()
    with pe:
        pe.parse_data_directories([DIRECTORY_ENTRY[name] for name in directories])
        versions = getattr(pe, "VS_FIXEDFILEINFO", [])
        if versions:
            version = versions[0]
            product = f"{version.ProductVersionMS >> 16}.{version.ProductVersionMS & 65535}.{version.ProductVersionLS >> 16}.{version.ProductVersionLS & 65535}"
        else:
            product = None
        deps = set()
        for directory in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
            deps.update(x.dll.decode("ascii", errors="replace").lower() for x in getattr(pe, directory, []))
        return {"version_pe": product, "machine": f"{pe.FILE_HEADER.Machine:04x}"}, deps


def prune_analysis(analysis, evidence):
    """Retira coleta opcional e preserva DLLs requeridas por binários retidos."""
    def ancillary(target):
        normalized = target.replace("\\", "/").casefold()
        return normalized.startswith(("pymupdf/layout/", "pymupdf/mupdf-devel/"))

    data_removed = [item[0] for item in analysis.datas if ancillary(item[0])]
    analysis.datas = [item for item in analysis.datas if not ancillary(item[0])]
    # Teclado virtual (GPL/comercial) e Qt PDF: o aplicativo não usa nenhum dos dois.
    unneeded = {"qtvirtualkeyboardplugin.dll", "qt6virtualkeyboard.dll", "qt6quick.dll", "qt6qml.dll", "qt6qmlmeta.dll",
                "qt6qmlmodels.dll", "qt6qmlworkerscript.dll", "qpdf.dll", "qt6pdf.dll"}
    names = {target: Path(target).name.casefold() for target, _source, _kind in analysis.binaries}
    imports = defaultdict(set)
    for target, source, _kind in analysis.binaries:
        if Path(source).suffix.casefold() in {".pyd", ".dll", ".exe"}:
            _, deps = pe_details(Path(source), "IMAGE_DIRECTORY_ENTRY_IMPORT", "IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT")
            imports[names[target]].update(deps)
    needed = set(names.values()) - unneeded
    pending = list(needed)
    while pending:
        for dependency in imports[pending.pop()] & unneeded - needed:
            needed.add(dependency)
            pending.append(dependency)
    binary_removed = [target for target in names if names[target] in unneeded - needed]
    analysis.binaries = [item for item in analysis.binaries if item[0] not in binary_removed]
    write_json(evidence, {"dados_removidos": sorted(data_removed), "binarios_removidos": sorted(binary_removed)})


def wheel_inventory(wheelhouse, licenses):
    """Compara wheel por hash com o lock e guarda os avisos da origem."""
    pinned = {digest for digest in re.findall(r"--hash=sha256:([0-9a-f]{64})", LOCK.read_text(encoding="utf-8"))}
    components = []
    for path in sorted(wheelhouse.glob("*.whl")):
        digest = sha256(path)
        if digest not in pinned:
            continue
        with ZipFile(path) as wheel:
            metadata_name = next(x for x in wheel.namelist() if x.endswith(".dist-info/METADATA"))
            metadata = BytesParser().parsebytes(wheel.read(metadata_name))
            name, version = metadata["Name"], metadata["Version"]
            target = licenses / "wheels" / f"{name}-{version}"
            notices = [
                entry for entry in wheel.namelist() if ".dist-info/" in entry and
                ("/licenses/" in entry or Path(entry).name.casefold().startswith(("license", "copying", "notice")))
            ]
            for entry in notices:
                member = Path(entry).name
                if not member:
                    continue
                target.mkdir(parents=True, exist_ok=True)
                # Mantém o nome do aviso sem extrair nenhum caminho da wheel.
                child = target / member
                if child.exists() and child.read_bytes() != wheel.read(entry):
                    member = f"{hashlib.sha256(entry.encode()).hexdigest()[:8]}-{member}"
                (target / member).write_bytes(wheel.read(entry))
            components.append({"nome": name, "versao": version, "wheel": path.name, "sha256": digest,
                               "origem": f"https://pypi.org/project/{name}/{version}/",
                               "licenca_declarada": (metadata["License-Expression"] or metadata["License"] or "").splitlines()[0:1],
                               "avisos": sorted(x.relative_to(licenses.parent).as_posix() for x in target.glob("*"))})
        pinned.remove(digest)
    if pinned:
        raise ValueError("O wheelhouse não contém todas as wheels do lock verificado.")
    return components


def file_origin(relative):
    """(componente, licença) atribuídos a um arquivo do pacote."""
    path = relative.casefold()
    filename = Path(path).name
    if path.startswith("_internal/pymupdf/"):
        return "PyMuPDF/MuPDF", "AGPL-3.0 ou contrato comercial"
    if path.startswith(("_internal/pyside6/", "_internal/shiboken6/")):
        return "Qt/PySide6/Shiboken6", "Ver licença por módulo e avisos Qt"
    if path.startswith("_internal/lxml/"):
        return "lxml/libxml2/libxslt", "BSD-3-Clause, MIT e avisos vendorizados"
    if path.startswith("_internal/docx/"):
        return "python-docx", "MIT"
    if filename.startswith(("libssl", "libcrypto")):
        return "OpenSSL", "Apache-2.0"
    if filename.startswith("libffi"):
        return "libffi", "Aviso permissivo upstream; confirmar versão exata"
    if filename.startswith(("api-ms-", "vcruntime", "msvcp", "ucrtbase")):
        return "Runtime Microsoft", "Ver lista e condições de redistribuição da Microsoft"
    if path == "bibliotecatcc.exe":
        return "Biblioteca Fatec / PyInstaller", "Código autoral pendente; exceção PyInstaller"
    if path.startswith("_internal/src/") or not path.startswith("_internal/"):
        return "Biblioteca Fatec / documentação", "Ver avisos e autorização dos titulares"
    return "CPython e dependências nativas", "PSF e avisos da distribuição Python"


def package_inventory(package):
    """Uma linha por arquivo, com SHA-256, tamanho e proveniência."""
    rows = []
    for path in sorted(package.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(package).as_posix()
        owner, license_text = file_origin(relative)
        native = {}
        if path.suffix.casefold() in {".exe", ".dll", ".pyd"}:
            native, _ = pe_details(path, "IMAGE_DIRECTORY_ENTRY_RESOURCE")
        rows.append({"arquivo": relative, "componente": owner, "licenca": license_text, "sha256": sha256(path),
                     "bytes": path.stat().st_size, **native})
    return rows


def windows_resource(path, metadata):
    """Recurso de versão do EXE, com o identificador do build."""
    version = tuple(map(int, VERSION.split("."))) + (0,)
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={version}, prodvers={version}, mask=0x3f, flags=0,
                    OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('041604b0', [
    StringStruct('FileDescription', 'Biblioteca Fatec'),
    StringStruct('FileVersion', '{VERSION}'),
    StringStruct('ProductVersion', '{VERSION}'),
    StringStruct('Comments', '{metadata["id"]}'),
  ])]), VarFileInfo([VarStruct('Translation', [1046, 1200])])]
)
""", encoding="utf-8")


def build(output, wheels):
    """Gera a candidata e devolve sua pasta.

    Exige Windows x64, o Python de .python-version e árvore Git limpa: o
    identificador do build aponta para um commit, e um arquivo não registrado
    tornaria o pacote irreproduzível. ``wheels`` precisa conter todo o lock.
    """
    from PyInstaller.__main__ import run
    import pymupdf
    from lxml import etree

    required = (ROOT / ".python-version").read_text(encoding="ascii").strip()
    if sys.platform != "win32" or struct.calcsize("P") != 8 or sys.version.split()[0] != required:
        raise ValueError(f"Use CPython {required} Windows x64.")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise ValueError("A candidata exige árvore limpa e commit de origem registrado.")
    stamp = datetime.now(timezone.utc)
    build_id = f"{VERSION}-{commit[:12]}-{stamp:%Y%m%dT%H%M%S%fZ}"
    candidate = output / build_id
    work = candidate / "_build"
    work.mkdir(parents=True, exist_ok=False)
    metadata = {"version": VERSION, "id": build_id, "commit": commit, "python": required,
                "utc": stamp.isoformat(), "lock_sha256": sha256(LOCK),
                "status": "candidata bloqueada para distribuição"}
    write_json(work / "_build_info.json", metadata)
    windows_resource(work / "win-version.txt", metadata)
    os.environ.update(FATEC_BUILD_ROOT=str(ROOT), FATEC_BUILD_WORK=str(work))
    run(["--noconfirm", "--clean", "--distpath", str(candidate), "--workpath", str(work),
         str(ROOT / "scripts" / "BibliotecaTcc.spec")])
    package = candidate / "BibliotecaTcc"
    for folder in ("Data", "docs", "LICENSES"):
        (package / folder).mkdir()
    shutil.copyfile(ROOT / "README.md", package / "README.md")
    for name in MANUALS:
        shutil.copyfile(ROOT / "docs" / name, package / "docs" / name)
    for name in ("CHECKLIST_PRESENCIAL.md", "FICHA_ENTREGA.md"):
        shutil.copyfile(ROOT / "docs" / "homologacao" / name, package / "docs" / name)
    (package / "docs" / "manuais").mkdir()
    for name in ("ESTUDANTES", "BIBLIOTECA", "TI", "SOLUCAO_DE_PROBLEMAS"):
        shutil.copyfile(ROOT / "docs" / "manuais" / f"{name}.md", package / "docs" / "manuais" / f"{name}.md")
    write_json(package / "Data" / "settings.example.json", {"library_root": r"\\SERVIDOR-EXEMPLO\BibliotecaTCC\Library"})
    shutil.copyfile(ROOT / "docs" / "LICENCAS_FATEC.md", package / "LICENSES" / "AVISOS.md")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", package / "LICENSES" / "Python-LICENSE.txt")
    components = wheel_inventory(wheels, package / "LICENSES")
    files = package_inventory(package)
    write_json(candidate / "inventario-arquivos.json", files)
    write_json(candidate / "build.json", {
        **metadata, "mupdf": pymupdf.mupdf_version, "libxml2": etree.LIBXML_VERSION, "libxslt": etree.LIBXSLT_VERSION,
    })
    write_json(candidate / "sbom.cdx.json", {
        "bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
        "metadata": {"timestamp": stamp.isoformat(), "component": {"type": "application", "name": "Biblioteca Fatec",
                     "version": build_id}},
        "components": [
            {"type": "library", "name": item["componente"] + "/" + item["arquivo"],
             **({"version": item["version_pe"]} if item.get("version_pe") else {}),
             "hashes": [{"alg": "SHA-256", "content": item["sha256"]}],
             "properties": [{"name": "fatec:licenca", "value": item["licenca"]}]}
            for item in files if item["arquivo"].casefold().startswith("_internal/")
        ],
    })
    write_json(candidate / "wheels.json", components)
    shutil.copyfile(work / "selecao.json", candidate / "selecao.json")
    (candidate / "MANIFEST.sha256").write_text(
        "".join(f"{row['sha256']}  BibliotecaTcc/{row['arquivo']}\n" for row in files), encoding="utf-8",
    )
    zipped = Path(shutil.make_archive(str(candidate / build_id), "zip", root_dir=candidate, base_dir="BibliotecaTcc"))
    (candidate / "PACOTE.sha256").write_text(f"{sha256(zipped)}  {zipped.name}\n", encoding="utf-8")
    # O fonte fica à parte do ZIP executável; a distribuição de ambos segue bloqueada.
    source_archive = candidate / f"fonte-{commit[:12]}.zip"
    subprocess.run(["git", "archive", "--format=zip", f"--output={source_archive}", commit], cwd=ROOT, check=True)
    (candidate / "FONTE.sha256").write_text(f"{sha256(source_archive)}  {source_archive.name}\n", encoding="utf-8")
    print(str(candidate))
    return candidate


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("wheels", type=Path)
    args = cli.parse_args()
    build(args.output.resolve(), args.wheels.resolve())
