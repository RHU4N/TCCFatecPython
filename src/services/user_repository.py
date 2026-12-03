"""Contas em arquivos separados por confiança, com locks e escrita atômica.

Contas/admins.json e a pasta que o contém DEVEM ser protegidos das contas
Windows dos alunos. Só Contas/students aceita escrita para o autocadastro.
Nenhum campo de perfil do JSON de alunos ou do legado concede ADMIN. O
programa não altera ACLs.

O aplicativo não separa perfis sozinho quando alunos e equipe usam a mesma
identidade Windows: quem grava admins.json pelo programa também o grava pelo
Explorer. Contas/installation.json apenas distingue instalação nova de uma
existente que perdeu os administradores; não é barreira contra quem pode
alterar a pasta inteira.
"""
import json
import platform
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from src.models.user import User
from src.services.authentication import LocalAuthenticationProvider
from src.services.course_catalog import CourseCatalog
from src.services.email_domains import EmailDomainPolicy, FILE_NAME as EMAIL_DOMAINS_FILE
from src.services.identity import (normalize_ra, normalize_email, normalize_admin_identifier,
                                   normalize_full_name, require_valid_email, validate_new_password)
from src.storage.path_safety import reject_links
from src.storage.shared_file import read_shared_text, atomic_write_json, shared_file_lock, strict_exists

INSTALLATION_MARKER = "installation.json"


class BootstrapAlreadyCompleted(ValueError):
    """Outra estação criou o primeiro administrador antes."""
    pass


class LegacyAccountsMigrationRequired(ValueError):
    """Há ADMIN no formato antigo; a migração revisada deve ocorrer primeiro."""
    pass


class BootstrapBlocked(ValueError):
    """Instalação existente sem administradores legíveis: nunca refazer a configuração inicial."""


class AccountStoreUnavailable(RuntimeError):
    """Falha de rede ou permissão, diferente de dados inválidos."""


class UserRepository:
    """Leitura e gravação das contas de uma biblioteca.

    Os limites do RA são conservadores e configuráveis; não há tamanho oficial
    presumido.
    """
    def __init__(self, path, courses_path=None, *, ra_min_length=1, ra_max_length=20, email_domains=None):
        self.path = Path(path).absolute()  # entrada antiga: nunca regravada nem apagada
        prefix = "" if self.path.name.casefold() == "users.json" else self.path.stem + "-"
        self.admins_path = self.path.with_name(prefix + "admins.json")
        self.students_path = self.path.parent / (prefix + "students") / "users.json"
        self.marker_path = self.path.with_name(prefix + INSTALLATION_MARKER)
        self.courses_path = Path(courses_path).absolute() if courses_path else self.path.parent.parent / "Dados" / "courses.json"
        self.email_domains = email_domains or EmailDomainPolicy(self.courses_path.parent / EMAIL_DOMAINS_FILE)
        self.ra_min_length, self.ra_max_length = ra_min_length, ra_max_length

    def _ra(self, value):
        return normalize_ra(value, min_length=self.ra_min_length, max_length=self.ra_max_length)

    def _read_raw(self, path):
        """Linhas do JSON; ausência devolve [], e rede/permissão geram AccountStoreUnavailable."""
        try:
            reject_links(path)
            if not strict_exists(path):
                return []
            text = read_shared_text(path)
        except OSError as error:
            raise AccountStoreUnavailable("Não foi possível ler as contas da biblioteca (rede ou permissão). Tente novamente ou procure o suporte.") from error
        try:
            value = json.loads(text)
            if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
                raise ValueError
            return value
        except (json.JSONDecodeError, TypeError, ValueError) as error:
            raise ValueError("O arquivo de contas está inválido. Solicite a revisão pela administração.") from error

    def _decode(self, rows, store):
        """Converte as linhas. O perfil vem do arquivo de origem, nunca do conteúdo."""
        users = []
        for row in rows:
            try:
                user = User.from_dict(row)
                user.account_store = store
                user.role = "ADMIN" if store == "admin" else "STUDENT"
                if store == "admin":
                    user.ra = normalize_admin_identifier(user.ra) if str(user.ra or "").strip() else ""
                    user.email_institucional = normalize_email(user.email_institucional)
                    if not user.email_institucional and not user.ra:
                        raise ValueError
                else:
                    user.ra = self._ra(user.ra)
                    user.email_institucional = normalize_email(user.email_institucional)
                users.append(user)
            except (TypeError, ValueError, AttributeError) as error:
                raise ValueError("Uma conta possui dados inválidos. Revise o cadastro ou a migração legada.") from error
        return users

    def _admins(self):
        return self._decode(self._read_raw(self.admins_path), "admin")

    def _students(self):
        try:
            present = strict_exists(self.students_path)
        except OSError as error:
            raise AccountStoreUnavailable("Não foi possível ler as contas dos alunos (rede ou permissão).") from error
        if present:
            return self._decode(self._read_raw(self.students_path), "student")
        # Compatibilidade somente leitura. ADMIN antigo exige escolha explícita do operador.
        rows = [row for row in self._read_raw(self.path) if row.get("role", "STUDENT") != "ADMIN"]
        return self._decode(rows, "student")

    @staticmethod
    def _identities(user):
        return {value for value in (user.ra.casefold(), user.email_institucional.casefold()) if value}

    def _visible_students(self, admins, students):
        """Alunos que não repetem ID, RA ou e-mail de um administrador."""
        admin_ids = {user.id for user in admins}
        reserved = set().union(*(self._identities(user) for user in admins)) if admins else set()
        return [user for user in students if user.id not in admin_ids and not self._identities(user).intersection(reserved)]

    def list(self):
        admins = self._admins()
        return admins + self._visible_students(admins, self._students())

    def _lookup(self, users, identifier, *, administrative=False):
        try:
            value = normalize_email(identifier) if "@" in identifier else (normalize_admin_identifier(identifier) if administrative else self._ra(identifier))
        except (ValueError, TypeError):
            return None
        matches = [user for user in users if value in self._identities(user)]
        # Identidade antiga ambígua é recusada, em vez de escolher uma senha.
        return matches[0] if len(matches) == 1 else None

    def find_admin(self, identifier):
        """Administrador por e-mail ou identificador, somente em admins.json."""
        return self._lookup(self._admins(), identifier, administrative=True)

    def find(self, identifier):
        admins = self._admins()
        admin = self._lookup(admins, identifier, administrative=True)
        if admin:
            return admin  # um aluno nunca encobre um administrador
        return self._lookup(self._visible_students(admins, self._students()), identifier)

    def is_empty(self):
        return not self.list()

    def _check_legacy_bootstrap(self):
        if any(row.get("role") == "ADMIN" for row in self._read_raw(self.path)):
            raise LegacyAccountsMigrationRequired("Contas antigas encontradas. A administração deve revisar e executar scripts/migrate_accounts.py antes do primeiro acesso nesta versão. Nenhum ADMIN será aceito automaticamente de users.json.")

    def _check_existing_installation(self):
        """Recusa um novo primeiro ADMIN quando a instalação já tem histórico."""
        try:
            marker = strict_exists(self.marker_path)
        except OSError as error:
            raise AccountStoreUnavailable("Não foi possível verificar a instalação (rede ou permissão).") from error
        if marker:
            raise BootstrapBlocked("Esta biblioteca já foi configurada, mas a lista de administradores não foi encontrada. "
                                   "Nenhum novo administrador será criado automaticamente. O responsável deve restaurar Contas/admins.json a partir de backup.")
        if self._read_raw(self.students_path):
            raise BootstrapBlocked("Existem contas de alunos, mas a lista de administradores não foi encontrada. "
                                   "Nenhum novo administrador será criado automaticamente. O responsável deve restaurar Contas/admins.json a partir de backup.")

    def needs_bootstrap(self):
        """True somente numa instalação nova comprovada; qualquer dúvida gera erro."""
        if self._admins():
            return False
        self._check_legacy_bootstrap()
        self._check_existing_installation()
        return True

    def _write_marker(self):
        try:
            reject_links(self.marker_path)
            atomic_write_json(self.marker_path, {"version": 1, "initialized_at_utc": datetime.now(timezone.utc).isoformat(),
                                                 "computer": platform.node()})
        except (OSError, ValueError):
            # A existência de alunos ainda impede refazer a configuração inicial por engano.
            pass

    def validate_administrative_store(self):
        self._admins()

    def registration_courses(self):
        """Nomes dos cursos ATIVOS."""
        return CourseCatalog(self.courses_path).active_names()

    def register_student(self, ra, nome, email, curso, password, confirmation):
        """Primeiro acesso do aluno: valida e grava em Contas/students, sempre STUDENT.

        ``curso`` é aceito por compatibilidade e ignorado: o aluno não informa curso
        e consulta os trabalhos de todos. Contas antigas mantêm o que já têm.
        """
        if not self._admins():
            raise ValueError("A biblioteca precisa configurar o primeiro administrador.")
        validate_new_password(password, confirmation)
        nome = normalize_full_name(nome)
        email = self.email_domains.require_allowed(email)
        return self._create(ra, nome, password, email, "STUDENT", bootstrap=False)

    def registration_domains(self):
        return self.email_domains.active_domains()

    @contextmanager
    def _write_lock(self, administrative=False):
        """Lock das contas. A ordem (alunos, depois administradores) é fixa para não haver impasse."""
        # Toda gravação decide unicidade sob o lock da pasta gravável dos alunos.
        # Fluxos de aluno nunca criam lock na pasta administrativa protegida.
        reject_links(self.students_path)
        with shared_file_lock(self.students_path):
            if administrative:
                reject_links(self.admins_path)
                with shared_file_lock(self.admins_path):
                    yield
            else:
                yield

    def _write(self, path, users):
        reject_links(path)
        atomic_write_json(path, [user.to_dict() for user in users])

    def bootstrap_admin(self, *args, email="", password="", ra="", nome=""):
        """Cria o primeiro ADMIN. Aceita (e-mail, senha) e as assinaturas posicionais antigas."""
        if len(args) == 0:
            email = require_valid_email(email) if not str(ra or "").strip() else normalize_email(email)
        elif len(args) == 2:
            email, password = args
            email, ra, nome = require_valid_email(email), "", ""
        elif len(args) == 3:
            ra, nome, password = args
        elif len(args) == 4:
            ra, nome, password, email = args
        else:
            raise TypeError("bootstrap_admin espera (email, password) ou parâmetros nomeados.")
        return self._create(ra, nome, password, email, "ADMIN", bootstrap=True)

    def create(self, ra="", nome="", password="", email="", role="STUDENT", curso=""):
        return self._create(ra, nome, password, email, role, bootstrap=False, curso=self._registered_course(curso) if role == "STUDENT" else "")

    def _registered_course(self, curso):
        """Nome canônico de um curso cadastrado ("" permitido). Nunca cria curso."""
        if not str(curso or "").strip():
            return ""
        row = CourseCatalog(self.courses_path).resolve(curso)
        if row is None:
            raise ValueError("Selecione um curso cadastrado. Cursos novos são criados em Administração > Cursos.")
        return row["nome"]

    def _create(self, ra, nome, password, email, role, bootstrap, curso=""):
        self._validate_role(role)
        if role == "ADMIN":
            ra = normalize_admin_identifier(ra) if str(ra or "").strip() else ""
            nome = " ".join(str(nome or "").split())
            email = require_valid_email(email) if not ra else normalize_email(email)
            if not email and not ra:
                raise ValueError("Informe um endereço de e-mail válido para o administrador.")
            if not password:
                raise ValueError("Informe a senha.")
        else:
            ra = self._ra(ra)
            nome, email = str(nome or "").strip(), normalize_email(email)
            if not nome or not password:
                raise ValueError("RA/identificador, nome e senha são obrigatórios.")
            nome = " ".join(nome.split())
            if email:
                # Aluno criado pelo ADMIN segue a mesma regra de domínio do autocadastro.
                email = self.email_domains.require_allowed(email)
        validate_new_password(password)
        hashed, salt = LocalAuthenticationProvider.hash_password(password)
        with self._write_lock(administrative=role == "ADMIN"):
            admins, students = self._admins(), self._students()
            if role == "ADMIN" and not bootstrap and not admins:
                raise ValueError("Use a configuração inicial ou a migração revisada para criar o primeiro ADMIN.")
            if bootstrap:
                if admins:
                    raise BootstrapAlreadyCompleted("A configuração inicial já foi concluída em outro computador. Faça login.")
                self._check_legacy_bootstrap()
                self._check_existing_installation()
            if self._identity_exists(admins + students, ra, email):
                raise ValueError("RA ou e-mail já cadastrado.")
            user = User(str(uuid.uuid4()), ra, nome, email, role, True, hashed, salt, curso=curso)
            user.account_store = "admin" if role == "ADMIN" else "student"
            target, rows = (self.admins_path, admins) if role == "ADMIN" else (self.students_path, students)
            self._write(target, rows + [user])
            if bootstrap:
                self._write_marker()
            return user

    def _current(self, user, admins, students):
        """Conta relida do disco que corresponde à carregada pela tela."""
        if user.account_store == "student" and any(item.id == user.id for item in admins):
            raise ValueError("O perfil desta conta mudou. Atualize a lista de usuários.")
        rows = admins if user.account_store == "admin" else self._visible_students(admins, students)
        if not user.account_store:
            rows = admins + self._visible_students(admins, students)
        matches = [item for item in rows if item.id == user.id]
        if len(matches) != 1:
            raise ValueError("Usuário não encontrado ou identificador ambíguo. Atualize a lista.")
        return matches[0]

    def update(self, user, expected_updated_at=None):
        """Edita a conta. ``expected_updated_at`` é o valor carregado pela tela: se o
        disco tiver outro, uma estação diferente alterou a conta e nada é sobrescrito.
        """
        self._validate_role(user.role)
        administrative = user.account_store == "admin" or user.role == "ADMIN" or not user.account_store
        with self._write_lock(administrative=administrative):
            admins, students = self._admins(), self._students()
            current = self._current(user, admins, students)
            if expected_updated_at is not None and current.updated_at != expected_updated_at:
                raise ValueError("Esta conta foi alterada em outro computador. Atualize a lista antes de salvar.")
            if user.role == "ADMIN":
                ra = normalize_admin_identifier(user.ra) if str(user.ra or "").strip() else ""
                nome = " ".join(str(user.nome or "").split())
                email = require_valid_email(user.email_institucional) if not ra else normalize_email(user.email_institucional)
                if not email and not ra:
                    raise ValueError("Informe o e-mail do administrador.")
            else:
                ra = self._ra(user.ra)
                nome, email = str(user.nome or "").strip(), normalize_email(user.email_institucional)
                if not nome:
                    raise ValueError("RA e nome são obrigatórios.")
                if email and email != current.email_institucional:
                    # Só um e-mail alterado é conferido: contas existentes não são bloqueadas porque
                    # a lista de domínios mudou depois.
                    email = self.email_domains.require_allowed(email)
            if self._identity_exists(admins + students, ra, email, exclude_id=current.id):
                raise ValueError("RA ou e-mail já cadastrado para outro usuário.")
            if current.role == "ADMIN" and current.active and (user.role != "ADMIN" or not user.active):
                if sum(item.active for item in admins) <= 1:
                    raise ValueError("Não é permitido remover o último ADMIN ativo.")
            curso = current.curso
            if user.role == "STUDENT" and " ".join(str(user.curso or "").split()) != current.curso:
                curso = self._registered_course(user.curso)
            current.ra, current.nome, current.email_institucional, current.curso = ra, nome, email, curso
            current.role, current.active = user.role, bool(user.active)
            current.updated_at = datetime.now(timezone.utc).isoformat()
            if current.account_store == "admin" and user.role == "STUDENT":
                # O arquivo de administradores é o ponto de confirmação. Uma queda antes dele
                # mantém o ADMIN anterior; a cópia entre os alunos não concede nada.
                old_students = students
                students = [item for item in students if item.id != user.id] + [current]
                self._write(self.students_path, students)
                try:
                    self._write(self.admins_path, [item for item in admins if item.id != user.id])
                except Exception:
                    self._write(self.students_path, old_students)
                    raise
                current.account_store = "student"
            elif user.role == "ADMIN":
                current.account_store = "admin"
                # A promoção é uma única gravação protegida. A cópia antiga entre os alunos é
                # inofensiva e fica encoberta pelo administrador.
                self._write(self.admins_path, [item for item in admins if item.id != user.id] + [current])
            else:
                current.account_store = "student"
                self._write(self.students_path, [item for item in students if item.id != user.id] + [current])
            user.ra, user.email_institucional = current.ra, current.email_institucional
            user.updated_at, user.account_store = current.updated_at, current.account_store
            return user

    def reset_password(self, user, password, temporary=False):
        """Redefinição administrativa. ``temporary=True`` exige troca no próximo login."""
        return self._set_password(user, password, must_change=bool(temporary))

    def change_password(self, user_id, current_password, new_password, confirmation):
        """Troca pelo próprio usuário autenticado (exige a senha atual)."""
        validate_new_password(new_password, confirmation)
        user = next((item for item in self.list() if item.id == user_id), None)
        if user is None or not LocalAuthenticationProvider.verify_password(current_password, user.password_hash, user.password_salt):
            raise ValueError("A senha atual não confere.")
        if current_password == new_password:
            raise ValueError("A nova senha deve ser diferente da atual.")
        return self._set_password(user, new_password, must_change=False, expected_hash=user.password_hash)

    def _set_password(self, user, password, must_change, expected_hash=None, expected_changed_at=None, minimum_change=None):
        """Único caminho de gravação de senhas, sempre com salt novo.

        As expectativas opcionais são reconferidas sob o lock, para que duas estações
        não consumam a mesma troca. ``minimum_change`` garante que a data gravada não
        seja anterior à emissão do código usado.
        """
        validate_new_password(password)
        password_hash, password_salt = LocalAuthenticationProvider.hash_password(password)
        administrative = user.account_store != "student"
        with self._write_lock(administrative=administrative):
            admins, students = self._admins(), self._students()
            current = self._current(user, admins, students)
            if expected_hash is not None and current.password_hash != expected_hash:
                raise ValueError("A senha desta conta foi alterada em outro computador. Tente novamente.")
            if expected_changed_at is not None and current.password_changed_at != expected_changed_at:
                raise ValueError("Esta credencial já foi utilizada ou substituída.")
            wall_time = datetime.now(timezone.utc)
            # Consumo de código deve ser persistido como igual ou posterior
            # à emissão, mesmo se o relógio da estação estudante estiver atrasado.
            now = max(wall_time, minimum_change).isoformat() if minimum_change else wall_time.isoformat()
            current.password_hash, current.password_salt = password_hash, password_salt
            current.must_change_password, current.password_changed_at, current.updated_at = must_change, now, now
            rows, target = (admins, self.admins_path) if current.account_store == "admin" else (students, self.students_path)
            self._write(target, rows)
            user.password_hash, user.password_salt, user.updated_at = password_hash, password_salt, current.updated_at
            user.must_change_password, user.password_changed_at = must_change, now
            return user

    def get(self, user_id):
        return next((item for item in self.list() if item.id == user_id), None)

    @staticmethod
    def _validate_role(role):
        if role not in {"STUDENT", "ADMIN"}:
            raise ValueError("Perfil inválido.")

    @staticmethod
    def _identity_exists(users, ra, email, exclude_id=None):
        identities = {value for value in (ra.casefold(), email.casefold()) if value}
        return any(item.id != exclude_id and bool(identities.intersection(UserRepository._identities(item))) for item in users)
