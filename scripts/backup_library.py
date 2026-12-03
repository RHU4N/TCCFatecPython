"""Copia uma biblioteca parada, verifica o manifesto e restaura em pasta nova."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.hash_service import compute_sha256
from src.services.library_paths import LibraryPaths
from src.storage.path_safety import assert_no_links, controlled_path, reject_links
from src.storage.shared_file import atomic_write_json, strict_exists


MANIFEST = "sha256.json"


def _new_destination(source, destination):
    """Exige destino inexistente e separado da origem (nenhum dentro do outro)."""
    source = reject_links(source).resolve()
    destination = reject_links(destination).resolve()
    if destination.is_relative_to(source) or source.is_relative_to(destination):
        raise ValueError("Escolha uma pasta nova e separada da origem.")
    if strict_exists(destination):
        raise FileExistsError("O destino já existe. Escolha uma pasta nova.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    return destination


def _ignore(folder, names):
    """Ignora locks, temporários e a área de preparo; todo o resto entra na cópia."""
    if Path(folder).name == "Dados":
        ignored = {"importacoes-preparo"}
    else:
        ignored = set()
    return [name for name in names if name in ignored or name.endswith((".lock", ".tmp", ".stale"))]


def _scan(root):
    """{caminho: SHA-256} de Library e App numa cópia."""
    assert_no_links(root)
    rows = {}
    for folder in ("Library", "App"):
        for path in (root / folder).rglob("*"):
            if path.is_file():
                rows[path.relative_to(root).as_posix()] = compute_sha256(path)
    return rows


def _library_files(library):
    """Arquivos que deveriam estar na cópia; erro de leitura interrompe."""
    def scan_error(error):
        raise error

    for folder, directories, files in os.walk(library, onerror=scan_error):
        ignored = set(_ignore(folder, directories + files))
        directories[:] = [name for name in directories if name not in ignored]
        for name in files:
            if name not in ignored:
                yield (Path(folder) / name).relative_to(library).as_posix()


def create_backup(library, settings, destination):
    """Cria a cópia e devolve a quantidade de arquivos.

    Depois de copiar, relê a origem: qualquer arquivo novo, removido ou alterado
    durante a cópia invalida o backup. Por isso as estações devem estar fechadas.
    """
    library = reject_links(library)
    settings = reject_links(settings)
    LibraryPaths(library).validate_for_consultation()
    assert_no_links(library)
    settings_hash = compute_sha256(settings)
    destination = _new_destination(library, destination)
    # Prepara ao lado do destino, no mesmo volume. Um erro deixa a origem
    # intacta e a pasta final ausente, inclusive se a cópia falhar pela metade.
    with TemporaryDirectory(prefix=".biblioteca-backup-", dir=destination.parent) as staging:
        ready = Path(staging) / "copia"
        shutil.copytree(library, ready / "Library", ignore=_ignore)
        config = ready / "App" / "Data" / "settings.json"
        config.parent.mkdir(parents=True)
        shutil.copyfile(settings, config)
        manifest = _scan(ready)
        saved_paths = {path.removeprefix("Library/") for path in manifest if path.startswith("Library/")}
        if saved_paths != set(_library_files(library)):
            raise ValueError("A lista de arquivos mudou durante a cópia. Feche todas as estações e refaça o backup.")
        for path, digest in manifest.items():
            source = controlled_path(library, Path(path).relative_to("Library")) if path.startswith("Library/") else settings
            if compute_sha256(source) != digest:
                raise ValueError("A origem mudou durante a cópia. Feche todas as estações e refaça o backup.")
        if manifest["App/Data/settings.json"] != settings_hash:
            raise ValueError("As configurações mudaram durante a cópia.")
        atomic_write_json(ready / MANIFEST, {"version": 1, "files": manifest})
        _publish(ready, destination)
    return len(manifest)


def verify_backup(root):
    """Confere a lista e os hashes; um arquivo a mais ou a menos é recusado."""
    root = reject_links(root)
    with controlled_path(root, MANIFEST).open(encoding="utf-8") as stream:
        manifest = json.load(stream)
    files = manifest.get("files") if isinstance(manifest, dict) else None
    LibraryPaths(root / "Library").validate_for_consultation()
    if (not isinstance(files, dict) or manifest.get("version") != 1
            or "App/Data/settings.json" not in files or files != _scan(root)):
        raise ValueError("A lista de arquivos ou os hashes SHA-256 não conferem.")
    return len(files)


def restore_backup(backup, destination):
    """Restaura em pasta NOVA, conferindo a cópia antes e depois.

    Nunca escreve sobre uma biblioteca existente. As ACLs não são copiadas e
    precisam ser reaplicadas.
    """
    backup = reject_links(backup)
    verify_backup(backup)
    destination = _new_destination(backup, destination)
    with TemporaryDirectory(prefix=".biblioteca-restauracao-", dir=destination.parent) as staging:
        ready = Path(staging) / "copia"
        shutil.copytree(backup / "Library", ready / "Library")
        shutil.copytree(backup / "App", ready / "App")
        shutil.copyfile(backup / MANIFEST, ready / MANIFEST)
        count = verify_backup(ready)
        _publish(ready, destination)
    return count


def _publish(ready, destination):
    """Publica a pasta pronta com um único rename."""
    # No Windows Rename falha se outro processo ocupar o destino nesse intervalo.
    reject_links(destination)
    if strict_exists(destination):
        raise FileExistsError("O destino foi criado por outra operação.")
    ready.rename(destination)


def portable_main(argv):
    """Modo sem console do EXE. O recibo traz somente status, ação e contagem."""
    operations = {"backup": (create_backup, 3), "verify": (verify_backup, 1), "restore": (restore_backup, 2)}
    if not argv or argv[0] not in operations:
        return 2
    action, *args = argv
    operation, count = operations[action]
    if len(args) != count + 1:
        return 2
    paths = [Path(value).absolute() for value in args[:-1]]
    result = Path(args[-1]).absolute()
    try:
        reject_links(result)
        if any(result.resolve().is_relative_to(path.resolve()) for path in paths):
            return 2
        with result.open("x", encoding="utf-8") as stream:
            try:
                files = operation(*paths)
                payload = {"ok": True, "acao": action, "arquivos": files}
            except (OSError, ValueError) as error:
                payload = {"ok": False, "acao": action, "erro": type(error).__name__}
            json.dump(payload, stream, ensure_ascii=False)
    except (OSError, ValueError):
        return 2
    return 0 if payload["ok"] else 1


def main():
    """Uso pela linha de comando na máquina de manutenção (o EXE usa portable_main)."""
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    copy = sub.add_parser("backup", help="Execute em janela de manutenção, com todas as estações fechadas.")
    copy.add_argument("library", type=Path)
    copy.add_argument("settings", type=Path)
    copy.add_argument("destination", type=Path)
    verify = sub.add_parser("verify")
    verify.add_argument("backup", type=Path)
    restore = sub.add_parser("restore")
    restore.add_argument("backup", type=Path)
    restore.add_argument("destination", type=Path)
    args = cli.parse_args()
    try:
        if args.action == "backup":
            total = create_backup(args.library, args.settings, args.destination)
        elif args.action == "verify":
            total = verify_backup(args.backup)
        else:
            total = restore_backup(args.backup, args.destination)
    except (OSError, ValueError) as error:
        cli.exit(1, f"Operação interrompida. {error}\n")
    print(f"{total} arquivo(s) conferido(s) com SHA-256.")


if __name__ == "__main__":
    main()
