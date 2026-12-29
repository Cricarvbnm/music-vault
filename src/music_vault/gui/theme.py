"""Clean modern dark stylesheet with CJK-friendly font stack."""

APP_QSS = """
QWidget {
    background-color: #181a20;
    color: #e6e8ef;
    font-family: "Segoe UI", "Microsoft YaHei UI", "Yu Gothic UI", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}

QMainWindow::separator {
    background: #2b2f3a;
    width: 1px;
    height: 1px;
}

QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #222631;
    border: 1px solid #323848;
    border-radius: 6px;
    padding: 5px 8px;
    color: #e6e8ef;
    selection-background-color: #3b6ea5;
}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {
    border-color: #5b8def;
}

QPushButton {
    background-color: #2a303e;
    border: 1px solid #3a4254;
    border-radius: 6px;
    padding: 6px 12px;
    color: #e6e8ef;
}

QPushButton:hover {
    background-color: #353d4f;
    border-color: #5b8def;
}

QPushButton:pressed {
    background-color: #202530;
}

QPushButton#primaryBtn {
    background-color: #3563c9;
    border-color: #4d7ae0;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#primaryBtn:hover {
    background-color: #4272dc;
}

QTableWidget, QListWidget {
    background-color: #1e212a;
    alternate-background-color: #222631;
    border: 1px solid #2e3443;
    border-radius: 6px;
    gridline-color: #2a2f3d;
    selection-background-color: #2f4d86;
    selection-color: #ffffff;
}

QHeaderView::section {
    background-color: #252a36;
    color: #aeb6c7;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #323848;
    border-right: 1px solid #2a2f3d;
    font-weight: 600;
}

QTabWidget::pane {
    border: 1px solid #2e3443;
    border-radius: 6px;
    background-color: #1e212a;
    top: -1px;
}

QTabBar::tab {
    background-color: #181a20;
    color: #9aa3b5;
    padding: 7px 14px;
    border: 1px solid transparent;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}

QTabBar::tab:selected {
    background-color: #1e212a;
    color: #ffffff;
    border-color: #2e3443;
}

QGroupBox {
    border: 1px solid #2e3443;
    border-radius: 6px;
    margin-top: 10px;
    padding-top: 10px;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
    color: #aeb6c7;
}

QStatusBar {
    background-color: #14161b;
    color: #9aa3b5;
    border-top: 1px solid #262a35;
}

QCheckBox {
    spacing: 6px;
}

QScrollBar:vertical {
    background: #181a20;
    width: 10px;
}

QScrollBar::handle:vertical {
    background: #353c4d;
    border-radius: 5px;
    min-height: 24px;
}
"""
