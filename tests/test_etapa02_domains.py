"""Etapa 02: allowed e-mail domains managed by ADMIN (exact match, fail closed)."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import Mock

import pytest

from src.models.user import User
from src.services.authentication import LocalAuthenticationProvider
from src.services.email_domains import DEFAULT_DOMAINS, EmailDomainPolicy, EmailDomainPolicyUnavailable
from src.services.identity import normalize_email_domain
from src.services.user_repository import UserRepository

ADMIN = SimpleNamespace(role="ADMIN", nome="Equipe", ra="biblioteca")
STUDENT = SimpleNamespace(role="STUDENT", nome="Ana", ra="1")


@pytest.fixture
def users(tmp_path):
    repo = UserRepository(tmp_path / "Contas" / "users.json", tmp_path / "Dados" / "courses.json")
    repo.courses_path.parent.mkdir(parents=True)
    repo.courses_path.write_text(json.dumps(["ADS"]), encoding="utf-8")
    repo.bootstrap_admin("biblioteca", "Equipe da biblioteca", "senha-admin-1", "equipe@cps.sp.gov.br")
    return repo


def register(repo, email, ra="1001"):
    return repo.register_student(ra, "Ana Maria Silva", email, "ADS", "senha-aluno-1", "senha-aluno-1")


def test_default_is_aluno_cps_and_not_persisted(users):
    assert DEFAULT_DOMAINS == ("aluno.cps.sp.gov.br",)
    assert users.email_domains.active_domains() == ["aluno.cps.sp.gov.br"]
    assert not users.email_domains.is_persisted() and not users.email_domains.path.exists()


@pytest.mark.parametrize("email", ["usuario@aluno.cps.sp.gov.br", "  USUARIO@Aluno.CPS.sp.gov.br  "])
def test_exact_domain_is_accepted(users, email):
    assert register(users, email).email_institucional == "usuario@aluno.cps.sp.gov.br"


@pytest.mark.parametrize("email", ["usuario@aluno.cps.sp.gov.br.evil.com", "usuario@outro.aluno.cps.sp.gov.br",
                                   "usuario@cps.sp.gov.br", "usuario@fatec.sp.gov.br", "usuario@evilaluno.cps.sp.gov.br", ""])
def test_similar_or_sub_domains_are_refused(users, email):
    with pytest.raises(ValueError):
        register(users, email)


@pytest.mark.parametrize("raw, expected", [(" aluno.cps.sp.gov.br ", "aluno.cps.sp.gov.br"), ("@Fatec.SP.gov.br", "fatec.sp.gov.br")])
def test_domain_normalization(raw, expected):
    assert normalize_email_domain(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "@", "ana@aluno.cps.sp.gov.br", "https://aluno.cps.sp.gov.br", "aluno.cps.sp.gov.br/x",
                                 "*.cps.sp.gov.br", "aluno .cps.sp.gov.br", "semponto", "-x.com", "a..b.com", "x.com:443"])
def test_invalid_domains_are_rejected(raw):
    with pytest.raises(ValueError):
        normalize_email_domain(raw)


def test_admin_crud_with_events_and_duplicates(users):
    logger = Mock(); policy = EmailDomainPolicy(users.email_domains.path, logger)
    policy.add("@Fatec.sp.gov.br", ADMIN)
    with pytest.raises(ValueError, match="já está cadastrado"): policy.add("fatec.sp.gov.br", ADMIN)
    assert sorted(policy.active_domains()) == ["aluno.cps.sp.gov.br", "fatec.sp.gov.br"]
    policy.update("fatec.sp.gov.br", "etec.sp.gov.br", ADMIN)
    with pytest.raises(ValueError, match="já está cadastrado"): policy.update("etec.sp.gov.br", "aluno.cps.sp.gov.br", ADMIN)
    policy.set_active("etec.sp.gov.br", False, ADMIN)
    assert policy.active_domains() == ["aluno.cps.sp.gov.br"]
    policy.set_active("etec.sp.gov.br", True, ADMIN)
    policy.remove("etec.sp.gov.br", ADMIN)
    assert [row["domain"] for row in policy.list()] == ["aluno.cps.sp.gov.br"]
    stored = json.loads(policy.path.read_text(encoding="utf-8"))
    assert stored["domains"][0]["domain"] == "aluno.cps.sp.gov.br" and "@" not in json.dumps(stored).replace("updated_by", "")
    events = [call.args[0] for call in logger.event.call_args_list]
    assert events == ["EMAIL_DOMAIN_ADDED", "EMAIL_DOMAIN_UPDATED", "EMAIL_DOMAIN_DISABLED", "EMAIL_DOMAIN_ENABLED", "EMAIL_DOMAIN_REMOVED"]


def test_last_active_domain_cannot_be_disabled_or_removed(users):
    policy = users.email_domains
    with pytest.raises(ValueError, match="ao menos um"): policy.set_active("aluno.cps.sp.gov.br", False, ADMIN)
    with pytest.raises(ValueError, match="ao menos um"): policy.remove("aluno.cps.sp.gov.br", ADMIN)


def test_student_cannot_change_domains(users):
    for call in (lambda: users.email_domains.add("x.com", STUDENT), lambda: users.email_domains.remove("aluno.cps.sp.gov.br", STUDENT),
                 lambda: users.email_domains.set_active("aluno.cps.sp.gov.br", False, None)):
        with pytest.raises(PermissionError): call()
    assert not users.email_domains.path.exists()


@pytest.mark.parametrize("content", ["{inválido", "[]", json.dumps({"domains": [{"domain": "*.x.com", "active": True}]}),
                                     json.dumps({"domains": [{"domain": "a.com", "active": "sim"}]}),
                                     json.dumps({"domains": [{"domain": "a.com", "active": True}, {"domain": "A.com", "active": True}]})])
def test_invalid_policy_file_fails_closed(users, content):
    users.email_domains.path.parent.mkdir(parents=True, exist_ok=True)
    users.email_domains.path.write_text(content, encoding="utf-8")
    with pytest.raises(EmailDomainPolicyUnavailable):
        register(users, "ana@aluno.cps.sp.gov.br")
    assert users.students_path.exists() is False or "ana@" not in users.students_path.read_text(encoding="utf-8")


def test_unreadable_policy_file_fails_closed(users):
    users.email_domains.add("fatec.sp.gov.br", ADMIN)
    original = Path.read_text
    def denied(self, *args, **kwargs):
        if self == users.email_domains.path: raise PermissionError("negado")
        return original(self, *args, **kwargs)
    with mock.patch.object(Path, "read_text", denied):
        with pytest.raises(EmailDomainPolicyUnavailable):
            register(users, "ana@aluno.cps.sp.gov.br")


def test_existing_accounts_survive_domain_changes(users):
    users.email_domains.add("fatec.sp.gov.br", ADMIN)
    old = register(users, "antiga@fatec.sp.gov.br")
    users.email_domains.remove("fatec.sp.gov.br", ADMIN)
    auth = LocalAuthenticationProvider(users)
    assert auth.authenticate("antiga@fatec.sp.gov.br", "senha-aluno-1").user_id == old.id
    current = users.find(old.ra); current.nome = "Ana Maria Souza"
    users.update(current)  # unchanged e-mail is not re-validated
    assert users.find(old.ra).email_institucional == "antiga@fatec.sp.gov.br"


def test_admin_changes_and_creations_of_students_follow_policy(users):
    student = register(users, "ana@aluno.cps.sp.gov.br")
    current = users.find(student.ra); current.email_institucional = "ana@gmail.com"
    with pytest.raises(ValueError, match="domínio autorizado"): users.update(current)
    current.email_institucional = "ana.nova@aluno.cps.sp.gov.br"; users.update(current)
    with pytest.raises(ValueError, match="domínio autorizado"):
        users.create("2002", "Bruno Costa", "senha-aluno-1", "bruno@outlook.com")
    assert users.create("2003", "Carla Dias", "senha-aluno-1", "carla@aluno.cps.sp.gov.br").role == "STUDENT"


def test_admin_identifiers_are_not_restricted_by_student_domains(users):
    other = users.create("coordenacao", "Coordenação", "senha-admin-2", "coord@cps.sp.gov.br", role="ADMIN")
    assert other.role == "ADMIN" and other.email_institucional == "coord@cps.sp.gov.br"
