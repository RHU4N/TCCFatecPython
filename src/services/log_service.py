"""Histórico em JSONL, um arquivo por sessão e por dia, identificado pela estação.

``platform.node()`` é o nome do computador que executa o processo. Como o EXE
aberto por um atalho UNC roda na estação do usuário, o histórico registra a
estação e não o servidor de arquivos. Os eventos ficam em UTC e nunca são
regravados; a tela só muda a apresentação.
"""

import json
import platform
import uuid
from collections import deque
from threading import Lock
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from src.storage.shared_file import retry_sharing_violation, shared_file_lock
from src.storage.path_safety import iter_controlled_files, reject_links
class LogService:
    """Grava e lê o histórico da sessão informada.

    Cada sessão tem arquivo próprio, então duas estações nunca disputam a mesma
    gravação pela rede. Falhas de escrita não interrompem o uso: ``event``
    devolve False e guarda o motivo em ``last_error``.
    """
    def __init__(self, path: Path, session=None):
        root = Path(path).absolute()
        self.session = session
        self.last_error = None
        self._write_lock = Lock()
        self._legacy_shared_path = bool(root.suffix)
        self.root = root.parent if root.suffix else root
        # Um arquivo por sessão evita disputa de gravação no compartilhamento UNC.
        if root.suffix:
            self.path = root
        else:
            self.path = root / datetime.now(timezone.utc).date().isoformat() / f"{platform.node()}_{getattr(session, 'session_id', uuid.uuid4())}.jsonl"
    def event(self, event_type, tcc=None, **extra):
        """Acrescenta um evento e informa se ele foi gravado.

        ``extra`` aceita details, action, targetUserId, source_name e
        durationSeconds. Nunca passe senhas, códigos, chaves ou texto de documentos.
        """
        try:
            now = datetime.now(timezone.utc).isoformat()
            details = extra.get("details") or extra.get("detail")
            context = [str(details)] if details else []
            for source, label in (("action", "action"), ("targetUserId", "targetUserId"), ("source_name", "sourceName")):
                if extra.get(source) not in (None, ""):
                    value = str(extra[source]).replace(";", r"\x3b").replace("=", r"\x3d")
                    context.append(f"{label}={value}")
            details = "; ".join(context) or None
            duration = extra.get("durationSeconds")
            if duration is not None:
                try: duration = max(0, int(duration))
                except (TypeError, ValueError): duration = None
            row = {"timestampUtc": now, "eventType": event_type,
                   "sessionId": getattr(self.session, "session_id", None), "userId": getattr(self.session, "user_id", None),
                   "ra": getattr(self.session, "ra", None),
                   "userName": getattr(self.session, "nome", None) or getattr(self.session, "email", None),
                   "role": getattr(self.session, "role", None),
                   "computerName": getattr(self.session, "computer_name", platform.node()),
                   "tccId": getattr(tcc, "id", None), "tccTitle": getattr(tcc, "titulo", None),
                   "details": details, "durationSeconds": duration}
            with self._write_lock:
                # Sessões que passam da meia-noite mantêm o ID, mas mudam de pasta UTC.
                if not self._legacy_shared_path:
                    self.path = self.root / now[:10] / self.path.name
                reject_links(self.path)
                self.path.parent.mkdir(parents=True, exist_ok=True)
                # Integrações antigas podem compartilhar um arquivo entre processos. Os arquivos
                # normais, com UUID da sessão, não disputam gravações entre estações.
                # 30 s (como o catálogo): perder um evento de histórico é pior que esperar.
                with shared_file_lock(self.path, retries=300) if self._legacy_shared_path else nullcontext():
                    def _append_line():
                        with self.path.open("a", encoding="utf-8") as out:
                            out.write(json.dumps(row, ensure_ascii=False) + "\n")
                            out.flush()
                    retry_sharing_violation(_append_line)
            self.last_error = None
            return True
        except (OSError, ValueError) as error:
            self.last_error = error
            return False
    def iter_period(self, start_day, end_day):
        """Gera TODOS os eventos do intervalo (dia local), em streaming e sem limite.

        Usado pela exportação completa; linhas inválidas são ignoradas e os
        arquivos nunca são alterados.
        """
        from datetime import date, datetime as _dt, timedelta
        start, end = (value if isinstance(value, date) else date.fromisoformat(str(value)) for value in (start_day, end_day))
        for item in self._period_files(start - timedelta(days=1), end + timedelta(days=1)):
            try:
                with item.open(encoding="utf-8-sig", errors="replace") as source:
                    for line in source:
                        try:
                            value = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(value, dict):
                            continue
                        try:
                            stamp = str(value.get("timestampUtc", value.get("timestamp", "")))
                            local_date = _dt.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().date()
                        except (ValueError, OverflowError, OSError):
                            continue
                        if start <= local_date <= end:
                            yield value
            except OSError:
                continue

    def _period_files(self, low, high):
        """Arquivos das pastas diárias entre ``low`` e ``high``; os antigos, pela data de modificação."""
        from datetime import date, datetime as _dt
        files = []
        if self.root.exists():
            for item in iter_controlled_files(self.root, "*.jsonl"):
                try:
                    day = date.fromisoformat(item.parent.name)
                except ValueError:
                    try:
                        day = _dt.fromtimestamp(item.stat().st_mtime, timezone.utc).date()
                    except OSError:
                        continue
                if low <= day <= high:
                    files.append(item)
        return sorted(files)

    def read_period(self, start_day, end_day, max_rows=200_000, before=None):
        """Eventos de um intervalo de datas (UTC), sem carregar o histórico inteiro.

        Os arquivos ficam em pastas diárias (AAAA-MM-DD); só as pastas do
        intervalo são lidas. Arquivos fora desse padrão (antigos) entram se a
        data de modificação cair no intervalo. Linhas inválidas ou parcialmente
        escritas são ignoradas; os arquivos nunca são alterados.
        Retorna (eventos em ordem decrescente, truncado?).
        """
        from datetime import date, datetime as _dt, timedelta
        start, end = (value if isinstance(value, date) else date.fromisoformat(str(value)) for value in (start_day, end_day))
        files = self._period_files(start - timedelta(days=1), end + timedelta(days=1))
        import heapq
        rows, matches = [], 0
        for item in files:
            try:
                with item.open(encoding="utf-8-sig", errors="replace") as source:
                    for row_index, line in enumerate(source):
                        try:
                            value = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(value, dict):
                            continue
                        stamp = str(value.get("timestampUtc", value.get("timestamp", "")))
                        try:
                            parsed = _dt.fromisoformat(stamp.replace("Z", "+00:00"))
                            local_date = parsed.astimezone().date()
                        except (ValueError, OverflowError, OSError):
                            continue
                        key = (parsed.timestamp(), item.relative_to(self.root).as_posix(), row_index)
                        if before is not None and (key if isinstance(before, tuple) else key[0]) >= before:
                            continue
                        if start <= local_date <= end:
                            matches += 1
                            entry = (key, value)
                            if len(rows) < max_rows:
                                heapq.heappush(rows, entry)
                            elif max_rows > 0:
                                heapq.heappushpop(rows, entry)
            except OSError:
                continue
        # Total de eventos do período (não só os carregados): a tela informa e
        # a exportação completa usa iter_period quando houver corte.
        self.last_period_matches = matches
        ordered = sorted(rows, reverse=True)
        self.last_period_cursor = ordered[-1][0] if ordered else None
        return [value for _key, value in ordered], matches > max_rows

    def read(self, limit=None):
        """Leitura limitada (200 arquivos, 1.000 linhas cada) mantida para diagnósticos e testes."""
        candidates = []
        if self.root.exists():
            for item in iter_controlled_files(self.root, "*.jsonl"):
                try: candidates.append((item.stat().st_mtime_ns, item))
                except OSError: continue
        roots = [item for _stamp, item in sorted(candidates, reverse=True)[:200]]
        rows = []
        for item in roots:
            try:
                with item.open(encoding="utf-8-sig", errors="replace") as source:
                    lines = deque(source, maxlen=1000)
                for line in lines:
                    try:
                        value = json.loads(line)
                        if isinstance(value, dict): rows.append(value)
                    except json.JSONDecodeError:
                        continue
            except OSError: continue
        rows = sorted(rows, key=lambda row: row.get("timestampUtc", row.get("timestamp", "")))
        return rows[-limit:] if limit else rows
