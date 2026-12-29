"""Modern dark design system (Fusion style + dark QPalette + complete QSS)."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from .icons import asset_path


def build_stylesheet() -> str:
    """Build the complete application QSS with resolved SVG indicator paths."""
    check_svg = asset_path("check.svg")
    chevron_down = asset_path("chevron-down.svg")
    chevron_up_sm = asset_path("chevron-up-sm.svg")
    chevron_down_sm = asset_path("chevron-down-sm.svg")

    return f"""
/* ==================== Global Base ==================== */
QWidget {{
    background-color: #161920;
    color: #e8ecf5;
    font-family: "Segoe UI", "Microsoft YaHei UI", "Yu Gothic UI", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}}

QDialog {{
    background-color: #161920;
}}

QLabel {{
    background-color: transparent;
}}

QScrollArea {{
    border: none;
    background-color: transparent;
}}

QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}

/* ==================== Layout Surfaces ==================== */
QWidget#sidebar {{
    background-color: #101319;
    border-right: 1px solid #1f2431;
}}

QWidget#centerPane {{
    background-color: #161920;
}}

QWidget#inspectorPane {{
    background-color: #1b1f29;
    border-left: 1px solid #252c3b;
}}

QWidget#inspectorFooter {{
    background-color: #151821;
    border-top: 1px solid #252c3b;
}}

QWidget#panelCard {{
    background-color: #151822;
    border: 1px solid #252c3b;
    border-radius: 8px;
}}

QWidget#dangerCard {{
    background-color: #25181c;
    border: 1px solid #4a252c;
    border-radius: 8px;
}}

QWidget#infoBanner {{
    background-color: #141c2c;
    border: 1px solid #24365a;
    border-radius: 8px;
}}

QWidget#sidebarDivider {{
    background-color: #1f2431;
}}

QWidget#subtleDivider {{
    background-color: #252c3b;
}}

/* ==================== Typography & Badges ==================== */
QLabel#appTitle {{
    font-size: 16px;
    font-weight: 700;
    color: #f4f7fc;
}}

QLabel#pageTitle {{
    font-size: 17px;
    font-weight: 700;
    color: #f4f7fc;
}}

QLabel#inspectorTitle {{
    font-size: 15px;
    font-weight: 700;
    color: #f4f7fc;
}}

QLabel#cardTitle {{
    font-size: 12px;
    font-weight: 700;
    color: #c7d0e3;
    letter-spacing: 0.3px;
}}

QLabel#sectionHeader {{
    font-size: 11px;
    font-weight: 700;
    color: #707b94;
    letter-spacing: 0.6px;
    padding: 2px 4px;
}}

QLabel#mutedText {{
    color: #8b95ad;
    font-size: 12px;
}}

QLabel#warnText {{
    color: #fbbf24;
    font-size: 12px;
    background-color: #2b2212;
    border: 1px solid #59431d;
    border-radius: 6px;
    padding: 6px 10px;
}}

QLabel#behaviorBanner {{
    color: #c7d5f0;
    font-size: 12px;
    background-color: #141c2c;
    border: 1px solid #24365a;
    border-radius: 6px;
    padding: 7px 10px;
}}

QLabel#monoText {{
    font-family: "Cascadia Code", "Consolas", "SFMono-Regular", monospace;
    font-size: 12px;
    color: #cbd5e1;
}}

QLabel#countPill {{
    background-color: #202635;
    color: #9aa5be;
    border-radius: 9px;
    padding: 1px 7px;
    font-size: 11px;
    font-weight: 600;
}}

QLabel#countPillAlert {{
    background-color: #3a1f26;
    color: #f87171;
    border-radius: 9px;
    padding: 1px 7px;
    font-size: 11px;
    font-weight: 600;
}}

QLabel#techPill {{
    background-color: #252c3c;
    color: #b7c2d9;
    border: 1px solid #313a4f;
    border-radius: 5px;
    padding: 1px 5px;
    font-size: 10.5px;
    font-weight: 600;
}}

QLabel#statusOkPill {{
    background-color: #163026;
    color: #4ade80;
    border: 1px solid #22543d;
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 11px;
    font-weight: 600;
}}

QLabel#statusWarnPill {{
    background-color: #382b14;
    color: #fbbf24;
    border: 1px solid #6b4e1e;
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 11px;
    font-weight: 600;
}}

QLabel#statusErrPill {{
    background-color: #3b1c22;
    color: #f87171;
    border: 1px solid #6b2b36;
    border-radius: 5px;
    padding: 2px 7px;
    font-size: 11px;
    font-weight: 600;
}}

QLabel#dirtyBadge {{
    color: #fbbf24;
    font-size: 12px;
    font-weight: 600;
}}

QLabel#savedBadge {{
    color: #6b7690;
    font-size: 12px;
}}

QLabel#metricValue {{
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 14px;
    font-weight: 700;
    color: #eef2fa;
    border: none;
    background: transparent;
}}

QFrame#metricChip {{
    background-color: #1b202c;
    border: 1px solid #283044;
    border-radius: 6px;
}}

QFrame#metricChip QLabel {{
    border: none;
    background: transparent;
}}

/* ==================== Lists (Global + Sidebar Nav) ==================== */
QListWidget {{
    background-color: #141720;
    border: 1px solid #262d3d;
    border-radius: 8px;
    padding: 4px;
    outline: none;
    color: #dde3f0;
}}

QListWidget::item {{
    padding: 8px 10px;
    border-radius: 6px;
    margin: 2px 0;
    color: #d6dceb;
}}

QListWidget::item:hover {{
    background-color: #1d2230;
}}

QListWidget::item:selected {{
    background-color: #243559;
    color: #ffffff;
}}

QListWidget#navList {{
    background-color: transparent;
    border: none;
    border-radius: 0px;
    padding: 0px;
}}

QListWidget#navList::item {{
    padding: 2px 4px;
    border-radius: 7px;
    margin: 1px 0;
    color: #c9d2e4;
}}

QListWidget#navList::item:hover {{
    background-color: #1a1f2b;
}}

QListWidget#navList::item:selected {{
    background-color: #202d48;
    color: #ffffff;
}}

QWidget#navRowWidget, QWidget#sourceRowWidget {{
    background-color: transparent;
}}

/* ==================== Inputs ==================== */
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: #1f2431;
    border: 1px solid #2e3648;
    border-radius: 6px;
    padding: 5px 9px;
    color: #eef2fa;
    selection-background-color: #3a64c8;
    selection-color: #ffffff;
}}

QPlainTextEdit#monoEdit {{
    font-family: "Cascadia Code", "Consolas", "SFMono-Regular", monospace;
    font-size: 12px;
    background-color: #13161e;
    border: 1px solid #252c3b;
}}

QLineEdit:hover, QPlainTextEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: #3f4b66;
}}

QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: #4f7cff;
    background-color: #222838;
}}

QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background-color: #171a23;
    border-color: #232836;
    color: #5b647a;
}}

QComboBox {{
    padding-right: 24px;
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
    background: transparent;
}}

QComboBox::down-arrow {{
    image: url("{chevron_down}");
    width: 12px;
    height: 12px;
}}

QComboBox QAbstractItemView {{
    background-color: #1b1f29;
    border: 1px solid #323b50;
    border-radius: 6px;
    padding: 4px;
    outline: none;
    color: #e8ecf5;
    selection-background-color: #263961;
    selection-color: #ffffff;
}}

QSpinBox, QDoubleSpinBox {{
    padding-right: 20px;
}}

QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 20px;
    border: none;
    background: transparent;
    border-top-right-radius: 6px;
}}

QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 20px;
    border: none;
    background: transparent;
    border-bottom-right-radius: 6px;
}}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: #2b3447;
}}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{chevron_up_sm}");
    width: 10px;
    height: 10px;
}}

QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{chevron_down_sm}");
    width: 10px;
    height: 10px;
}}

/* ==================== Checkboxes (Global + Table/List Indicators) ==================== */
QCheckBox {{
    spacing: 8px;
    color: #dce2f0;
    background: transparent;
}}

QCheckBox:disabled {{
    color: #5b647a;
}}

QCheckBox::indicator, QAbstractItemView::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    background-color: #1a1f2b;
    border: 1px solid #3c465e;
}}

QCheckBox::indicator:hover, QAbstractItemView::indicator:hover {{
    border-color: #5b84f5;
    background-color: #212838;
}}

QCheckBox::indicator:checked, QAbstractItemView::indicator:checked {{
    background-color: #4f7cff;
    border-color: #4f7cff;
    image: url("{check_svg}");
}}

QCheckBox::indicator:checked:hover, QAbstractItemView::indicator:checked:hover {{
    background-color: #638cff;
    border-color: #638cff;
}}

QCheckBox::indicator:disabled, QAbstractItemView::indicator:disabled {{
    background-color: #171a23;
    border-color: #2a3142;
}}

/* ==================== Buttons ==================== */
QPushButton {{
    background-color: #232938;
    border: 1px solid #323b4f;
    border-radius: 6px;
    padding: 5px 12px;
    color: #e2e7f2;
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: #2c3447;
    border-color: #495775;
    color: #ffffff;
}}

QPushButton:pressed {{
    background-color: #1d2230;
}}

QPushButton:disabled {{
    background-color: #1b1f2a;
    border-color: #262d3d;
    color: #59637a;
}}

QPushButton#primaryBtn {{
    background-color: #4f7cff;
    border: 1px solid #638cff;
    color: #ffffff;
    font-weight: 600;
}}

QPushButton#primaryBtn:hover {{
    background-color: #638cff;
    border-color: #779bff;
}}

QPushButton#primaryBtn:pressed {{
    background-color: #3d68e6;
}}

QPushButton#primaryBtn:disabled {{
    background-color: #232b3f;
    border-color: #2d364d;
    color: #63708d;
}}

QPushButton#ghostBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    text-align: left;
    padding: 7px 10px;
    color: #b4bed4;
    font-weight: 500;
}}

QPushButton#ghostBtn:hover {{
    background-color: #1a1f2b;
    color: #f4f7fc;
}}

QPushButton#iconBtn {{
    padding: 0px;
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: #9aa5be;
}}

QPushButton#iconBtn:hover {{
    background-color: #222938;
    border-color: #313b50;
    color: #ffffff;
}}

QPushButton#rowIconBtn {{
    padding: 0px;
    background-color: transparent;
    border: none;
    border-radius: 4px;
    color: #8c97b0;
}}

QPushButton#rowIconBtn:hover {{
    background-color: rgba(255, 255, 255, 0.10);
    color: #ffffff;
}}

QPushButton#dangerBtn {{
    background-color: #361c22;
    border: 1px solid #622d37;
    color: #f89aa4;
    font-weight: 500;
}}

QPushButton#dangerBtn:hover {{
    background-color: #49232b;
    border-color: #843a47;
    color: #ffd0d5;
}}

QPushButton#dangerBtn:disabled {{
    background-color: #201a1e;
    border-color: #33262b;
    color: #6e5860;
}}

QPushButton#dangerGhostBtn {{
    background-color: transparent;
    border: 1px solid #4a262e;
    color: #e88995;
    font-weight: 500;
}}

QPushButton#dangerGhostBtn:hover {{
    background-color: #361c22;
    border-color: #703542;
    color: #ffcbd2;
}}

QPushButton#warnBtn {{
    background-color: #3a2b14;
    border: 1px solid #75531f;
    color: #fbbf24;
    font-weight: 600;
}}

QPushButton#warnBtn:hover {{
    background-color: #4a3719;
    border-color: #9a6d28;
}}

QPushButton#microBtn {{
    padding: 2px 6px;
    font-size: 11px;
    background-color: #222836;
    border: 1px solid #30394d;
    border-radius: 5px;
    color: #c5cde0;
}}

QPushButton#microBtn:hover {{
    background-color: #2c3548;
    border-color: #4b5a78;
    color: #ffffff;
}}

QPushButton#microBtn:disabled {{
    background-color: #1a1f2a;
    border-color: #252c3b;
    color: #555f75;
}}

QToolButton {{
    background-color: #232938;
    border: 1px solid #323b4f;
    border-radius: 6px;
    padding: 4px 8px;
    color: #e2e7f2;
}}

QToolButton:hover {{
    background-color: #2c3447;
    border-color: #495775;
}}

QToolButton::menu-indicator {{
    image: none;
    width: 0px;
}}

/* ==================== Menus & Tooltips ==================== */
QMenu {{
    background-color: #1b1f29;
    border: 1px solid #323b50;
    border-radius: 8px;
    padding: 5px;
    color: #e8ecf5;
}}

QMenu::item {{
    padding: 6px 14px;
    border-radius: 5px;
}}

QMenu::item:selected {{
    background-color: #263961;
    color: #ffffff;
}}

QMenu::separator {{
    height: 1px;
    background: #283042;
    margin: 4px 6px;
}}

QToolTip {{
    background-color: #1f2431;
    border: 1px solid #39445c;
    border-radius: 5px;
    padding: 4px 8px;
    color: #eef2fa;
    font-size: 12px;
}}

/* ==================== Tables ==================== */
QTableWidget {{
    background-color: #141720;
    alternate-background-color: #181c26;
    border: 1px solid #232938;
    border-radius: 8px;
    gridline-color: #202635;
    selection-background-color: #24365c;
    selection-color: #ffffff;
    outline: none;
}}

QTableWidget::item {{
    padding: 4px 8px;
    border: none;
}}

QTableWidget::item:hover {{
    background-color: #1d2331;
}}

QTableWidget::item:selected {{
    background-color: #24365c;
    color: #ffffff;
}}

QHeaderView::section {{
    background-color: #1a1e28;
    color: #8c96ad;
    padding: 7px 8px;
    border: none;
    border-bottom: 1px solid #252c3b;
    font-weight: 600;
    font-size: 12px;
}}

QHeaderView::section:hover {{
    color: #dce2f0;
    background-color: #202533;
}}

QTableCornerButton::section {{
    background-color: #1a1e28;
    border: none;
}}

/* ==================== Modern Underline Tabs ==================== */
QTabWidget::pane {{
    border: none;
    border-top: 1px solid #252c3b;
    background-color: transparent;
}}

QTabBar::tab {{
    background-color: transparent;
    color: #8b95ad;
    padding: 8px 14px;
    margin-right: 4px;
    border: none;
    border-bottom: 2px solid transparent;
    font-weight: 500;
}}

QTabBar::tab:hover {{
    color: #dce2f0;
}}

QTabBar::tab:selected {{
    color: #f4f7fc;
    border-bottom: 2px solid #4f7cff;
    font-weight: 600;
}}

/* ==================== Splitter, StatusBar, ProgressBar ==================== */
QSplitter::handle {{
    background-color: #222836;
    width: 1px;
    height: 1px;
}}

QSplitter::handle:hover {{
    background-color: #4f7cff;
}}

QStatusBar {{
    background-color: #0e1116;
    color: #8b95ad;
    border-top: 1px solid #1f2431;
    font-size: 12px;
    padding-left: 8px;
}}

QStatusBar::item {{
    border: none;
}}

QProgressBar {{
    background-color: #1e2330;
    border: 1px solid #2e3648;
    border-radius: 5px;
    text-align: center;
    height: 14px;
    font-size: 11px;
    color: #eef2fa;
}}

QProgressBar::chunk {{
    background-color: #4f7cff;
    border-radius: 4px;
}}

/* ==================== Flat Dark Scrollbars ==================== */
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 1px;
}}

QScrollBar::handle:vertical {{
    background: #323a4d;
    border-radius: 3px;
    min-height: 28px;
}}

QScrollBar::handle:vertical:hover {{
    background: #47536e;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 1px 2px;
}}

QScrollBar::handle:horizontal {{
    background: #323a4d;
    border-radius: 3px;
    min-width: 28px;
}}

QScrollBar::handle:horizontal:hover {{
    background: #47536e;
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
    width: 0px;
}}
"""


APP_QSS = build_stylesheet()


def build_dark_palette() -> QPalette:
    """Create a cohesive dark QPalette paired with the Fusion style."""
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#161920"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#e8ecf5"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#13161d"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#1a1e27"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1f2431"))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor("#eef2fa"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#e8ecf5"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#232938"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#e2e7f2"))
    pal.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Link, QColor("#638cff"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#263961"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#5b647a"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor("#5b647a"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#59637a"))
    return pal


def apply_theme(app: QApplication) -> None:
    """Apply Fusion style, dark QPalette, and complete QSS stylesheet."""
    app.setStyle("Fusion")
    app.setPalette(build_dark_palette())
    app.setStyleSheet(build_stylesheet())
