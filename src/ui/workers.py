"""Operações de disco e rede fora da thread da interface."""
from PySide6.QtCore import QObject, QRunnable, Signal, Qt
from shiboken6 import isValid


def connect_worker(signal, owner, callback):
    """Entrega o resultado na GUI, enquanto o objeto C++ de destino existir.

    A conexão enfileirada leva a chamada para a thread da interface; ``isValid``
    descarta resultados que chegam depois de a janela ser destruída. Conectar um
    sinal de trabalho diretamente a um widget derruba o processo nesse caso.
    """
    def deliver(*args):
        if isValid(owner):
            callback(*args)

    signal.connect(deliver, Qt.ConnectionType.QueuedConnection)


class OperationSignals(QObject):
    """Sinais de um trabalho (QRunnable não é QObject e não pode tê-los)."""
    completed = Signal(object)
    failed = Signal(str)


class OperationWorker(QRunnable):
    """Executa ``operation`` no QThreadPool. Após start(), a vida do runnable pertence ao pool.

    Guarde uma referência em Python até o resultado chegar. ``operation`` não
    pode tocar em widgets.
    """
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.signals = OperationSignals()

    def run(self):
        try:
            result = self.operation()
        except Exception as error:
            self.signals.failed.emit(str(error) or type(error).__name__)
        else:
            self.signals.completed.emit(result)
