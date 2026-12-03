"""Acervo em pastas: TCCs/<curso>/<UUID>/{document.*, metadata.json}.

Não existe banco nem índice central: cada pasta de registro é a fonte de
verdade. Invariantes:

- toda criação, edição ou movimentação ocorre em ``catalog_transaction``;
- consulta e atualização do catálogo nunca criam locks nem arquivos;
- um registro é publicado com um único rename da pasta já pronta;
- documentos nunca são apagados: o máximo é o rename para a Lixeira;
- toda movimentação grava antes a intenção em Dados/operacoes (diário), para
  que uma queda possa ser concluída ou descartada com segurança.

TCCs, Lixeira e Dados precisam estar no mesmo volume; entre volumes o rename
deixaria de ser atômico e a operação é recusada.
"""

import json
import hashlib
import os
import platform
import shutil
import tempfile
import time
import uuid
import threading
from contextlib import contextmanager
from typing import NamedTuple
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from src.models.tcc import Tcc
from src.services.hash_service import compute_sha256
from src.services.document_handlers import handler_for
from src.services.library_paths import normalize_text, safe_course_folder_name
from src.storage.shared_file import atomic_write_json, retry_sharing_violation, shared_file_lock, strict_exists
from src.storage.path_safety import (assert_no_links, controlled_path, is_link_entry, reject_links,
                                     relative_document_path, safe_record_id, iter_controlled_files)

TRASH_INFO = "deletion_info.json"
TRASH_INFO_UNREADABLE = "deletion_info.ilegivel.json"
OP_TRASH, OP_RESTORE, OP_MOVE_COURSE = "LIXEIRA", "RESTAURACAO", "MUDANCA_CURSO"
# Derivado de consulta de um DOCX. O ponto inicial o mantém fora da varredura de
# documentos (inclusive na 1.0.1); ele acompanha a pasta em backup, Lixeira e mudança de curso.
PREVIEW_NAME, PREVIEW_INFO = ".visualizacao.pdf", ".visualizacao.json"
_CROSS_VOLUME_ERRORS = {17, 18}  # Windows ERROR_NOT_SAME_DEVICE / POSIX EXDEV
_catalog_transactions = threading.local()


class DuplicateDocument(ValueError):
    """O mesmo conteúdo (SHA-256) já existe no acervo, arquivado ou na Lixeira."""
    def __init__(self, title, ident, origin="acervo"):
        self.title, self.ident, self.origin = title, ident, origin
        super().__init__("Este documento já está " + ("na Lixeira; restaure-o em vez de importar novamente." if origin == "lixeira" else "cadastrado no acervo."))


class IndexedRecord(NamedTuple):
    """Dados mínimos de um registro para a conferência de duplicidade."""
    id: str
    titulo: str
    sha256: str
    referencia_documento: str
    nome_arquivo_original: str
    status: str


class _ContentIndex:
    """Cache por instância do que está gravado no acervo e na Lixeira.

    Não é fonte de verdade: a cada conferência (sob o lock do catálogo) todas
    as pastas são enumeradas por NOME e só os metadados novos ou alterados
    (tamanho e mtime do próprio arquivo) são relidos. Pastas removidas saem do
    índice; metadados inválidos continuam bloqueando gravações.
    """

    def __init__(self):
        self.records = {}   # pasta relativa -> (carimbo, IndexedRecord)
        self.invalid = {}   # pasta relativa -> carimbo
        self.trash = {}     # pasta da Lixeira -> (carimbo, linha de list_trash)


def _stamp(*paths):
    """(tamanho, mtime_ns) de cada arquivo, ou None quando ausente."""
    values = []
    for path in paths:
        try:
            info = os.stat(path)
            values.append((info.st_size, info.st_mtime_ns))
        except FileNotFoundError:
            values.append(None)
    return tuple(values)


def preview_state(document, digest, verify=True):
    """"ausente", "valida" ou "invalida" para o PDF derivado ao lado do DOCX.

    O vínculo é o SHA-256 do original gravado no registro: um derivado de outro
    documento, alterado ou incompleto nunca é exibido.
    """
    pdf, info = Path(document).with_name(PREVIEW_NAME), Path(document).with_name(PREVIEW_INFO)
    if not strict_exists(pdf) and not strict_exists(info):
        return "ausente"
    try:
        reject_links(pdf)
        raw = _read_json(reject_links(info))
        ok = (isinstance(raw, dict) and bool(digest) and str(raw.get("origem_sha256", "")).casefold() == digest.casefold()
              and pdf.is_file() and (not verify or compute_sha256(pdf).casefold() == str(raw.get("sha256", "")).casefold()))
    except (OSError, ValueError):
        ok = False
    return "valida" if ok else "invalida"


def metadata_revision(raw):
    """Impressão do metadata.json usada para detectar edição feita em outra estação."""
    return hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _read_json(path, attempts=4):
    """Lê um JSON que outra estação pode estar substituindo neste instante.

    ``os.replace`` no Windows/SMB pode negar a abertura por um momento; repetir
    evita que o registro suma de uma atualização do catálogo.
    """
    for attempt in range(attempts):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8-sig"))
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(.05 * (attempt + 1))
    raise OSError("Leitura não concluída.")


class CatalogReadIncomplete(ConnectionError):
    """A varredura não viu o acervo inteiro (rede/permissão). Nunca trate como acervo vazio."""


CATALOG_CONFLICT_MESSAGE = "Este trabalho foi atualizado em outra estação. Atualize os dados antes de salvar novamente."


class CatalogConflict(ValueError):
    """O registro mudou em outra estação depois de carregado; nada foi gravado."""
    def __init__(self):
        super().__init__(CATALOG_CONFLICT_MESSAGE)


class RestoreConflict(FileExistsError):
    """Restauração bloqueada por outro registro; nada foi alterado."""

    def __init__(self, message, conflicting_id="", conflicting_title="", conflicting_reference=""):
        super().__init__(message)
        self.conflicting_id = conflicting_id
        self.conflicting_title = conflicting_title
        self.conflicting_reference = conflicting_reference


class LocalFolderStorage:
    """Operações do acervo numa LibraryRoot local ou SMB.

    ``journal_root`` e ``trash_root`` só são informados em testes e integrações;
    por padrão derivam da própria biblioteca.
    """
    def __init__(self, root, courses_path=None, trash_root=None, journal_root=None):
        self.root = Path(root).absolute()
        self.startup_error = None
        self.last_scan_incomplete = False
        self.last_scan_invalid = []
        try:
            reject_links(self.root)
            if not strict_exists(self.root):
                self.root.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self.startup_error = error
        # O aplicativo informa Dados/courses.json. O fallback preserva integrações legadas.
        self.courses_path = Path(courses_path).absolute() if courses_path else self.root / "courses.json"
        # Lixeira fica ao lado de TCCs, no mesmo compartilhamento, para que a
        # movimentação seja um rename atômico e não uma cópia.
        self.trash_root = Path(trash_root).absolute() if trash_root else self.root.parent / "Lixeira"
        # Diário de operações (Dados/operacoes): registra a intenção ANTES de
        # mover pastas, para que uma interrupção possa ser identificada e
        # concluída ou desfeita com segurança.
        data_root = Path(courses_path).absolute().parent if courses_path else self.root.parent / "Dados"
        self.journal_root = Path(journal_root).absolute() if journal_root else data_root / "operacoes"

    @property
    def available(self):
        try:
            return self.root.is_dir()
        except OSError:
            return False

    @property
    def catalog_lock_path(self):
        """Lock comum a toda decisao/mutacao do catalogo de TCCs (nunca usado por leitura)."""
        return controlled_path(self.root, "catalog")

    @contextmanager
    def catalog_transaction(self):
        """Lock único do catálogo entre estações (espera de até 30 s).

        Reentrante somente nesta thread. Toda decisão de gravar (duplicidade, curso,
        revisão do cadastro) deve ser reconferida dentro dele.
        """
        path = self.catalog_lock_path
        key = os.path.normcase(str(path))
        held = getattr(_catalog_transactions, "held", None)
        if held is None:
            held = _catalog_transactions.held = set()
        if key in held:
            yield
            return
        with shared_file_lock(path, retries=300):
            held.add(key)
            try:
                yield
            finally:
                held.remove(key)

    def content_snapshot(self):
        """(registros, linhas da Lixeira, pastas inválidas) conferidos agora no disco.

        Chamar dentro de catalog_transaction. Enumera todas as pastas de
        registro e da Lixeira (sem depender de mtime de pasta) e relê apenas
        os arquivos de metadados novos ou alterados desde a última conferência.
        """
        index = getattr(self, "_content_index", None)
        if index is None:
            index = self._content_index = _ContentIndex()
        if not self.available:
            raise CatalogReadIncomplete("O acervo está indisponível.")
        reject_links(self.root, self.root)
        seen = set()
        try:
            top = [entry for entry in os.scandir(self.root) if entry.is_dir(follow_symlinks=False)
                   and not is_link_entry(entry.stat(follow_symlinks=False))]
        except OSError as error:
            raise CatalogReadIncomplete("A leitura do acervo foi interrompida (rede ou permissão).") from error
        for entry in top:
            folders = [(entry.name, Path(entry.path))]  # leiaute antigo: registro direto em TCCs\<id>
            try:
                folders += [(f"{entry.name}/{child.name}", Path(child.path)) for child in os.scandir(entry.path)
                            if child.is_dir(follow_symlinks=False) and not is_link_entry(child.stat(follow_symlinks=False))]
            except OSError as error:
                raise CatalogReadIncomplete("A leitura do acervo foi interrompida (rede ou permissão).") from error
            for relative, folder in folders:
                meta = folder / "metadata.json"
                try:
                    stamp = _stamp(meta)
                except OSError as error:
                    raise CatalogReadIncomplete("Não foi possível conferir um registro do acervo.") from error
                if stamp == (None,):
                    continue  # pasta sem metadata.json não é registro (mesma regra da listagem)
                seen.add(relative)
                cached = index.records.get(relative)
                if (cached and cached[0] == stamp) or index.invalid.get(relative) == stamp:
                    continue
                try:
                    raw = _read_json(meta)
                    tcc = Tcc.from_dict(raw)
                    if not tcc.id:
                        raise ValueError
                    safe_record_id(tcc.id)
                except FileNotFoundError:
                    seen.discard(relative)
                    continue
                except OSError as error:
                    raise CatalogReadIncomplete("Não foi possível ler um registro do acervo.") from error
                except (json.JSONDecodeError, TypeError, ValueError):
                    index.records.pop(relative, None)
                    index.invalid[relative] = stamp
                    continue
                index.invalid.pop(relative, None)
                index.records[relative] = (stamp, IndexedRecord(tcc.id, tcc.titulo, tcc.sha256, tcc.referencia_documento or "",
                                                                 tcc.nome_arquivo_original, tcc.status))
        for relative in set(index.records) - seen:
            index.records.pop(relative)
        for relative in set(index.invalid) - seen:
            index.invalid.pop(relative)
        trash_rows = []
        trash_seen = set()
        if strict_exists(self.trash_root):
            trash = reject_links(self.trash_root)
            for entry in os.scandir(trash):
                if not entry.is_dir(follow_symlinks=False) or is_link_entry(entry.stat(follow_symlinks=False)):
                    continue
                folder = Path(entry.path)
                stamp = _stamp(folder / TRASH_INFO, folder / "metadata.json")
                trash_seen.add(entry.name)
                cached = index.trash.get(entry.name)
                if not cached or cached[0] != stamp:
                    try:
                        safe_record_id(entry.name)
                        row = self._trash_item(folder)
                    except (OSError, ValueError, json.JSONDecodeError):
                        row = {"trash_id": entry.name, "titulo": "(registro ilegível)", "integridade": "ilegivel", "ilegivel": True}
                    cached = index.trash[entry.name] = (stamp, row)
                trash_rows.append(cached[1])
        for name in set(index.trash) - trash_seen:
            index.trash.pop(name)
        return [record for _stamp_value, record in index.records.values()], trash_rows, sorted(index.invalid)

    def _check_content_available(self, digest, exclude_trash_id=None):
        """Recusa conteúdo repetido. Chamar dentro de catalog_transaction: o disco é relido agora.

        Metadados inválidos ou Lixeira ilegível bloqueiam a gravação, porque sem eles
        não é possível garantir que o documento é inédito.
        """
        rows, trash_rows, invalid = self.content_snapshot()
        if invalid:
            raise CatalogReadIncomplete("Há metadados inválidos; confira a integridade antes de gravar.")
        for record in rows:
            if record.sha256 and record.sha256.casefold() == digest.casefold():
                raise DuplicateDocument(record.titulo, record.id, {"ARQUIVADO": "arquivado", "REVISAO": "revisao"}.get(record.status, "acervo"))
        for record in trash_rows:
            if record.get("trash_id") == exclude_trash_id:
                continue
            if record.get("integridade") == "ilegivel":
                raise CatalogReadIncomplete("Não foi possível conferir a duplicidade na Lixeira.")
            if str(record.get("sha256") or "").casefold() == digest.casefold():
                raise DuplicateDocument(record.get("titulo", ""), record["trash_id"], "lixeira")
        return rows

    def list_tccs(self, strict=False):
        """Varredura somente leitura: não cria lock nem arquivo; basta permissão de leitura.

        Tolera registros movidos ou substituídos durante a varredura (são ignorados
        ou relidos). Erros de listagem marcam a leitura como incompleta; com
        ``strict=True`` geram erro em vez de devolver um acervo parcial como completo.
        """
        if not self.available:
            self.last_scan_incomplete = True
            if strict:
                raise CatalogReadIncomplete("O acervo está indisponível.")
            return []
        rows, walk_errors, unreadable, seen, invalid = [], [], 0, 0, []

        def on_walk_error(error):
            if not isinstance(error, FileNotFoundError):
                walk_errors.append(error)

        reject_links(self.root, self.root)
        for meta in iter_controlled_files(self.root, "metadata.json", onerror=on_walk_error):
            seen += 1
            try:
                raw = _read_json(meta)
                tcc = Tcc.from_dict(raw)
                if not tcc.id:
                    invalid.append(meta.relative_to(self.root).as_posix())
                    continue
                safe_record_id(tcc.id)
                tcc.referencia_documento = self._scan_reference(meta, tcc.referencia_documento or "document.pdf")
                tcc._metadata_revision = metadata_revision(raw)
                rows.append(tcc)
            except FileNotFoundError:
                continue  # movido de curso, enviado à Lixeira ou substituído no meio da leitura
            except OSError:
                unreadable += 1
            except (json.JSONDecodeError, TypeError, ValueError):
                # Não aparece no catálogo, mas nunca em silêncio: é contado para o aviso ao
                # ADMIN e detalhado na verificação de integridade.
                invalid.append(meta.relative_to(self.root).as_posix())
                continue
        self.last_scan_invalid = invalid
        incomplete = bool(walk_errors) or not self.available or bool(unreadable)
        self.last_scan_incomplete = incomplete
        if incomplete and strict:
            raise CatalogReadIncomplete("A leitura do acervo foi interrompida (rede ou permissão). O catálogo anterior foi mantido.")
        return rows

    def _scan_reference(self, meta, reference):
        """Referência relativa do documento de um metadata encontrado na varredura.

        Caminho rápido: quando o documento está na pasta do metadata (leiaute normal),
        essa pasta e seus ancestrais já foram conferidos, e basta um lstat do
        documento. Qualquer outra referência passa por controlled_path.
        """
        relative = relative_document_path(reference)
        if len(relative.parts) == 1:
            relative = meta.parent.relative_to(self.root) / relative
        candidate = self.root / relative
        if candidate.parent == meta.parent:
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                info = None
            if info is not None and is_link_entry(info):
                raise ValueError("Links, junctions e redirecionamentos não são permitidos nesta pasta.")
            return PurePosixPath(*relative.parts).as_posix()
        return self._relative_reference(self._resolve_reference(relative.as_posix()))

    def refresh(self):
        """Atualização somente leitura. Só gravações usam o lock do catálogo."""
        if not self.available:
            raise CatalogReadIncomplete("O acervo está indisponível.")
        return self.list_tccs(strict=True)

    def current_record(self, tcc):
        """Relê o registro no disco antes de consultá-lo (pode ter sido movido ou arquivado)."""
        document = self._resolve_reference(tcc.referencia_documento)
        relative_folder = document.parent.relative_to(self.root)
        metadata = controlled_path(self.root, relative_folder / "metadata.json")
        raw = _read_json(metadata)
        stored = Tcc.from_dict(raw)
        if stored.id != tcc.id:
            raise FileNotFoundError("O registro mudou de lugar.")
        stored.referencia_documento = self._scan_reference(metadata, stored.referencia_documento or "document.pdf")
        stored._metadata_revision = metadata_revision(raw)
        return stored

    def _resolve_reference(self, reference):
        return controlled_path(self.root, reference)

    def _relative_reference(self, absolute_path):
        return Path(absolute_path).resolve().relative_to(self.root.resolve()).as_posix()

    @staticmethod
    def _safe_tcc_id(value):
        return safe_record_id(value)

    def _write_metadata(self, tcc):
        """Grava metadata.json de forma atômica e atualiza a revisão em memória."""
        document = self._resolve_reference(tcc.referencia_documento)
        folder = document.parent
        if not folder.is_dir():
            raise FileNotFoundError("Cadastro do documento não encontrado.")
        target = controlled_path(self.root, (folder / "metadata.json").relative_to(self.root.absolute()))
        with shared_file_lock(target):
            controlled_path(self.root, target.relative_to(self.root.absolute()))
            raw = tcc.to_dict()
            raw["atualizado_em"] = datetime.now(timezone.utc).isoformat()
            atomic_write_json(target, raw)
            tcc.atualizado_em = raw["atualizado_em"]
            tcc._metadata_revision = metadata_revision(raw)

    def add_tcc(self, source, **data):
        source = Path(source)
        if not source.is_file():
            raise ValueError("Selecione um documento existente.")
        handler_for(source)  # recusa formatos não suportados antes de calcular o hash
        digest = compute_sha256(source)
        return self.import_prevalidated(source, digest, data)

    def import_prevalidated(self, source, digest, data, ident=None, validated=False):
        """Importa um documento já conferido pelo chamador.

        ``digest`` é o SHA-256 da origem e é reconferido na cópia. ``validated=True``
        indica que o leitor já abriu o documento. Todo caminho de criação confere a
        duplicidade no disco sob o lock comum.
        """
        source = Path(source)
        if not validated:
            self._validate_pdf(source)
        with self.catalog_transaction():
            existing = self._check_content_available(str(digest or ""))
            tcc = self._commit_document(source, digest, data, ident)
            tcc.same_name_warning = any(row.nome_arquivo_original.casefold() == source.name.casefold()
                                        for row in existing if row.nome_arquivo_original)
            return tcc

    def _commit_document(self, source, digest, data, ident=None):
        """Copia, confere e publica; exige que o chamador já tenha o lock do catálogo.

        A pasta é montada em Dados/importacoes-preparo e publicada com um rename, de
        modo que nenhuma estação vê um registro pela metade.
        """
        if os.path.normcase(str(self.catalog_lock_path)) not in getattr(_catalog_transactions, "held", set()):
            raise RuntimeError("A gravação exige a transação compartilhada do catálogo.")
        digest = str(digest or "").strip().casefold()
        if len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest):
            raise ValueError("Hash SHA-256 inválido.")
        ident = self._safe_tcc_id(ident or str(uuid.uuid4()))
        try:
            if str(uuid.UUID(ident)) != ident:
                raise ValueError
        except ValueError:
            raise ValueError("Um novo TCC deve possuir UUID canônico.") from None
        course = str(data.get("curso") or "")
        relative_folder = Path(safe_course_folder_name(course)) / ident
        folder = controlled_path(self.root, relative_folder)
        folder.parent.mkdir(parents=True, exist_ok=True)
        controlled_path(self.root, relative_folder)
        document = controlled_path(self.root, relative_folder / ("document" + source.suffix.casefold()))
        staging = reject_links(self.journal_root.parent / "importacoes-preparo")
        staging.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f"{ident}-", dir=staging) as temporary:
            prepared = Path(temporary) / "registro"
            prepared.mkdir()
            copy = prepared / document.name
            shutil.copyfile(source, copy)
            if compute_sha256(copy) != digest:
                raise ValueError("O documento mudou durante a importação. Tente novamente.")
            with copy.open("rb+") as output:
                os.fsync(output.fileno())
            tcc = Tcc(
                id=ident,
                referencia_documento=self._relative_reference(document),
                sha256=digest,
                nome_arquivo_original=source.name,
                **data,
            )
            raw = tcc.to_dict()
            atomic_write_json(prepared / "metadata.json", raw)
            tcc._metadata_revision = metadata_revision(raw)
            if strict_exists(folder):
                raise FileExistsError("A pasta de destino deste TCC já existe.")
            self._rename_same_volume(prepared, folder)
        return tcc

    @staticmethod
    def _validate_pdf(source):
        # Nome mantido para integrações da antiga API exclusiva de PDF.
        if not source.is_file():
            raise ValueError("Selecione um documento existente.")
        if threading.current_thread() is threading.main_thread():
            handler_for(source).validate(source)
        else:
            from src.services.document_runtime import submit_document_job, validate_document
            submit_document_job(validate_document, str(source)).result()

    def open_for_viewer(self, tcc):
        """Abre o documento (ou o PDF derivado verificado) no processo auxiliar de leitura."""
        from src.services.document_runtime import submit_document_job, open_remote_document
        source = self.preview_source(tcc) or self.get_document_source(tcc)
        future = submit_document_job(open_remote_document, str(source))
        descriptor = dict(future.result())
        descriptor["generation"] = future.generation
        return descriptor

    def update_tcc(self, tcc):
        """Move a pasta no mesmo volume e registra a intenção antes do rename."""
        with self.catalog_transaction():
            current_document = self._resolve_reference(tcc.referencia_documento)
            current_folder = self._controlled_folder(tcc, check_title=False)
            ident = self._safe_tcc_id(tcc.id)
            destination_relative = Path(safe_course_folder_name(tcc.curso)) / ident
            destination_folder = controlled_path(self.root, destination_relative)
            if current_folder.resolve() == destination_folder.resolve():
                self._write_metadata(tcc)
                return tcc
            if strict_exists(destination_folder):
                raise FileExistsError("A pasta de destino deste TCC já existe.")
            assert_no_links(current_folder)
            old_reference = tcc.referencia_documento
            destination_folder.parent.mkdir(parents=True, exist_ok=True)
            controlled_path(self.root, destination_relative)
            new_reference = self._relative_reference(destination_folder / current_document.name)
            planned = {**tcc.to_dict(), "referencia_documento": new_reference}
            journal = self._journal_begin(OP_MOVE_COURSE, {
                "id": ident,
                "origem": current_folder.relative_to(self.root.absolute()).as_posix(),
                "destino": destination_relative.as_posix(),
                "revisao_anterior": tcc._metadata_revision,
                "metadata_planejado": planned,
            })
            try:
                self._rename_same_volume(current_folder, destination_folder)
                tcc.referencia_documento = new_reference
                self._write_metadata(tcc)
            except Exception:
                tcc.referencia_documento = old_reference
                self._undo_course_move(journal, current_folder, destination_folder, tcc._metadata_revision)
                raise
            self._journal_end(journal)
        return tcc

    def _undo_course_move(self, journal, origin, destination, revision):
        """Desfaz a mudança de curso somente quando o estado no disco é inequívoco.

        Sem isso, uma falha comum (documento aberto por um leitor) deixaria um
        diário obsoleto, confundido depois com uma operação interrompida. Após
        desconexão ou queda o diário permanece para a recuperação administrativa.
        """
        try:
            if not strict_exists(origin) and metadata_revision(_read_json(destination / "metadata.json")) == revision:
                self._rename_same_volume(destination, origin)
            if strict_exists(origin) and not strict_exists(destination):
                self._journal_end(journal)
        except (OSError, ValueError):
            pass

    def open_document(self, tcc):
        source = self.get_document_source(tcc)
        return handler_for(source).open(source)

    def _controlled_folder(self, tcc, check_title=True):
        """Confere a identidade gravada antes de mover ou regravar, sob o lock do catálogo.

        Pasta, ID, referência, SHA-256 e revisão precisam coincidir com o que a tela
        carregou. Sem isso, uma edição antiga sobrescreveria a de outra estação.
        """
        document = self._resolve_reference(tcc.referencia_documento)
        ident = self._safe_tcc_id(tcc.id)
        folder = document.parent
        relative = folder.relative_to(self.root.absolute())
        if len(relative.parts) not in {1, 2} or folder.name != ident:
            raise ValueError("A pasta do documento não corresponde ao identificador cadastrado.")
        metadata = controlled_path(self.root, relative / "metadata.json")
        try:
            raw = _read_json(metadata)
        except FileNotFoundError as error:
            raise CatalogConflict() from error
        stored = Tcc.from_dict(raw)
        reference = stored.referencia_documento or "document.pdf"
        stored_document = folder / reference if len(Path(reference).parts) == 1 else self._resolve_reference(reference)
        if (getattr(tcc, "_metadata_revision", None) != metadata_revision(raw)
                or stored.id != ident or stored_document.resolve() != document.resolve()
                or stored.sha256 != tcc.sha256 or (check_title and stored.titulo != tcc.titulo)):
            raise CatalogConflict()
        return folder

    # ------------------------------------------------------------------ Lixeira
    # O aplicativo NÃO apaga documentos. "Enviar para Lixeira" renomeia a pasta
    # inteira do TCC para Lixeira/<UUID>; a remoção física é manual, fora do app.

    def _trash_root(self):
        root = reject_links(self.trash_root)
        root.mkdir(parents=True, exist_ok=True)
        return reject_links(root)

    @staticmethod
    def _rename_same_volume(source, destination):
        """Renomeia a pasta inteira no mesmo volume para preservar todos os arquivos."""
        try:
            # Um leitor em outra estação pode manter um arquivo do registro aberto por um instante.
            retry_sharing_violation(lambda: os.rename(source, destination))
        except OSError as error:
            if getattr(error, "winerror", None) in _CROSS_VOLUME_ERRORS or getattr(error, "errno", None) == 18:
                raise ValueError("As pastas estão em volumes diferentes; a movimentação segura não é possível. Nada foi alterado.") from error
            raise

    def move_to_trash(self, tcc, actor=None, reason=""):
        """Move a pasta inteira para Lixeira/<UUID> e grava deletion_info.json. Nada é apagado."""
        reason = " ".join(str(reason or "").split())[:500]
        with self.catalog_transaction():
            folder = self._controlled_folder(tcc)
            ident = self._safe_tcc_id(tcc.id)
            document = self._resolve_reference(tcc.referencia_documento)
            if not document.is_file():
                raise FileNotFoundError("O documento deste cadastro não foi encontrado; nada foi movido.")
            if not tcc.sha256 or compute_sha256(document).casefold() != tcc.sha256.casefold():
                raise ValueError("O documento não corresponde ao SHA-256 cadastrado; nada foi movido. Execute a verificação de integridade.")
            assert_no_links(folder)
            trash = self._trash_root()
            destination = controlled_path(trash, ident)
            if strict_exists(destination):
                raise FileExistsError("Já existe um item com este identificador na Lixeira. Nada foi movido.")
            original_folder = folder.relative_to(self.root).as_posix()
            info = {
                "version": 1, "id": ident, "titulo": tcc.titulo, "curso": tcc.curso,
                "referencia_original": tcc.referencia_documento, "pasta_original": original_folder,
                "status_original": tcc.status, "sha256": tcc.sha256, "nome_arquivo_original": tcc.nome_arquivo_original,
                "documento": document.name, "removido_em_utc": datetime.now(timezone.utc).isoformat(),
                "responsavel": {"user_id": getattr(actor, "user_id", ""), "ra": getattr(actor, "ra", ""), "nome": getattr(actor, "nome", "")},
                "computador": platform.node(), "motivo": reason,
            }
            journal = self._journal_begin(OP_TRASH, {"id": ident, "origem": original_folder, "info": info})
            try:
                self._rename_same_volume(folder, destination)
            except Exception:
                self._journal_end(journal)  # nada foi movido
                raise
            try:
                atomic_write_json(destination / TRASH_INFO, info)
            except Exception:
                # Desfaz: o registro deve continuar utilizável, e não movido pela metade.
                self._rename_same_volume(destination, folder)
                self._journal_end(journal)
                raise
            self._journal_end(journal)
            return info

    # ----------------------------------------------- diário de operações
    def _journal_begin(self, operation, data):
        """Registra a intenção ANTES de mover. Devolve o arquivo a encerrar depois."""
        root = reject_links(self.journal_root)
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"{operation.lower()}-{data['id']}-{uuid.uuid4().hex[:8]}.json"
        atomic_write_json(path, {"versao": 1, "operacao": operation, "iniciado_em": datetime.now(timezone.utc).isoformat(),
                                 "computador": platform.node(), **data})
        return path

    @staticmethod
    def _journal_end(path):
        """Encerra o registro; se a remoção falhar, a recuperação o reconhece depois."""
        try:
            retry_sharing_violation(lambda: os.unlink(path))
        except OSError:
            pass  # a recuperação reconhece a operação como concluída depois

    def _journal_entries(self):
        if not strict_exists(self.journal_root):
            return []
        entries = []
        for path in sorted(reject_links(self.journal_root).glob("*.json")):
            try:
                raw = _read_json(path)
                if not isinstance(raw, dict) or raw.get("operacao") not in {OP_TRASH, OP_RESTORE, OP_MOVE_COURSE}:
                    raise ValueError
                safe_record_id(raw.get("id", ""))
            except (OSError, ValueError, json.JSONDecodeError):
                entries.append({"arquivo": path.name, "situacao": "ilegivel", "_path": path,
                                "diagnostico": "Registro de operação ilegível; verifique manualmente."})
                continue
            raw["_path"] = path
            raw["arquivo"] = path.name
            entries.append(raw)
        return entries

    def _operation_paths(self, entry):
        """(origem, destino) de uma operação do diário, conferidos contra a biblioteca."""
        ident = entry["id"]
        if entry["operacao"] == OP_MOVE_COURSE:
            references = [relative_document_path(entry.get(field, "")) for field in ("origem", "destino")]
            if any(path.name != ident or len(path.parts) not in {1, 2} for path in references):
                raise ValueError("O diário de mudança de curso aponta para outra pasta.")
            return tuple(controlled_path(self.root, path) for path in references)
        trash = controlled_path(self.trash_root, ident)
        if entry["operacao"] == OP_TRASH:
            return controlled_path(self.root, relative_document_path(entry.get("origem") or ident)), trash
        return trash, controlled_path(self.root, relative_document_path(entry.get("destino") or ident))

    def pending_operations(self):
        """Operações interrompidas com o diagnóstico de cada uma (somente leitura)."""
        result = []
        for entry in self._journal_entries():
            if entry.get("situacao") == "ilegivel":
                result.append({key: value for key, value in entry.items() if key != "_path"})
                continue
            try:
                origin, destination = self._operation_paths(entry)
                has_origin, has_destination = strict_exists(origin), strict_exists(destination)
            except (OSError, ValueError) as error:
                state, message = "manual", f"Caminho inválido no registro: {error}"
            else:
                if has_origin and not has_destination:
                    state, message = "nao_iniciada", "A pasta não chegou a ser movida; o registro pode ser descartado."
                elif has_destination and not has_origin:
                    state, message = "movida", "A pasta foi movida, mas a operação não terminou; pode ser concluída."
                elif has_origin and has_destination:
                    state, message = "manual", "Origem e destino existem; escolha manualmente (nada será apagado)."
                else:
                    state, message = "manual", "Nem origem nem destino foram encontrados; verifique o compartilhamento."
            row = {key: value for key, value in entry.items() if key != "_path"}
            row.update(situacao=state, diagnostico=message)
            result.append(row)
        return result

    def recover_operations(self, actor=None):
        """Conclui ou descarta, sob o lock do catálogo, somente os casos seguros.

        Nunca apaga pastas de documentos nem escolhe entre cópias ambíguas.
        Retorna a lista de resultados (para registro e exibição).
        """
        if not strict_exists(self.journal_root):
            return []
        results = []
        with self.catalog_transaction():
            for entry in self._journal_entries():
                path = entry.pop("_path")
                if entry.get("situacao") == "ilegivel":
                    results.append({**entry, "resultado": "manual"})
                    continue
                try:
                    origin, destination = self._operation_paths(entry)
                    has_origin, has_destination = strict_exists(origin), strict_exists(destination)
                    if has_origin and not has_destination:
                        self._journal_end(path)
                        results.append({**entry, "resultado": "descartada", "diagnostico": "Nada havia sido movido."})
                    elif has_destination and not has_origin:
                        message = self._finish_operation(entry, destination, actor)
                        self._journal_end(path)
                        results.append({**entry, "resultado": "concluida", "diagnostico": message})
                    else:
                        results.append({**entry, "resultado": "manual", "diagnostico": "Origem e destino em situação ambígua."})
                except (OSError, ValueError, json.JSONDecodeError) as error:
                    results.append({**entry, "resultado": "manual", "diagnostico": str(error)})
        return results

    def _finish_operation(self, entry, destination, actor):
        """Conclui uma operação já movida, depois de conferir ID, SHA-256 e revisão.

        Qualquer divergência gera erro e deixa o caso para decisão manual.
        """
        raw = _read_json(destination / "metadata.json")
        stored = Tcc.from_dict(raw)
        if stored.id != entry["id"]:
            raise ValueError("O metadata.json não corresponde à operação registrada.")
        document = controlled_path(destination, Path(relative_document_path(stored.referencia_documento or "document.pdf")).name)
        if not document.is_file() or not stored.sha256 or compute_sha256(document).casefold() != stored.sha256.casefold():
            raise ValueError("Documento ausente ou SHA-256 divergente; recuperação manual necessária.")
        if entry["operacao"] == OP_MOVE_COURSE:
            planned = entry.get("metadata_planejado")
            if not isinstance(planned, dict):
                raise ValueError("Mudança de curso sem metadados planejados.")
            final = Tcc.from_dict(planned)
            if (final.id != stored.id or final.sha256 != stored.sha256
                    or self._resolve_reference(final.referencia_documento) != document
                    or safe_course_folder_name(final.curso) != destination.parent.name):
                raise ValueError("O plano não corresponde ao documento. Revise manualmente.")
            comparable = {**planned, "atualizado_em": raw.get("atualizado_em")}
            if raw != comparable:
                if metadata_revision(raw) != entry.get("revisao_anterior"):
                    raise ValueError("O cadastro mudou após a operação. Revise manualmente.")
                self._write_metadata(final)
            return "Mudança de curso concluída."
        if entry["operacao"] == OP_TRASH:
            if not strict_exists(destination / TRASH_INFO):
                info = dict(entry.get("info") or {})
                info.update(recuperado=True, recuperado_em_utc=datetime.now(timezone.utc).isoformat(),
                            recuperado_por={"user_id": getattr(actor, "user_id", ""), "ra": getattr(actor, "ra", ""), "nome": getattr(actor, "nome", "")})
                atomic_write_json(destination / TRASH_INFO, info)
            return "Envio para a Lixeira concluído (registro gravado a partir do diário)."
        sidecar = destination / TRASH_INFO
        if strict_exists(sidecar):
            sidecar.unlink()
        relative = destination.relative_to(self.root)
        new_reference = PurePosixPath(*relative.parts, document.name).as_posix()
        if raw.get("referencia_documento") != new_reference:
            stored.referencia_documento = new_reference
            self._write_metadata(stored)
        return "Restauração concluída."

    # ------------------------------------------------------------ Lixeira
    def _trash_item(self, folder):
        """Linha da Lixeira com diagnóstico de integridade (sem calcular hash)."""
        problems = []
        info, sidecar_state = {}, "ausente"
        if strict_exists(folder / TRASH_INFO):
            try:
                info = _read_json(folder / TRASH_INFO)
                if not isinstance(info, dict):
                    raise ValueError
                sidecar_state = "valido"
            except (OSError, ValueError, json.JSONDecodeError):
                info, sidecar_state = {}, "ilegivel"
                problems.append("deletion_info.json ilegível")
        else:
            problems.append("deletion_info.json ausente")
        metadata, metadata_state = {}, "ausente"
        try:
            metadata = _read_json(folder / "metadata.json")
            stored = Tcc.from_dict(metadata)
            metadata_state = "valido" if stored.id == folder.name else "id_divergente"
            if metadata_state != "valido":
                problems.append("ID do metadata.json diferente da pasta")
        except FileNotFoundError:
            problems.append("metadata.json ausente")
        except (OSError, ValueError, json.JSONDecodeError):
            metadata_state = "invalido"
            problems.append("metadata.json inválido")
        document_name = Path(relative_document_path((metadata or {}).get("referencia_documento") or info.get("documento") or "document.pdf")).name
        if not strict_exists(folder / document_name):
            problems.append("documento ausente")
        row = dict(info)
        for key in ("titulo", "curso", "sha256", "nome_arquivo_original", "autores", "status"):
            if metadata.get(key) and not row.get(key if key != "status" else "status_original"):
                row[key if key != "status" else "status_original"] = metadata.get(key)
        row.setdefault("id", metadata.get("id", folder.name))
        row.update(trash_id=folder.name, documento=document_name, formato=Path(document_name).suffix.lstrip(".").upper() or "—",
                   registro=sidecar_state, metadata_situacao=metadata_state, problemas=problems,
                   integridade="integro" if not problems else ("ilegivel" if metadata_state != "valido" else "incompleto"))
        row.setdefault("removido_em_utc", "")
        row.setdefault("responsavel", {})
        if sidecar_state != "valido":
            row["sem_registro"] = True
        return row

    def list_trash(self):
        if not strict_exists(self.trash_root):
            return []
        trash = reject_links(self.trash_root)
        pending = {entry.get("id") for entry in self.pending_operations() if entry.get("situacao") != "nao_iniciada"}
        items = []
        for entry in sorted(os.scandir(trash), key=lambda item: item.name):
            try:
                if not entry.is_dir(follow_symlinks=False) or is_link_entry(entry.stat(follow_symlinks=False)):
                    continue
                safe_record_id(entry.name)
                row = self._trash_item(Path(entry.path))
            except (OSError, ValueError, json.JSONDecodeError):
                row = {"trash_id": entry.name, "titulo": "(registro ilegível)", "curso": "", "removido_em_utc": "", "responsavel": {},
                       "ilegivel": True, "integridade": "ilegivel", "problemas": ["item ilegível"]}
            row["recuperacao_pendente"] = row["trash_id"] in pending
            items.append(row)
        return items

    def rebuild_trash_info(self, trash_id, actor=None):
        """Reconstrói deletion_info.json ausente usando apenas dados comprovados.

        Data e responsável originais não são conhecidos e ficam vazios; a
        reconstrução registra quem a fez. Um registro ilegível existente não
        é substituído (pode conter dados que ainda importam).
        """
        ident = self._safe_tcc_id(trash_id)
        with self.catalog_transaction():
            folder = controlled_path(reject_links(self.trash_root), ident)
            if not folder.is_dir():
                raise FileNotFoundError("Item não encontrado na Lixeira. Atualize a lista.")
            assert_no_links(folder)
            if strict_exists(folder / TRASH_INFO):
                raise FileExistsError("O item já possui deletion_info.json; nada foi alterado.")
            raw = _read_json(folder / "metadata.json")
            stored = Tcc.from_dict(raw)
            if stored.id != ident:
                raise ValueError("O metadata.json não corresponde ao item; reconstrução não é segura.")
            document = controlled_path(folder, Path(relative_document_path(stored.referencia_documento or "document.pdf")).name)
            if not document.is_file() or not stored.sha256 or compute_sha256(document).casefold() != stored.sha256.casefold():
                raise ValueError("Documento ausente ou SHA-256 divergente; reconstrução não é segura.")
            info = {
                "version": 1, "id": ident, "titulo": stored.titulo, "curso": stored.curso, "sha256": stored.sha256,
                "referencia_original": stored.referencia_documento, "pasta_original": f"{safe_course_folder_name(stored.curso)}/{ident}",
                "pasta_original_estimada": True, "status_original": stored.status, "nome_arquivo_original": stored.nome_arquivo_original,
                "documento": document.name, "removido_em_utc": "", "responsavel": {}, "computador": "", "motivo": "",
                "reconstruido": True, "reconstruido_em_utc": datetime.now(timezone.utc).isoformat(), "reconstruido_no_computador": platform.node(),
                "reconstruido_por": {"user_id": getattr(actor, "user_id", ""), "ra": getattr(actor, "ra", ""), "nome": getattr(actor, "nome", "")},
            }
            atomic_write_json(folder / TRASH_INFO, info)
            return info

    def restore_from_trash(self, trash_id, actor=None):
        """Devolve o item ao acervo após conferir ID, SHA-256, destino e duplicidade.

        Conflitos geram RestoreConflict sem alterar nada.
        """
        ident = self._safe_tcc_id(trash_id)
        with self.catalog_transaction():
            trash = reject_links(self.trash_root)
            source = controlled_path(trash, ident)
            if not source.is_dir():
                raise FileNotFoundError("Item não encontrado na Lixeira. Atualize a lista.")
            assert_no_links(source)
            info, unreadable_sidecar = {}, False
            if strict_exists(source / TRASH_INFO):
                try:
                    info = _read_json(source / TRASH_INFO)
                    info = info if isinstance(info, dict) else {}
                    unreadable_sidecar = not info
                except (ValueError, json.JSONDecodeError):
                    unreadable_sidecar = True
            try:
                raw = _read_json(source / "metadata.json")
                stored = Tcc.from_dict(raw)
            except FileNotFoundError:
                raise FileNotFoundError("O item não possui metadata.json; nada foi restaurado. Verifique a pasta manualmente.") from None
            except (ValueError, json.JSONDecodeError):
                raise ValueError("O metadata.json do item é inválido; nada foi restaurado. Verifique a pasta manualmente.") from None
            if stored.id != ident:
                raise ValueError("O metadata.json não corresponde ao item da Lixeira; nada foi restaurado.")
            document_name = Path(relative_document_path(stored.referencia_documento or "document.pdf")).name
            document = controlled_path(source, document_name)
            if not document.is_file():
                raise FileNotFoundError("O documento não está no item da Lixeira; nada foi restaurado.")
            if not stored.sha256 or compute_sha256(document).casefold() != stored.sha256.casefold():
                raise ValueError("O documento da Lixeira não corresponde ao SHA-256 cadastrado; nada foi restaurado.")
            relative = None
            original = str(info.get("pasta_original") or "")
            if original:
                candidate = relative_document_path(original)
                if len(candidate.parts) in {1, 2} and candidate.name == ident:
                    relative = candidate
            if relative is None:
                relative = Path(safe_course_folder_name(stored.curso)) / ident
            destination = controlled_path(self.root, relative)
            if strict_exists(destination):
                raise RestoreConflict(f"Conflito: a pasta {relative.as_posix()} já existe no acervo. Nada foi restaurado.",
                                      conflicting_reference=relative.as_posix())
            try:
                records = self._check_content_available(stored.sha256, exclude_trash_id=ident)
            except DuplicateDocument as conflict:
                raise RestoreConflict(f'Conflito: documento com mesmo SHA-256 em {conflict.origin} ("{conflict.title}"). Nada foi restaurado.',
                                      conflict.ident, conflict.title) from conflict
            for existing in records:
                if existing.id == ident:
                    raise RestoreConflict(f'Conflito: o acervo já possui um registro com este ID ("{existing.titulo or "Sem título"}"). Nada foi restaurado.',
                                          existing.id, existing.titulo, existing.referencia_documento)
                if existing.sha256 and existing.sha256.casefold() == stored.sha256.casefold():
                    raise RestoreConflict(f'Conflito: o acervo já possui este documento (mesmo SHA-256) em "{existing.titulo or "Sem título"}". Nada foi restaurado.',
                                          existing.id, existing.titulo, existing.referencia_documento)
            destination.parent.mkdir(parents=True, exist_ok=True)
            controlled_path(self.root, relative)
            journal = self._journal_begin(OP_RESTORE, {"id": ident, "destino": relative.as_posix()})
            try:
                self._rename_same_volume(source, destination)
            except Exception:
                self._journal_end(journal)
                raise
            sidecar = destination / TRASH_INFO
            try:
                if unreadable_sidecar:
                    # Nunca apagar um registro que não pôde ser lido: fica ao lado, renomeado.
                    os.replace(sidecar, destination / TRASH_INFO_UNREADABLE)
                elif strict_exists(sidecar):
                    sidecar.unlink()  # somente o nosso registro; documentos nunca são removidos
            except OSError:
                pass
            new_reference = PurePosixPath(*relative.parts, document_name).as_posix()
            stored.referencia_documento = new_reference
            stored.restore_warnings = self._restore_course_warnings(stored)
            if raw.get("referencia_documento") != new_reference or stored.restore_warnings.get("revisao"):
                self._write_metadata(stored)
            else:
                stored._metadata_revision = metadata_revision(raw)
            self._journal_end(journal)
            return stored

    def _restore_course_warnings(self, stored):
        """Curso renomeado continua resolvendo pelo apelido; desativado só avisa;
        não cadastrado leva o registro para revisão (nunca cria curso)."""
        try:
            catalog = self.course_catalog
            rows = catalog.list()
        except (OSError, ValueError):
            return {}
        if not rows or not stored.curso:
            return {}
        row = catalog.resolve(stored.curso, rows)
        if row is None:
            if stored.status == "ATIVO":
                stored.status = "REVISAO"
            evidences = dict(stored.evidencias_metadados or {})
            course = dict(evidences.get("curso") or {})
            course.update(aceito=False, motivo="Curso não cadastrado em Administração > Cursos")
            evidences["curso"] = course
            stored.evidencias_metadados = evidences
            return {"revisao": True, "mensagem": "O curso deste trabalho não está cadastrado; o registro foi para a fila de revisão."}
        if not row.get("active", True):
            return {"mensagem": f"O curso {row['nome']} está desativado; o trabalho foi restaurado normalmente."}
        if row["nome"] != stored.curso:
            return {"mensagem": f"O curso foi renomeado para {row['nome']}; o trabalho aparece com o novo nome."}
        return {}

    def preview_source(self, tcc):
        """PDF derivado verificado do DOCX, ou None para usar o leitor interno."""
        document = self._resolve_reference(tcc.referencia_documento)
        if document.suffix.casefold() != ".docx" or preview_state(document, tcc.sha256) != "valida":
            return None
        return document.with_name(PREVIEW_NAME)

    def save_preview(self, tcc, pdf):
        """Publica o derivado na pasta do registro, sem tocar no original nem no metadata."""
        with self.catalog_transaction():
            document = self.get_document_source(self.current_record(tcc))
            if document.suffix.casefold() != ".docx" or compute_sha256(document).casefold() != tcc.sha256.casefold():
                raise ValueError("O documento mudou durante a conversão.")
            target = reject_links(document.with_name(PREVIEW_NAME))
            temporary = target.with_name(f"{PREVIEW_NAME}.{uuid.uuid4().hex}.tmp")
            try:
                shutil.copyfile(pdf, temporary)
                digest = compute_sha256(temporary)
                retry_sharing_violation(lambda: temporary.replace(target))
            finally:
                temporary.unlink(missing_ok=True)
            atomic_write_json(document.with_name(PREVIEW_INFO), {
                "versao": 1, "origem_sha256": tcc.sha256, "sha256": digest, "conversor": "LibreOffice",
                "gerado_em": datetime.now(timezone.utc).isoformat(),
            })

    def get_document_source(self, tcc):
        path = self._resolve_reference(tcc.referencia_documento)
        if not path.is_file():
            raise FileNotFoundError("Documento não encontrado no armazenamento.")
        return path

    @property
    def course_catalog(self):
        from src.services.course_catalog import CourseCatalog
        return CourseCatalog(self.courses_path)

    def list_courses(self, items=None):
        """Cursos ativos e textos históricos de metadados que nenhum curso ou apelido reconhece."""
        catalog = self.course_catalog
        try:
            rows = catalog.list()
        except (OSError, ValueError):
            rows = []
        values = [row["nome"] for row in rows if row["active"]]
        for tcc in (items if items is not None else self.list_tccs()):
            name = " ".join(tcc.curso.split())
            if name and catalog.resolve(name, rows) is None:
                values.append(name)
        unique = {}
        for value in values:
            unique.setdefault(normalize_text(value), value)
        return sorted(unique.values(), key=normalize_text)

    def add_course(self, name, session=None):
        name = " ".join(str(name or "").split())
        if not name:
            raise ValueError("Informe o nome do curso.")
        folder = controlled_path(self.root, safe_course_folder_name(name))  # recusa junctions antes de qualquer gravação
        row = self.course_catalog.add(name, session)
        folder = controlled_path(self.root, safe_course_folder_name(row["nome"]))
        folder.mkdir(parents=True, exist_ok=True)
        return row["nome"]

    @staticmethod
    def _normalize_course(value):
        return normalize_text(value)
