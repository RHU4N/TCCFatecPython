"""Expiração da sessão por inatividade nos computadores compartilhados.

Qualquer tecla, clique, rolagem ou movimento conta como atividade, então ler
um documento mantém a sessão. Antes de expirar há um aviso com "Continuar" por
WARNING_SECONDS. Usa time.monotonic(). Nada é gravado: não existe "lembrar de
mim" nem arquivo de sessão.
"""
import time

from PySide6.QtCore import QEvent, QObject, QTimer, Signal

ACTIVITY_EVENTS = {QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.Wheel,
                   QEvent.MouseMove, QEvent.TouchBegin}
WARNING_SECONDS = 60


class InactivityMonitor(QObject):
    """Filtro de eventos do aplicativo que emite aviso, retomada e expiração."""
    warning = Signal(int)   # seconds left
    expired = Signal()
    resumed = Signal()

    def __init__(self, timeout_minutes, parent=None, clock=time.monotonic, interval_ms=1000):
        super().__init__(parent)
        self.timeout = max(0, int(timeout_minutes or 0)) * 60
        self.clock = clock
        self.last_activity = clock()
        self.warning_shown = False
        self.finished = False
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.check)

    @property
    def enabled(self):
        return self.timeout > 0

    def start(self, app):
        if self.enabled:
            app.installEventFilter(self)
            self._timer.start()

    def stop(self, app=None):
        self.finished = True
        self._timer.stop()
        if app is not None:
            app.removeEventFilter(self)

    def eventFilter(self, _obj, event):
        if event.type() in ACTIVITY_EVENTS and not self.finished:
            self.touch()
        return False

    def touch(self):
        self.last_activity = self.clock()
        if self.warning_shown:
            self.warning_shown = False
            self.resumed.emit()

    def idle_seconds(self):
        return self.clock() - self.last_activity

    def check(self):
        if not self.enabled or self.finished:
            return
        idle = self.idle_seconds()
        if idle >= self.timeout:
            self.finished = True
            self._timer.stop()
            self.expired.emit()
        elif idle >= self.timeout - min(WARNING_SECONDS, self.timeout // 2) and not self.warning_shown:
            self.warning_shown = True
            self.warning.emit(int(round(self.timeout - idle)))
