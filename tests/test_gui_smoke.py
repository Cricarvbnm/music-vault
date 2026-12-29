"""Offscreen PySide6 GUI smoke tests."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from music_vault.core.library import MusicLibrary
from music_vault.gui.main_window import MainWindow
from music_vault.gui.settings_dialog import SettingsDialog


def test_gui_main_window_and_settings_smoke(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    lib = MusicLibrary.init(tmp_path / "vault")

    win = MainWindow(initial_library=lib.root)
    assert win.library is not None
    assert win.track_table.rowCount() == 0
    assert [win.col_filter.itemText(i) for i in range(win.col_filter.count())] == ["all", "default"]

    dlg = SettingsDialog(lib, parent=win)
    assert dlg.tabs.count() == 4
    dlg.close()
    win.close()
    app.processEvents()
