"""Offscreen PySide6 smoke tests for the modern 3-pane UI."""

import os
import subprocess
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from music_vault.audio.ffmpeg_tools import resolve_ffmpeg
from music_vault.sources.registry import SourceRegistry
from music_vault.storage.scanner import scan_source
from music_vault.ui.dialogs.batch_scrape_dialog import BatchScrapeDialog
from music_vault.ui.dialogs.export_dialog import ExportProfilesDialog
from music_vault.ui.dialogs.scrape_dialog import ScrapeDialog
from music_vault.ui.dialogs.settings_dialog import SettingsDialog
from music_vault.ui.dialogs.source_manager_dialog import SourceManagerDialog
from music_vault.ui.main_window import MainWindow


def test_ui_empty_scan_edit_and_dialogs(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    ws_dir = tmp_path / "ws"
    win = MainWindow(initial_workspace=ws_dir)

    # Empty state shows onboarding page
    assert win.track_list.stack.currentIndex() == 0

    # Add source & scan a synthetic MP3
    src_dir = tmp_path / "music"
    src_dir.mkdir()
    subprocess.run(
        [
            resolve_ffmpeg(),
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.0",
            "-ar",
            "44100",
            str(src_dir / "Track A - Artist A.mp3"),
        ],
        check=True,
        capture_output=True,
    )
    src = win.workspace.add_source("Demo Source", src_dir)
    scan_source(win.workspace, src.id)
    win._sync_and_refresh()

    # Now track table page is active and sidebar renders inline source row widgets
    assert win.track_list.stack.currentIndex() == 1
    assert win.track_list.table.rowCount() == 1
    assert not hasattr(win, "scan_sel_btn")
    assert not hasattr(win, "rm_src_btn")
    assert win.source_list.count() == 1
    assert win.source_list.itemWidget(win.source_list.item(0)) is not None

    # Select track, verify dirty tracking and save
    tid = win.workspace.list_track_ids()[0]
    win.inspector.load_track(win.workspace, tid)
    assert not win.inspector.is_dirty
    win.inspector.edit_album.setText("New Album")
    assert win.inspector.is_dirty
    assert win.inspector.save() is True
    assert not win.inspector.is_dirty
    assert win.workspace.load_track_meta(tid).album == "New Album"

    # Dialog smoke tests
    exp_dlg = ExportProfilesDialog(win.workspace, parent=win)
    assert "MyMusic" in exp_dlg.preview_lbl.text()
    exp_dlg.close()

    set_dlg = SettingsDialog(win.workspace, win.app_settings, parent=win)
    set_dlg.proxy_edit.setText("http://127.0.0.1:7890")
    set_dlg.close()

    # Phase 2 dialog smoke tests
    reg = SourceRegistry(sources_dir=tmp_path / "sources", secrets_path=tmp_path / "secrets.json")
    mgr_dlg = SourceManagerDialog(reg, win.app_settings, parent=win)
    assert mgr_dlg.source_list.count() >= 3
    mgr_dlg.close()

    scrape_dlg = ScrapeDialog(win.workspace, reg, tid, win.app_settings, initial_tab="metadata", parent=win)
    assert scrape_dlg.meta_log_btn is not None
    assert scrape_dlg.meta_log_view is not None
    assert scrape_dlg.lyr_log_btn is not None
    assert scrape_dlg.lyr_log_view is not None
    assert scrape_dlg.meta_title_edit.text() != ""
    assert scrape_dlg.meta_artist_edit.text() == ""
    assert scrape_dlg.meta_album_edit.text() == ""
    assert scrape_dlg.lyr_title_edit.text() != ""
    assert scrape_dlg.lyr_artist_edit.text() == ""
    assert scrape_dlg.lyr_album_edit.text() == ""
    scrape_dlg.close()

    batch_dlg = BatchScrapeDialog(win.workspace, reg, [tid], win.app_settings, parent=win)
    assert batch_dlg.log_btn is not None
    assert batch_dlg.log_view is not None
    batch_dlg.close()

    win.close()
    app.processEvents()
