"""Tema institucional, independente da preferência clara/escura do Windows."""
import os
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette


def apply_theme(app):
    if not app or app.property("fatecThemeApplied"):
        return
    # O plugin offscreen do Qt no Windows pode não listar as fontes do sistema. Nesse caso
    # carrega a fonte instalada no Windows (nenhuma fonte é distribuída).
    if os.name == "nt" and not QFontDatabase.hasFamily("Segoe UI"):
        font_dir = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts")
        for name in ("segoeui.ttf", "segoeuib.ttf"):
            QFontDatabase.addApplicationFont(os.path.join(font_dir, name))
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    palette = QPalette()
    for role, color in {
        QPalette.Window: "#f4f6f8", QPalette.WindowText: "#202c39",
        QPalette.Base: "#ffffff", QPalette.AlternateBase: "#f1f4f7",
        QPalette.Text: "#202c39", QPalette.Button: "#ffffff",
        QPalette.ButtonText: "#202c39", QPalette.Highlight: "#ad2334",
        QPalette.HighlightedText: "#ffffff", QPalette.ToolTipBase: "#202c39",
        QPalette.ToolTipText: "#ffffff", QPalette.PlaceholderText: "#657488",
    }.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(APP_STYLESHEET)
    app.setProperty("fatecThemeApplied", True)


APP_STYLESHEET = r"""
* {
    font-family: "Segoe UI";
    font-size: 13px;
    color: #1f2937;
}
QMainWindow, QDialog {
    background: #f4f7fb;
}
QToolTip {
    color: #ffffff;
    background: #1f2937;
    border: 0;
    padding: 6px 9px;
}
QLabel#appTitle {
    color: #ffffff;
    font-size: 25px;
    font-weight: 700;
}
QLabel#appSubtitle {
    color: #dbeafe;
    font-size: 13px;
}
QFrame#headerFrame {
    background: #173a63;
    border: none;
    border-radius: 0 0 16px 16px;
}
QFrame#searchPanel, QFrame#dialogCard, QFrame#summaryPanel {
    background: #ffffff;
    border: 1px solid #dce5ef;
    border-radius: 12px;
}
QLineEdit, QComboBox, QPlainTextEdit {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    padding: 8px 10px;
    selection-background-color: #2f6fa8;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {
    border: 2px solid #2f6fa8;
    padding: 7px 9px;
}
QLineEdit#catalogSearch {
    min-height: 24px;
    font-size: 14px;
    padding: 10px 13px;
}
QComboBox {
    min-height: 22px;
    padding-right: 24px;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    selection-background-color: #e7f0f8;
    selection-color: #173a63;
    padding: 4px;
}
QPushButton {
    background: #e8eef5;
    border: 1px solid #cbd7e3;
    border-radius: 8px;
    color: #26445f;
    font-weight: 600;
    min-height: 20px;
    padding: 8px 14px;
}
QPushButton:hover {
    background: #dce8f3;
    border-color: #9fb8ce;
}
QPushButton:focus, QCheckBox:focus, QToolButton:focus {
    border: 2px solid #315f87;
}
QPushButton:pressed {
    background: #cdddea;
}
QPushButton:disabled {
    color: #94a3b8;
    background: #f1f5f9;
}
QPushButton[variant="primary"] {
    color: #ffffff;
    background: #246499;
    border-color: #246499;
}
QPushButton[variant="primary"]:hover {
    background: #1b527f;
}
QPushButton[variant="quiet"] {
    background: transparent;
    border-color: transparent;
}
QPushButton[variant="danger"] {
    color: #9f3232;
    background: #fff3f3;
    border-color: #f0caca;
}
QLabel#sectionTitle {
    color: #173a63;
    font-size: 18px;
    font-weight: 700;
}
QLabel#sectionHint, QLabel#fieldCaption, QLabel#resultCount {
    color: #64748b;
}
QListWidget#catalogList {
    background: transparent;
    border: none;
    outline: none;
    padding: 1px;
}
QListWidget#catalogList::item {
    background: transparent;
    border: none;
}
QFrame#tccCard {
    background: #ffffff;
    border: 1px solid #dce5ef;
    border-radius: 12px;
}
QFrame#tccCard:hover {
    background: #fbfdff;
    border: 1px solid #91b6d4;
}
QFrame#tccCard[selected="true"] {
    background: #f3f8fc;
    border: 2px solid #2f6fa8;
}
QLabel#cardTitle {
    color: #173a63;
    font-size: 17px;
    font-weight: 700;
}
QLabel#cardAuthors {
    color: #4b6075;
    font-size: 13px;
}
QLabel#cardMeta {
    color: #43576a;
    background: #f2f6fa;
    border: 1px solid #e2e8f0;
    border-radius: 7px;
    padding: 4px 7px;
}
QLabel#typeBadge {
    color: #165078;
    background: #e3f0f8;
    border: 1px solid #c7dfef;
    border-radius: 8px;
    padding: 4px 8px;
    font-weight: 700;
}
QLabel#cardSummary {
    color: #64748b;
    line-height: 1.3;
}
QStatusBar {
    background: #edf2f7;
    color: #526579;
    border-top: 1px solid #dce5ef;
}
QScrollBar:vertical {
    background: transparent;
    width: 11px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #b7c7d6;
    border-radius: 5px;
    min-height: 32px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QDialogButtonBox QPushButton {
    min-width: 86px;
}
QLabel#detailTitle {
    color: #173a63;
    font-size: 22px;
    font-weight: 700;
}
QLabel#detailValue {
    color: #26394b;
    font-size: 14px;
}
QLabel#detailSection {
    color: #173a63;
    font-size: 14px;
    font-weight: 700;
}
QListWidget#adminFileList {
    background: #ffffff;
    border: 1px solid #dce5ef;
    border-radius: 10px;
    padding: 6px;
}
QDialog#protectedViewer {
    background: #0d1520;
}
QFrame#viewerHeader, QFrame#viewerToolbar {
    background: #162332;
    border: 1px solid #25394d;
    border-radius: 10px;
}
QDialog#protectedViewer QLabel#viewerTitle {
    color: #f8fafc;
    font-size: 15px;
    font-weight: 700;
}
QDialog#protectedViewer QLabel#viewerInfo {
    color: #d7e2ec;
    font-weight: 600;
}
QDialog#protectedViewer QLabel#securityBadge {
    color: #bde7cf;
    background: #174633;
    border: 1px solid #28745a;
    border-radius: 8px;
    padding: 5px 9px;
    font-weight: 700;
}
QDialog#protectedViewer QPushButton {
    color: #e5edf5;
    background: #24384b;
    border-color: #3a5269;
}
QDialog#protectedViewer QPushButton:hover {
    background: #31516d;
}
QDialog#protectedViewer QPushButton[variant="primary"] {
    background: #2f78ad;
    border-color: #2f78ad;
}
QScrollArea#documentScroll {
    background: #0b1119;
    border: none;
    border-radius: 10px;
}
QLabel#protectedShield {
    color: #ffffff;
    background: #111d2a;
    border: 1px solid #2e465c;
    border-radius: 12px;
    font-size: 26px;
    font-weight: 700;
    padding: 42px;
}
"""

# Cores: vermelho institucional, texto ardósia, superfícies brancas; espaços 4/8/12/16.
APP_STYLESHEET += r"""
QMainWindow, QDialog, QWidget#loginSurface { background: #f4f6f8; }
QFrame#headerFrame { background: #8e1f30; border-radius: 0; }
QLabel#appTitle { font-size: 23px; }
QLabel#appSubtitle { color: #fff0f1; }
QLabel#sectionTitle, QLabel#detailTitle, QLabel#cardTitle { color: #27374a; }
QPushButton { background: #ffffff; border-color: #c9d1db; padding: 6px 12px; border-radius: 6px; }
QPushButton:hover { background: #fceef0; border-color: #ad2334; }
QPushButton:focus, QCheckBox:focus, QToolButton:focus { border: 2px solid #315f87; }
QPushButton[variant="primary"] { background: #ad2334; color: #ffffff; border-color: #ad2334; }
QPushButton[variant="primary"]:hover { background: #8e1f30; }
QLineEdit, QComboBox, QPlainTextEdit { border-radius: 6px; padding: 6px 9px; }
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border: 2px solid #ad2334; padding: 5px 8px; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: top right; width: 28px; border-left: 1px solid #c9d1db; background: #eef1f5; }
QComboBox::down-arrow { image: url("__ARROW__"); width: 12px; height: 8px; }
QComboBox QLineEdit, QComboBox QLineEdit:focus { border: none; background: transparent; padding: 0; min-height: 0; }
QTableWidget { background: #ffffff; alternate-background-color: #f4f6f8; gridline-color: #e2e6eb; border: 1px solid #d8dee6; selection-background-color: #fce4e8; selection-color: #202c39; }
QHeaderView::section { background: #e9edf2; color: #334155; font-weight: 600; padding: 8px; border: none; border-bottom: 1px solid #ccd4df; }
QTabWidget::pane { border: 1px solid #d8dee6; background: #ffffff; }
QTabBar::tab { background: #e9edf2; color: #334155; padding: 10px 16px; }
QTabBar::tab:selected { background: #ffffff; color: #8e1f30; border-top: 3px solid #ad2334; }
QLabel#errorMessage { color: #a1192c; background: #fdeef0; padding: 10px; border-radius: 6px; }
QFrame#tccCard { border-radius: 8px; }
QFrame#tccCard[selected="true"] { background: #fff6f7; border: 2px solid #ad2334; }
QLabel#cardTitle { font-size: 15px; }
QLabel#cardMeta { background: transparent; border: none; padding: 0; }
QDialog#protectedViewer QLabel { color: #dce5ef; }
QDialog#protectedViewer QListWidget { background: #162332; color: #dce5ef; border: none; }
QDialog#protectedViewer QListWidget::item:selected { background: #31516d; }
"""

# Etapa 07: identidade institucional (vermelho Fatec escuro, neutros, superfícies claras).
APP_STYLESHEET += r"""
QFrame#headerFrame { background: #7a1626; border-bottom: 3px solid #5c0f1c; }
QLabel#appTitle { color: #ffffff; font-size: 18px; font-weight: 700; }
QLabel#appSubtitle { color: #f6d9dd; font-size: 12px; }
QLabel#headerIdentity { color: #ffffff; background: #8f2233; border-radius: 12px; padding: 4px 10px; font-size: 12px; }
QPushButton[variant="header"] { color: #ffffff; background: transparent; border: 1px solid #b4535f; border-radius: 6px; padding: 5px 11px; }
QPushButton[variant="header"]:hover { background: #8f2233; border-color: #ffffff; }
QPushButton[variant="header"]:focus { border: 2px solid #ffffff; }
QFrame#searchPanel { border-radius: 8px; border-color: #dde3ea; }
QLineEdit#catalogSearch { font-size: 14px; min-height: 22px; padding: 7px 12px; border: 1px solid #b9c3cf; }
QPushButton:checked { background: #fbe9ec; border-color: #ad2334; color: #7a1626; }
QLabel#sectionTitleSmall { color: #27374a; font-size: 14px; font-weight: 700; }
QLabel#fieldCaption { color: #4b5563; font-size: 12px; font-weight: 600; }
QFrame#tccCard { border: 1px solid #dfe5ec; border-left: 4px solid #d9dee5; border-radius: 6px; }
QFrame#tccCard:hover { border-left: 4px solid #ad2334; background: #ffffff; }
QFrame#tccCard[selected="true"] { border: 1px solid #ad2334; border-left: 4px solid #ad2334; background: #fff7f8; }
QLabel#cardTitle { color: #1f2937; font-size: 15px; font-weight: 700; }
QLabel#cardAuthors { color: #374151; font-size: 13px; }
QLabel#cardMeta, QLabel#cardKeywords { color: #4b5563; font-size: 12px; }
QLabel#typeBadge { color: #7a1626; background: #fbe9ec; border: 1px solid #f1c6cd; border-radius: 10px; padding: 2px 8px; font-size: 11px; }
QLabel#statusBadge { color: #7c4a03; background: #fff4ce; border: 1px solid #f2d589; border-radius: 10px; padding: 2px 8px; font-size: 11px; font-weight: 700; }
QListWidget#adminNav { background: #ffffff; border: none; border-right: 1px solid #dde3ea; outline: none; padding: 8px 0; font-size: 13px; }
QListWidget#adminNav::item { padding: 9px 14px; color: #374151; border-left: 3px solid transparent; }
QListWidget#adminNav::item:selected { background: #fbe9ec; color: #7a1626; border-left: 3px solid #ad2334; font-weight: 700; }
QListWidget#adminNav::item:hover { background: #f4f6f8; }
QLabel#navSection { color: #6b7280; font-size: 11px; font-weight: 700; padding: 10px 14px 2px 14px; }
QTableView { background: #ffffff; alternate-background-color: #f7f8fa; gridline-color: #eceff3; border: 1px solid #dde3ea; selection-background-color: #fbe2e6; selection-color: #1f2937; }
QProgressBar { border: 1px solid #d0d7e0; border-radius: 6px; background: #eef1f5; text-align: center; height: 18px; }
QProgressBar::chunk { background: #ad2334; border-radius: 5px; }
QPushButton[variant="danger"] { color: #9f1d2f; background: #fff3f4; border-color: #f0c2c8; }
"""

APP_STYLESHEET += r"""
QFrame#loginHeader, QFrame#dialogHeader { background: #7a1626; border-bottom: 3px solid #5c0f1c; }
QLabel#loginBrand, QLabel#dialogHeaderBrand { color: #f6d9dd; font-size: 11px; font-weight: 700; letter-spacing: 1px; }
QLabel#loginTitle, QLabel#dialogHeaderTitle { color: #ffffff; font-size: 18px; font-weight: 700; }
QLabel#loginTitle { font-size: 20px; }
QLabel#dialogHeaderSubtitle { color: #f6d9dd; font-size: 12px; }
QLabel#noticeBox { color: #374151; background: #f8fafc; border: 1px solid #e2e8f0; border-left: 3px solid #ad2334; border-radius: 6px; padding: 8px 10px; }
QLabel#recoveryKeyBox { color: #1f2937; background: #fff8f8; border: 2px solid #ad2334; border-radius: 8px; padding: 12px 14px; font-family: "Consolas", "Courier New", monospace; font-size: 15px; font-weight: 700; }
QGroupBox { background: #ffffff; border: 1px solid #dde3ea; border-radius: 8px; margin-top: 10px; padding: 14px 12px 12px 12px; font-weight: 700; color: #27374a; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 10px; padding: 0 6px; color: #27374a; background: #f4f6f8; border-radius: 4px; }
QLabel#statusBanner { color: #1f2937; background: #ffffff; border: 1px solid #dde3ea; border-radius: 6px; padding: 7px 10px; }
QTableWidget { alternate-background-color: #f7f8fa; }
QFrame#importBanner { color: #1e293b; background: #f1f5f9; border: 1px solid #cbd5e1; border-left: 4px solid #7a1626; border-radius: 6px; padding: 6px 10px; }
QFrame#reviewBanner { color: #78350f; background: #fffbeb; border: 1px solid #f59e0b; border-left: 4px solid #d97706; border-radius: 6px; padding: 6px 10px; }
QLabel#reviewNotice { color: #78350f; background: #fffbeb; border: 1px solid #fcd34d; border-left: 4px solid #d97706; border-radius: 6px; padding: 8px 10px; }
QFrame#evidenceBox { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 6px 8px; }
QLineEdit[attention="true"], QComboBox[attention="true"], QPlainTextEdit[attention="true"] { border: 2px solid #d97706; background: #fffbeb; }
QLabel[role="fieldHint"] { color: #92400e; font-size: 11px; }
QPushButton[attention="true"] { background: #fffbeb; border-color: #d97706; color: #78350f; font-weight: 700; }
"""

from pathlib import Path
APP_STYLESHEET = APP_STYLESHEET.replace("__ARROW__", (Path(__file__).parent / "assets" / "chevron.svg").as_posix())
