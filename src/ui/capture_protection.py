"""Exclusão de captura do Windows para o leitor protegido."""

import ctypes
import sys


WDA_MONITOR = 0x00000001
WDA_EXCLUDEFROMCAPTURE = 0x00000011


def exclude_window_from_capture(window_id: int) -> bool:
    """Pede que ferramentas de captura compatíveis omitam a janela.

    ``WDA_EXCLUDEFROMCAPTURE`` existe a partir do Windows 10 2004; versões
    anteriores podem ter só a alternativa de monitor. Devolve True se o Windows
    aceitou. Não impede fotografar a tela.
    """
    if sys.platform != "win32" or not window_id:
        return False

    try:
        user32 = ctypes.windll.user32
        if user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(window_id)), WDA_EXCLUDEFROMCAPTURE):
            return True
        return bool(user32.SetWindowDisplayAffinity(ctypes.c_void_p(int(window_id)), WDA_MONITOR))
    except (AttributeError, OSError):
        return False
