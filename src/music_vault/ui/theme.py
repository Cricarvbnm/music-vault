"""Refined modern dark theme with crisp 3-pane surface hierarchy."""

APP_QSS = """
QWidget {
    background-color: #191c24;
    color: #e7eaf2;
    font-family: "Segoe UI", "Microsoft YaHei UI", "Yu Gothic UI", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}

QWidget#sidebar {
    background-color: #14161c;
    border-right: 1px solid #262b36;
}

QWidget#sidebar QLabel {
    background-color: transparent;
}

QLabel#appTitle {
    font-size: 16px;
    font-weight: 700;
    color: #f3f5fa;
}

QLabel#sectionHeader {
    font-size: 11px;
    font-weight: 700;
    color: #7b8499;
    letter-spacing: 0.5px;
    padding: 4px 4px 2px 4px;
}

QLabel#mutedText {
    color: #8b94a8;
    font-size: 12px;
}

QLabel#dirtyBadge {
    color: #f5b942;
    font-size: 12px;
    font-weight: 600;
}

QWidget#centerPane {
    background-color: #191c24;
}

QWidget#inspectorPane {
    background-color: #1d212b;
    border-left: 1px solid #262b36;
}

QWidget#inspectorPane QLabel {
    background-color: transparent;
}

QListWidget#navList {
    background-color: transparent;
    border: none;
    outline: none;
}

QListWidget#navList::item {
    padding: 7px 10px;
    border-radius: 6px;
    margin: 1px 0;
    color: #cfd5e3;
}

QListWidget#navList::item:hover {
    background-color: #1f232e;
}

QListWidget#navList::item:selected {
    background-color: #293857;
    color: #ffffff;
    font-weight: 600;
}

QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #242936;
    border: 1px solid #32394a;
    border-radius: 6px;
    padding: 5px 8px;
    color: #eef1f7;
    selection-background-color: #3a64b8;
}

QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #5a87e8;
}

QPushButton {
    background-color: #262c3a;
    border: 1px solid #353d50;
    border-radius: 6px;
    padding: 6px 12px;
    color: #e7eaf2;
}

QPushButton:hover {
    background-color: #303749;
    border-color: #4f73bf;
}

QPushButton:pressed {
    background-color: #202531;
}

QPushButton#primaryBtn {
    background-color: #3462c8;
    border-color: #4b78dc;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#primaryBtn:hover {
    background-color: #4070db;
}

QPushButton#ghostBtn {
    background-color: transparent;
    border: 1px solid transparent;
    text-align: left;
    padding: 6px 10px;
    color: #b8c1d6;
}

QPushButton#ghostBtn:hover {
    background-color: #1f232e;
    color: #ffffff;
}

QPushButton#dangerBtn {
    background-color: #3b2226;
    border-color: #5e3037;
    color: #f2a2a9;
}

QPushButton#dangerBtn:hover {
    background-color: #4f2a30;
}

QPushButton#iconBtn {
    padding: 0px;
    font-size: 15px;
    font-weight: 700;
    background-color: #222734;
    border: 1px solid #323a4d;
    border-radius: 6px;
    color: #dce2f0;
}

QPushButton#iconBtn:hover {
    background-color: #2f384c;
    border-color: #5a87e8;
    color: #ffffff;
}

QWidget#sourceRowWidget {
    background-color: transparent;
}

QLabel#sourceCountBadge {
    color: #7f899e;
    font-size: 11px;
    background-color: transparent;
}

QPushButton#rowIconBtn {
    padding: 0px;
    font-size: 13px;
    background-color: transparent;
    border: none;
    border-radius: 4px;
    color: #9aa4bc;
}

QPushButton#rowIconBtn:hover {
    background-color: rgba(255, 255, 255, 0.10);
    color: #ffffff;
}

QPushButton#warnBtn {
    background-color: #3d2e17;
    border: 1px solid #7c5924;
    color: #fbbf24;
    font-weight: 600;
}

QPushButton#warnBtn:hover {
    background-color: #4f3b1d;
    border-color: #a1742f;
}

QMenu {
    background-color: #1d212b;
    border: 1px solid #32394a;
    border-radius: 6px;
    padding: 4px;
    color: #e7eaf2;
}

QMenu::item {
    padding: 6px 14px;
    border-radius: 4px;
}

QMenu::item:selected {
    background-color: #293857;
    color: #ffffff;
}

QMenu::separator {
    height: 1px;
    background: #2c3242;
    margin: 4px 6px;
}

QTableWidget {
    background-color: #191c24;
    alternate-background-color: #1d212a;
    border: 1px solid #282d3a;
    border-radius: 8px;
    gridline-color: #232836;
    selection-background-color: #2a3e66;
    selection-color: #ffffff;
    outline: none;
}

QTableWidget::item {
    padding: 4px 6px;
    border: none;
}

QHeaderView::section {
    background-color: #1f232e;
    color: #8f98ad;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid #2b3140;
    font-weight: 600;
    font-size: 12px;
}

QTabWidget::pane {
    border: 1px solid #2a303f;
    border-radius: 8px;
    background-color: #1d212b;
    top: -1px;
}

QTabBar::tab {
    background-color: transparent;
    color: #8f98ad;
    padding: 7px 14px;
    border: 1px solid transparent;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}

QTabBar::tab:selected {
    background-color: #1d212b;
    color: #ffffff;
    border-color: #2a303f;
    font-weight: 600;
}

QSplitter::handle {
    background-color: #262b36;
    width: 1px;
    height: 1px;
}

QStatusBar {
    background-color: #111318;
    color: #8f98ad;
    border-top: 1px solid #242936;
}

QProgressBar {
    background-color: #222633;
    border: 1px solid #303748;
    border-radius: 4px;
    text-align: center;
    height: 14px;
    font-size: 11px;
}

QProgressBar::chunk {
    background-color: #3b6cd4;
    border-radius: 3px;
}

QScrollBar:vertical {
    background: transparent;
    width: 9px;
}

QScrollBar::handle:vertical {
    background: #343b4c;
    border-radius: 4px;
    min-height: 24px;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
"""
