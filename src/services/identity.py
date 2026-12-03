"""Identificadores locais: validar o formato nunca comprova um RA oficial da Fatec.

Regras adaptadas da referência SGE-FATEC (normalização e domínio exato do
e-mail, senha com letra e número, nome completo com duas palavras). Nada aqui
prova que a caixa de e-mail existe ou pertence a quem digita.
"""
import re
from src.services.library_paths import normalize_text

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 256
PASSWORD_HINT = "Crie uma senha própria para a biblioteca: ao menos 8 caracteres, com letras e números. Não use sua senha institucional."
_DOMAIN_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN_PATTERN = re.compile(rf"{_DOMAIN_LABEL}(?:\.{_DOMAIN_LABEL})+")


def normalize_ra(value, *, min_length=1, max_length=20):
    """Remove pontuação e preserva zeros à esquerda. Os limites são configuráveis."""
    if not 1 <= min_length <= max_length <= 64:
        raise ValueError("Limites de tamanho do RA inválidos.")
    text = str(value or "")
    if len(text) > 128 or not re.fullmatch(r"[0-9.\-\s]+", text):
        raise ValueError("Informe um RA numérico; use apenas dígitos, espaços, pontos ou hífens. O formato não comprova matrícula na Fatec.")
    canonical = re.sub(r"[.\-\s]", "", text)
    if not min_length <= len(canonical) <= max_length:
        raise ValueError(f"O RA deve conter de {min_length} a {max_length} dígitos. Isso não verifica sua existência na Fatec.")
    return canonical


def normalize_email(value):
    """E-mail canônico (sem espaços nas pontas e sem diferença de caixa) ou ""."""
    text = str(value or "").strip().casefold()
    if text and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", text):
        raise ValueError("Informe um e-mail válido, sem espaços internos.")
    return text


def require_valid_email(value):
    """Exige e-mail sintaticamente válido, de qualquer domínio (contas ADMIN offline)."""
    email = normalize_email(value)
    if not email:
        raise ValueError("Informe um endereço de e-mail válido.")
    return email


def email_domain(email):
    """Domínio de um e-mail já normalizado ("" quando ausente)."""
    return email.rsplit("@", 1)[1] if "@" in email else ""


def normalize_email_domain(value):
    """Aceita só a parte após o @. Tolera caixa, espaços nas pontas e um @ inicial."""
    text = str(value or "").strip().casefold()
    text = text[1:] if text.startswith("@") else text
    if not text:
        raise ValueError("Informe o domínio, por exemplo aluno.cps.sp.gov.br.")
    if any(character.isspace() for character in text):
        raise ValueError("O domínio não pode conter espaços.")
    if "@" in text:
        raise ValueError("Informe somente a parte depois do @, não o e-mail completo.")
    if "://" in text or "/" in text or ":" in text or "?" in text or "#" in text:
        raise ValueError("Informe somente o domínio, sem endereço de site.")
    if "*" in text:
        raise ValueError("Curingas não são permitidos; cadastre cada domínio exato.")
    if len(text) > 253 or not _DOMAIN_PATTERN.fullmatch(text):
        raise ValueError("Domínio em formato inválido.")
    return text


def validate_new_password(password, confirmation=None):
    """Regra de senhas criadas ou trocadas a partir de agora; hashes antigos continuam válidos."""
    text = password if isinstance(password, str) else ""
    if confirmation is not None and text != confirmation:
        raise ValueError("As senhas não conferem.")
    if len(text) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"A senha deve ter ao menos {PASSWORD_MIN_LENGTH} caracteres.")
    if len(text) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"A senha pode ter no máximo {PASSWORD_MAX_LENGTH} caracteres.")
    if not any(character.isalpha() for character in text) or not any(character.isdigit() for character in text):
        raise ValueError("A senha deve conter ao menos uma letra e um número.")
    return text


def normalize_full_name(value):
    text = " ".join(str(value or "").split())
    if len(text) < 5 or len(text.split(" ")) < 2:
        raise ValueError("Informe o nome completo (nome e sobrenome).")
    if len(text) > 120:
        raise ValueError("O nome pode ter no máximo 120 caracteres.")
    return text


def normalize_admin_identifier(value):
    text = str(value or "").strip()
    try:
        return normalize_ra(text)
    except ValueError:
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", text):
            return text.casefold()
        raise ValueError("Use um RA ou identificador administrativo com letras ASCII, números, ponto, hífen ou sublinhado.") from None


def login_key(identifier):
    """Chave canônica usada só para contar tentativas (nunca vai ao disco)."""
    text = str(identifier or "").strip()
    if "@" in text:
        try:
            return normalize_email(text) or text.casefold()
        except ValueError:
            return text.casefold()
    try:
        return normalize_ra(text, max_length=64)
    except ValueError:
        return text.casefold()


def mask_identifier(identifier):
    """Dica curta e não reversível para registrar falhas no histórico."""
    text = str(identifier or "").strip()
    if not text:
        return "vazio"
    if "@" in text:
        local, _, domain = text.partition("@")
        return (local[:1] or "?") + "***@" + domain.casefold()[:80]
    return "***" + text[-2:] if len(text) > 3 else "***"


def matches_user_query(user, query):
    text = normalize_text(query)
    if text in normalize_text(f"{user.ra} {user.nome} {user.email_institucional}"):
        return True
    try:
        return normalize_ra(text) in user.ra
    except ValueError:
        return False
