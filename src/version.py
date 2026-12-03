"""Identificação compartilhada pela interface, diagnóstico e verificações do EXE."""

import json
from pathlib import Path

VERSION = "1.0.2"
APP_VERSION = f"Biblioteca Fatec {VERSION}"


def _load_build():
    """(id, commit) gravados pelo empacotador; sem eles, é execução de desenvolvimento."""
    try:
        raw = json.loads(Path(__file__).with_name("_build_info.json").read_text(encoding="utf-8"))
        if raw["version"] == VERSION:
            return raw["id"], raw["commit"]
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return "desenvolvimento", "não registrado"


BUILD_ID, BUILD_COMMIT = _load_build()


def build_summary():
    """Versão, identificador do build e commit, como aparecem em Sobre e no diagnóstico."""
    return f"{APP_VERSION}\nBuild: {BUILD_ID}\nCommit: {BUILD_COMMIT}"
