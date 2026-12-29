"""GUI application entrypoint."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .main_window import MainWindow
from .theme import APP_QSS


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("music-vault")
    app.setStyleSheet(APP_QSS)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
