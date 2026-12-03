"""Espera progressiva após falhas consecutivas de login.

Alcance: um processo em uma estação. NÃO é compartilhada entre computadores
(nada em disco ou rede): atrapalha tentativas num PC da biblioteca sem
permitir que alguém bloqueie um aluno em todos eles. Usa time.monotonic(),
imune a mudanças de relógio. Não guarda senha, hash nem identificador
completo; as chaves existem só em memória.
"""
import time
from threading import Lock

from src.services.identity import login_key


class LoginThrottled(ValueError):
    """A espera ainda está ativa; ``seconds`` informa quanto falta."""
    def __init__(self, seconds):
        self.seconds = max(1, int(round(seconds)))
        super().__init__(f"Muitas tentativas sem sucesso. Aguarde {self.seconds} segundos e tente novamente.")


class LoginThrottle:
    """Contador por escopo (aluno, administração, recuperação) e identificador.

    Da quinta falha em diante, espera de 30 s que dobra até 5 min. Nunca bloqueia
    a conta em definitivo.
    """
    def __init__(self, threshold=5, base_delay=30, max_delay=300, reset_after=900, clock=time.monotonic):
        self.threshold, self.base_delay, self.max_delay, self.reset_after = threshold, base_delay, max_delay, reset_after
        self.clock = clock
        self._state = {}
        self._lock = Lock()

    @staticmethod
    def _key(scope, identifier):
        return scope, login_key(identifier)

    def _current(self, key, now):
        state = self._state.get(key)
        if state and now - state["last"] > self.reset_after and now >= state["until"]:
            self._state.pop(key, None)
            return None
        return state

    def check(self, scope, identifier):
        """Gera LoginThrottled enquanto a espera estiver ativa."""
        now = self.clock()
        with self._lock:
            state = self._current(self._key(scope, identifier), now)
            if state and state["until"] > now:
                raise LoginThrottled(state["until"] - now)

    def failure(self, scope, identifier):
        """Registra uma falha e devolve a espera imposta agora, em segundos (ou 0)."""
        now = self.clock()
        key = self._key(scope, identifier)
        with self._lock:
            state = self._current(key, now) or {"failures": 0, "until": 0.0, "last": now}
            state["failures"] += 1
            state["last"] = now
            delay = 0
            if state["failures"] >= self.threshold:
                delay = min(self.max_delay, self.base_delay * 2 ** (state["failures"] - self.threshold))
                state["until"] = now + delay
            self._state[key] = state
            return delay

    def success(self, scope, identifier):
        with self._lock:
            self._state.pop(self._key(scope, identifier), None)


# Uma instância por processo, comum a todas as telas de login (sair não zera a
# contagem). Os testes criam as próprias.
PROCESS_LOGIN_THROTTLE = LoginThrottle()
