"""Regressões de layout da validação final em telas baixas."""
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from src.services.integrity_service import IntegrityIssue, IntegrityReport
from src.ui.import_dialog import ImportDialog


@pytest.mark.parametrize("size", [(640, 420), (820, 520), (980, 660)])
def test_import_buttons_stay_visible_without_overlap(size):
    app = QApplication.instance() or QApplication([])
    dialog = ImportDialog(SimpleNamespace(active_courses=lambda: ["ADS"], storage=None), SimpleNamespace(role="ADMIN"))
    dialog.show()
    dialog.resize(*size)
    dialog.progress.setVisible(True)
    dialog.status.setText("Concluído: resumo sintético longo do lote. " * 4)
    dialog.counters.setText("Selecionados: 3 • Processados: 3 • Pendentes: 0 • " * 3)
    for _ in range(5):
        app.processEvents()
    buttons = [button for button in dialog._action_buttons if button.isVisible()]
    assert all(dialog.rect().contains(button.geometry()) for button in buttons)
    assert not any(first.geometry().intersects(second.geometry())
                   for index, first in enumerate(buttons) for second in buttons[index + 1:])
    dialog.close()
    dialog.deleteLater()
    app.processEvents()


def test_integrity_summary_on_screen_stays_short_and_lists_only_findings():
    issues = (IntegrityIssue("PDF_AUSENTE", "a", "x", "d"), IntegrityIssue("ANO_INVALIDO", "b", "y", "d"))
    text = IntegrityReport(9, 7, 2, issues, 0, 1, False).screen_text()
    assert text.count("\n") <= 1 and "Problemas: 2" in text
    assert "Documento ausente: 1" in text and ": 0;" not in text
    assert len(IntegrityReport(9, 7, 2, issues, 0, 1, False).details_text().splitlines()) > 20
