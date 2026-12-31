"""GUI application entrypoint."""

from __future__ import annotations

import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from .. import __version__
from ..i18n import init_locale
from ..storage.paths import load_app_settings
from .diagnostics import record_failure
from .icons import asset_path
from .main_window import MainWindow
from .theme import apply_theme


def main() -> None:
    def report(kind, exc, tb):
        record_failure(kind, exc, tb)
        sys.__excepthook__(kind, exc, tb)

    sys.excepthook = report
    app = QApplication(sys.argv)
    app.setApplicationName("music-vault")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(QIcon(asset_path("vault.svg")))
    apply_theme(app)
    init_locale(load_app_settings().language)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
