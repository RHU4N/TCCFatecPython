"""Identidade dos documentos: SHA-256 do arquivo original."""

import hashlib
from pathlib import Path


def compute_sha256(path, chunk_size=1024 * 1024):
    """Calcula SHA-256 em streaming, sem carregar o arquivo inteiro na memoria."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()
