"""Diagnóstico técnico local de falhas de inicialização e infraestrutura.

Gravado em %LOCALAPPDATA%/BibliotecaFatec/diagnostico na estação: funciona com
a biblioteca inacessível e não depende da pasta App, que pode ser somente
leitura. Rotação limitada (3 x 256 KB), sem telemetria e sem rede. Nunca
registra senhas, hashes, tokens ou conteúdo de documentos: quem chama informa
só etapas e exceções, e caminhos do perfil do usuário são mascarados.
"""
import logging
import os
import platform
import re
import sys
import tempfile
from threading import Lock, excepthook as thread_excepthook
import threading
import traceback
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.version import APP_VERSION, build_summary

_LOGGER_NAME = "biblioteca.diagnostico"
_configured = {"path": None}
_logger_lock = Lock()


def diagnostics_dir():
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "BibliotecaFatec" / "diagnostico"


def sanitize(text):
    """Mascara o perfil do usuário e qualquer texto com aparência de segredo."""
    text = str(text or "")
    home = str(Path.home())
    if home and len(home) > 3:
        text = re.sub(re.escape(home), "%USERPROFILE%", text, flags=re.IGNORECASE)
    # Defesa: mascara qualquer texto com aparência de atribuição de segredo.
    text = re.sub(r'''(?i)\b(senha|password|token|hash|salt|chave|recovery_key)["']?\s*[=:]\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;}]+)''',
                  r"\1=<oculto>", text)
    text = re.sub(r"(?i)\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b", "<e-mail>", text)
    return re.sub(r'''(?i)(?:\\\\|[a-z]:\\)[^"'\r\n,;]+''', "<caminho>", text)


def _logger():
    logger = logging.getLogger(_LOGGER_NAME)
    with _logger_lock:
        if _configured["path"] is None:
            try:
                folder = diagnostics_dir()
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / "biblioteca.log"
                handler = RotatingFileHandler(path, maxBytes=256 * 1024, backupCount=3, encoding="utf-8")
                handler.setFormatter(logging.Formatter("%(message)s"))
                logger.addHandler(handler)
                logger.setLevel(logging.INFO)
                logger.propagate = False
                _configured["path"] = path
            except OSError:
                _configured["path"] = ""
    return logger


def log_path():
    _logger()
    return _configured["path"] or ""


def record(stage, error=None, message=""):
    """Grava uma entrada sanitizada e devolve o resumo que o usuário pode copiar."""
    stamp = datetime.now(timezone.utc).isoformat()
    detail = "".join(traceback.format_exception(type(error), error, error.__traceback__)) if error else ""
    entry = sanitize(f"[{stamp}] etapa={stage} versao={APP_VERSION} {message}\n{detail}".rstrip())
    entry = entry.replace("\r", r"\r").replace("\n", r"\n")
    try:
        _logger().error(entry)
    except Exception:
        pass
    return summary(stage, error, message)


def summary(stage, error=None, message=""):
    lines = [
        build_summary(),
        f"Sistema: {platform.system()} {platform.release()} ({platform.machine()})",
        f"Horário (UTC): {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        f"Etapa: {stage}",
    ]
    if error is not None:
        lines.append(f"Erro: {type(error).__name__}")
    if message:
        lines.append("Detalhes adicionais no registro técnico local.")
    lines.append("Registro técnico local: " + ("disponível na estação" if log_path() else "indisponível"))
    return sanitize("\n".join(lines))


def shareable_report(access=None, integrity=None, batch_active=False):
    """Exporta somente campos conhecidos, sem caminhos, nomes, logs ou exceções."""
    parts = [summary("diagnostico_administrativo")]
    if access is None:
        parts.append("Teste de acesso: ainda não executado nesta sessão")
    else:
        for key, label in (("root", "Raiz"), ("entry", "Entrada"), ("tccs", "TCCs"),
                           ("logs", "Logs"), ("accounts", "Contas"), ("data", "Dados")):
            row = access.get(key, {})
            read = "OK" if row.get("readable") else "falha"
            write = "OK" if row.get("writable") else "falha"
            parts.append(f"{label}: leitura {read}, escrita {write}")
    if integrity is None:
        parts.append("Integridade: ainda não verificada nesta sessão")
    else:
        parts.append(f"Integridade: {integrity.total} registros, {len(integrity.issues)} ocorrências")
    parts.append("Lote ativo nesta sessão: " + ("sim" if batch_active else "não"))
    return "\n".join(parts) + "\n"


def install_excepthook():
    """Registra exceções não tratadas da GUI e das threads."""
    previous = sys.excepthook

    def hook(kind, value, tb):
        try:
            record("erro_inesperado", value)
        finally:
            previous(kind, value, tb)

    sys.excepthook = hook

    def thread_hook(args):
        try:
            record("erro_em_thread", args.exc_value)
        finally:
            thread_excepthook(args)

    threading.excepthook = thread_hook
