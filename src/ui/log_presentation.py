"""Somente apresentação: os nomes técnicos e o UTC dos arquivos nunca são regravados."""
from datetime import datetime, timezone
from src.services.identity import normalize_ra

EVENT_LABELS = {
    "LOGIN_SUCCESS": "Entrou no sistema", "LOGIN_FAILED": "Tentativa de entrada recusada",
    "LOGOUT": "Saiu do sistema", "APP_STARTED": "Iniciou a aplicação",
    "TCC_OPEN": "Iniciou consulta", "TCC_CLOSE": "Finalizou consulta",
    "TCC_ADDED": "Adicionou um TCC", "TCC_UPDATED": "Alterou metadados",
    "TCC_DELETED": "Excluiu um TCC", "TCC_ARCHIVED": "Arquivou um TCC",
    "TCC_RESTORED": "Restaurou um TCC", "TCC_REVIEWED": "Concluiu a revisão",
    "TCC_REEXTRACTED": "Reanalisou um documento", "DOCX_PREVIEW_CREATED": "Gerou a visualização de um DOCX",
    "DOCX_PREVIEW_FAILED": "Visualização de DOCX não gerada", "TCC_IMPORT_WARNING": "Aviso na importação",
    "BLOCKED_ACTION": "Tentativa de ação bloqueada",
    "METADATA_EXTRACTION_FAILED": "Falha ao analisar metadados",
    "METADATA_EXTRACTION_STARTED": "Iniciou análise de metadados",
    "METADATA_EXTRACTION_FINISHED": "Concluiu análise de metadados",
    "ENTRY_SYNC_FINISHED": "Concluiu importação da Entrada",
    "USER_SELF_REGISTERED": "Criou seu acesso local", "USER_CREATED": "Cadastrou um usuário",
    "USER_UPDATED": "Alterou um usuário", "USER_ENABLED": "Ativou um usuário",
    "USER_DISABLED": "Desativou um usuário", "PASSWORD_RESET": "Redefiniu uma senha",
    "INTEGRITY_CHECK_FINISHED": "Verificou problemas no acervo",
    "STORAGE_PATH_CHANGED": "Alterou configurações", "STORAGE_TEST_SUCCESS": "Testou acesso às pastas",
    "STORAGE_TEST_FAILED": "Falha no acesso às pastas", "UNSUPPORTED_DOCUMENT": "Formato de documento não suportado",
    "CAPTURE_PROTECTION_ENABLED": "Ativou proteção de captura", "CAPTURE_PROTECTION_DISABLED": "Proteção de captura desativada",
    "CAPTURE_PROTECTION_FAILED": "Proteção de captura indisponível",
    "DOCUMENT_RENDER_FAILED": "Falha ao exibir uma página",
    "ACCOUNTS_MIGRATED": "Migrou contas antigas após revisão",
    "TCC_TRASHED": "Enviou trabalho para Lixeira", "TCC_RESTORED_FROM_TRASH": "Restaurou um TCC da Lixeira",
    "LOGIN_THROTTLED": "Espera temporária após tentativas sem sucesso",
    "EMAIL_DOMAIN_ADDED": "Adicionou domínio de e-mail", "EMAIL_DOMAIN_UPDATED": "Alterou domínio de e-mail",
    "EMAIL_DOMAIN_ENABLED": "Ativou domínio de e-mail", "EMAIL_DOMAIN_DISABLED": "Desativou domínio de e-mail",
    "EMAIL_DOMAIN_REMOVED": "Removeu domínio de e-mail", "SHARED_SETTINGS_CHANGED": "Alterou preferências compartilhadas",
    "DOCUMENT_RUNTIME_FAILED": "Falha no processo de leitura de documentos",
    "DOCUMENT_RUNTIME_RESTARTED": "Processo de leitura de documentos reiniciado",
    "DOCUMENT_RUNTIME_LOST": "Consulta interrompida por reinício do processo de leitura",
    "APP_CLOSED": "Fechou a aplicação", "SESSION_EXPIRED": "Sessão encerrada por inatividade",
    "PASSWORD_CHANGED": "Alterou a própria senha", "PASSWORD_RECOVERY_ISSUED": "Gerou código de recuperação",
    "PASSWORD_RECOVERY_CANCELLED": "Cancelou código de recuperação", "PASSWORD_RECOVERY_COMPLETED": "Recuperou o acesso",
    "PASSWORD_RECOVERY_FAILED": "Tentativa de recuperação recusada",
    "COURSE_ADDED": "Cadastrou um curso", "COURSE_UPDATED": "Alterou um curso", "COURSE_ENABLED": "Ativou um curso",
    "COURSE_DISABLED": "Desativou um curso", "COURSE_REMOVED": "Removeu um curso",
    "BATCH_IMPORT_STARTED": "Iniciou importação em lote", "BATCH_IMPORT_FINISHED": "Concluiu importação em lote",
    "TRASH_OPERATION_RECOVERED": "Concluiu operação interrompida da Lixeira", "TRASH_OPERATION_PENDING": "Operação da Lixeira exige verificação",
    "TRASH_INFO_REBUILT": "Reconstruiu registro da Lixeira", "SESSION_STARTED": "Iniciou sessão",
    "ADMIN_RECOVERY_KEY_CREATED": "Configurou chave de recuperação administrativa",
    "ADMIN_RECOVERY_KEY_ROTATED": "Substituiu chave de recuperação administrativa",
    "ADMIN_RECOVERY_COMPLETED": "Recuperou acesso administrativo com chave",
    "ADMIN_RECOVERY_FAILED": "Tentativa de recuperação administrativa recusada",
}

EVENT_CATEGORIES = {
    "Acessos": {"LOGIN_SUCCESS", "LOGIN_FAILED", "LOGIN_THROTTLED", "LOGOUT", "APP_STARTED", "APP_CLOSED", "SESSION_EXPIRED",
               "USER_SELF_REGISTERED", "PASSWORD_CHANGED", "PASSWORD_RECOVERY_COMPLETED", "PASSWORD_RECOVERY_FAILED",
               "ADMIN_RECOVERY_COMPLETED"},
    "Consultas de TCCs": {"TCC_OPEN", "TCC_CLOSE"},
    "Operações do acervo": {"BATCH_IMPORT_STARTED", "BATCH_IMPORT_FINISHED", "TRASH_OPERATION_RECOVERED", "TRASH_INFO_REBUILT", "TCC_ADDED", "TCC_UPDATED", "TCC_REVIEWED", "TCC_REEXTRACTED", "DOCX_PREVIEW_CREATED", "DOCX_PREVIEW_FAILED", "TCC_ARCHIVED", "TCC_RESTORED", "TCC_DELETED",
               "TCC_TRASHED", "TCC_RESTORED_FROM_TRASH", "TCC_IMPORT_WARNING", "ENTRY_SYNC_FINISHED", "INTEGRITY_CHECK_FINISHED",
               "COURSE_ADDED", "COURSE_UPDATED", "COURSE_ENABLED", "COURSE_DISABLED", "COURSE_REMOVED"},
    "Usuários": {"USER_CREATED", "USER_UPDATED", "USER_ENABLED", "USER_DISABLED", "PASSWORD_RESET", "PASSWORD_RECOVERY_ISSUED",
                 "PASSWORD_RECOVERY_CANCELLED", "ACCOUNTS_MIGRATED"},
    "Sistema e diagnóstico": {"STORAGE_PATH_CHANGED", "STORAGE_TEST_SUCCESS", "STORAGE_TEST_FAILED", "SHARED_SETTINGS_CHANGED", "EMAIL_DOMAIN_ADDED",
                     "EMAIL_DOMAIN_UPDATED", "EMAIL_DOMAIN_ENABLED", "EMAIL_DOMAIN_DISABLED", "EMAIL_DOMAIN_REMOVED"},
    "Segurança": {"BLOCKED_ACTION", "CAPTURE_PROTECTION_ENABLED", "CAPTURE_PROTECTION_DISABLED", "CAPTURE_PROTECTION_FAILED",
                  "TRASH_OPERATION_PENDING", "ADMIN_RECOVERY_KEY_CREATED", "ADMIN_RECOVERY_KEY_ROTATED", "ADMIN_RECOVERY_FAILED"},
}
TECHNICAL_CATEGORY = "Sistema e diagnóstico"
USAGE_CATEGORIES = ("Acessos", "Consultas de TCCs", "Operações do acervo", "Usuários", "Segurança")


def event_category(event):
    for category, events in EVENT_CATEGORIES.items():
        if event in events:
            return category
    return TECHNICAL_CATEGORY  # eventos técnicos e códigos desconhecidos/antigos


def matches_log_identity(row, query):
    text = query.strip().casefold()
    if not text or text in f"{row.get('ra', '')} {row.get('userName', '')}".casefold():
        return True
    try:
        return normalize_ra(text) in normalize_ra(row.get("ra"), max_length=64)
    except ValueError:
        return False


def event_label(event):
    return EVENT_LABELS.get(event, f"Outro evento ({event})")


def local_datetime(row):
    raw = row.get("timestampUtc", row.get("timestamp", ""))
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone()
    except (ValueError, TypeError, AttributeError):
        return None


def local_day(row):
    value = local_datetime(row)
    return value.date().isoformat() if value else ""


def log_cells(row):
    value = local_datetime(row)
    name, ra = row.get("userName") or "Não identificado", row.get("ra") or ""
    duration = row.get("durationSeconds")
    return (value.strftime("%d/%m/%Y %H:%M:%S") if value else row.get("timestampUtc", row.get("timestamp", "")),
            f"{name} • {ra}" if ra else name,
            event_label(row.get("eventType", row.get("event_type", ""))),
            row.get("tccTitle", row.get("tcc_title")) or "—", row.get("computerName") or "—",
            f"{duration} s" if duration is not None else "—")
