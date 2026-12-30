"""Offscreen PySide6 smoke tests for the redesigned 3-pane UI."""

import os
import subprocess
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtGui import QColor, QImage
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
from music_vault.ui.theme import apply_theme
from music_vault.ui.widgets.cover_card import CoverCard
from music_vault.ui.widgets.inspector import format_lyric_ts, parse_lyric_ts


def _make_audio(path: Path, freq: int = 440) -> None:
    subprocess.run(
        [
            resolve_ffmpeg(),
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:duration=1.0",
            "-ar",
            "44100",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def test_lyric_timestamp_helpers():
    assert format_lyric_ts(0) == "00:00.00"
    assert format_lyric_ts(12_450) == "00:12.45"
    assert format_lyric_ts(125_990) == "02:05.99"
    assert parse_lyric_ts("00:12.45") == 12_450
    assert parse_lyric_ts("[01:02.345]") == 62_345
    assert parse_lyric_ts("12400") == 12_400
    assert parse_lyric_ts("bad") == 0


def test_cover_card_state():
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    card = CoverCard()
    assert not card.has_cover
    assert not card.clear_btn.isEnabled()

    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(QColor("#3b82f6"))
    from PySide6.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    card.set_cover_bytes(bytes(buf.data()))
    assert card.has_cover
    assert card.clear_btn.isEnabled()

    card.set_cover_bytes(None)
    assert not card.has_cover
    assert not card.clear_btn.isEnabled()
    card.close()


def test_ui_empty_scan_edit_and_dialogs(tmp_path: Path, monkeypatch):
    for key in ("APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME", "XDG_DATA_HOME", "HOME"):
        monkeypatch.setenv(key, str(tmp_path / "profile"))
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    ws_dir = tmp_path / "ws"
    win = MainWindow(initial_workspace=ws_dir)

    # Empty state shows onboarding page
    assert win.track_list.stack.currentIndex() == 0
    assert not win.export_btn.isEnabled()
    assert not win.batch_scrape_btn.isEnabled()

    # Add source & scan two synthetic MP3s
    src_dir = tmp_path / "music"
    src_dir.mkdir()
    _make_audio(src_dir / "Track A - Artist A.mp3", freq=440)
    _make_audio(src_dir / "Track B - Artist B.mp3", freq=523)
    src = win.workspace.add_source("Demo Source", src_dir)
    scan_source(win.workspace, src.id)
    win._sync_and_refresh()

    # Now track table page is active and sidebar renders inline source row widgets
    assert win.track_list.stack.currentIndex() == 1
    assert win.track_list.table.rowCount() == 2
    assert win.export_btn.isEnabled()
    assert win.batch_scrape_btn.isEnabled()
    assert not hasattr(win, "scan_sel_btn")
    assert not hasattr(win, "rm_src_btn")
    assert win.source_list.count() == 1
    assert win.source_list.itemWidget(win.source_list.item(0)) is not None

    # Select track, verify dirty tracking, save button gating, and save
    tid = win.workspace.list_track_ids()[0]
    win.inspector.load_track(win.workspace, tid)
    assert win.inspector.stack.currentIndex() == 1
    assert not win.inspector.is_dirty
    assert not win.inspector.save_btn.isEnabled()
    win.inspector.edit_album.setText("New Album")
    assert win.inspector.is_dirty
    assert win.inspector.save_btn.isEnabled()
    assert win.inspector.save() is True
    assert not win.inspector.is_dirty
    assert not win.inspector.save_btn.isEnabled()
    assert win.workspace.load_track_meta(tid).album == "New Album"

    # Switching translation language preserves unsaved lyric edits
    win.inspector._add_lyric_row()
    win.inspector.lyrics_table.item(0, 0).setText("00:05.00")
    win.inspector.lyrics_table.item(0, 1).setText("Hello world")
    win.inspector.lyrics_table.item(0, 2).setText("你好世界")
    win.inspector.trans_lang_combo.setCurrentText("en")
    win.inspector.trans_lang_combo.setCurrentText("zh")
    assert win.inspector.lyrics_table.rowCount() == 1
    assert win.inspector.lyrics_table.item(0, 1).text() == "Hello world"
    assert win.inspector.lyrics_table.item(0, 2).text() == "你好世界"
    win.inspector.revert()

    # Verify column sorting works across all columns without recursion errors
    for col in range(win.track_list.table.columnCount()):
        win.track_list.table.sortItems(col, Qt.SortOrder.AscendingOrder)
        win.track_list.table.sortItems(col, Qt.SortOrder.DescendingOrder)
    assert len(win.track_list.visible_track_ids()) == 2

    # Multi-select switches inspector to summary panel (page 2), single-select returns to page 1
    sel_model = win.track_list.table.selectionModel()
    model = win.track_list.table.model()
    win.track_list.table.clearSelection()
    for r in (0, 1):
        sel_model.select(
            model.index(r, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )
    app.processEvents()
    assert win.inspector.stack.currentIndex() == 2
    win.track_list.table.selectRow(0)
    app.processEvents()
    assert win.inspector.stack.currentIndex() == 1

    # ExportProfilesDialog readable labels, conditional disabling & inline warnings
    exp_dlg = ExportProfilesDialog(win.workspace, parent=win)
    assert "MyMusic" in exp_dlg.preview_lbl.text()
    assert exp_dlg.behavior_lbl.text() != ""

    # ReplayGain at -18 LUFS: no warning, bake-only controls disabled
    idx_rg_loud = exp_dlg.loud_combo.findData("replaygain")
    exp_dlg.loud_combo.setCurrentIndex(idx_rg_loud)
    exp_dlg.lufs_spin.setValue(-18.0)
    assert not exp_dlg.bake_mode_combo.isEnabled()
    assert not exp_dlg.tp_spin.isEnabled()
    assert exp_dlg.loud_warn_lbl.text() == ""

    # Changing ReplayGain target to -14 LUFS shows inline warning (no modal dialog)
    exp_dlg.lufs_spin.setValue(-14.0)
    assert "-18 LUFS" in exp_dlg.loud_warn_lbl.text()

    # Bake mode enables bake_mode_combo, tp_spin, and sr_combo even with original format
    idx_orig = exp_dlg.fmt_combo.findData("original")
    exp_dlg.fmt_combo.setCurrentIndex(idx_orig)
    idx_bake = exp_dlg.loud_combo.findData("bake")
    exp_dlg.loud_combo.setCurrentIndex(idx_bake)
    assert exp_dlg.bake_mode_combo.isEnabled()
    assert exp_dlg.tp_spin.isEnabled()
    assert exp_dlg.sr_combo.isEnabled()

    # Original + none disables loudness and sample rate controls
    idx_none_loud = exp_dlg.loud_combo.findData("none")
    exp_dlg.loud_combo.setCurrentIndex(idx_none_loud)
    assert not exp_dlg.lufs_spin.isEnabled()
    assert not exp_dlg.tp_spin.isEnabled()
    assert not exp_dlg.bake_mode_combo.isEnabled()
    assert not exp_dlg.sr_combo.isEnabled()

    idx_none_lyr = exp_dlg.lyr_mode_combo.findData("none")
    exp_dlg.lyr_mode_combo.setCurrentIndex(idx_none_lyr)
    assert not exp_dlg.lyr_ruby_mode_combo.isEnabled()
    assert not exp_dlg.lyr_trans_chk.isEnabled()
    assert not exp_dlg.lyr_lang_edit.isEnabled()
    assert not exp_dlg.lyr_layout_combo.isEnabled()

    idx_both_lyr = exp_dlg.lyr_mode_combo.findData("both")
    exp_dlg.lyr_mode_combo.setCurrentIndex(idx_both_lyr)
    exp_dlg.lyr_ruby_mode_combo.setCurrentIndex(exp_dlg.lyr_ruby_mode_combo.findData("inline"))
    assert exp_dlg.lyr_ruby_tpl_combo.isEnabled()
    exp_dlg.lyr_ruby_tpl_combo.setCurrentText("{base}[{reading}]")
    assert "春[はる]の風[かぜ]が吹[ふ]く" in exp_dlg.lyr_preview_lbl.text()

    exp_dlg.lyr_format_combo.setCurrentIndex(exp_dlg.lyr_format_combo.findData("elrc"))
    assert "<00:12.340>" in exp_dlg.lyr_preview_lbl.text()
    exp_dlg.lyr_format_combo.setCurrentIndex(exp_dlg.lyr_format_combo.findData("ttml"))
    assert exp_dlg.lyr_preview_lbl.textFormat() == Qt.TextFormat.PlainText
    assert 'tts:ruby="text">はる</span>' in exp_dlg.lyr_preview_lbl.text()
    assert not exp_dlg.lyr_ruby_tpl_combo.isEnabled()
    exp_dlg.close()

    # Ruby column round-trip regression: editing unrelated metadata preserves ruby,
    # editing ruby persists, and mismatched ruby blocks save().
    from PySide6.QtWidgets import QMessageBox

    from music_vault.domain.models import LyricLine, LyricsDocument

    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, title, text: warnings.append(f"{title}: {text}"))
    win.workspace.save_lyrics(
        tid,
        LyricsDocument(
            lang="ja",
            lines=[
                LyricLine(
                    start_ms=1000,
                    end_ms=4000,
                    text="春の風",
                    ruby="{春|はる}の{風|かぜ}",
                    translations={"zh": "春风", "en": "Spring breeze"},
                )
            ],
        ),
    )
    win.inspector.load_track(win.workspace, tid)
    assert win.inspector.ruby_col_btn.isChecked()
    assert not win.inspector.lyrics_table.isColumnHidden(3)
    assert win.inspector.lyrics_table.item(0, 3).text() == "{春|はる}の{風|かぜ}"
    assert "春(はる)の風(かぜ)" in win.inspector.lyrics_preview.toPlainText()

    # Toolbar ordering: 注音 button must appear before '...' overflow button
    lyr_tab = win.inspector.tabs.widget(1)
    bar_layout = lyr_tab.layout().itemAt(0).layout()
    ruby_pos = bar_layout.indexOf(win.inspector.ruby_col_btn)
    more_pos = bar_layout.indexOf(win.inspector.lyrics_more_btn)
    assert 0 <= ruby_pos < more_pos

    win.inspector.edit_year.setText("2014")
    assert win.inspector.save() is True
    saved_doc = win.workspace.load_lyrics(tid)
    assert saved_doc.lines[0].ruby == "{春|はる}の{風|かぜ}"
    assert saved_doc.lines[0].end_ms == 4000
    assert saved_doc.lines[0].translations["en"] == "Spring breeze"

    win.inspector.lyrics_table.item(0, 3).setText("{春|はる}の{風|かぜ}")
    assert win.inspector.save() is True
    assert win.workspace.load_lyrics(tid).lines[0].ruby == "{春|はる}の{風|かぜ}"

    win.inspector.lyrics_table.item(0, 3).setText("{秋|あき}の{風|かぜ}")
    assert not win.inspector.ruby_warn_lbl.isHidden()
    assert win.inspector.save() is False
    assert warnings and "注音" in warnings[-1]

    # doc.lang editing saves to LyricsDocument.lang
    win.inspector.lyrics_table.item(0, 3).setText("{春|はる}の{風|かぜ}")
    win.inspector.doc_lang_combo.setCurrentText("en")
    assert win.inspector.save() is True
    assert win.workspace.load_lyrics(tid).lang == "en"

    # Prefill empty ruby cells on toggle without marking dirty; unchanged text saves back as None
    win.workspace.save_lyrics(
        tid,
        LyricsDocument(lines=[LyricLine(start_ms=1000, text="夏の海")]),
    )
    win.inspector.load_track(win.workspace, tid)
    assert not win.inspector.ruby_col_btn.isChecked()
    assert not win.inspector.is_dirty
    win.inspector.ruby_col_btn.setChecked(True)
    assert win.inspector.lyrics_table.item(0, 3).text() == "夏の海"
    assert not win.inspector.is_dirty
    win.inspector.edit_year.setText("2020")
    assert win.inspector.save() is True
    assert win.workspace.load_lyrics(tid).lines[0].ruby is None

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
    assert scrape_dlg.meta_artist_edit.text() != ""
    assert scrape_dlg.meta_album_edit.text() == ""
    assert scrape_dlg.lyr_title_edit.text() != ""
    assert scrape_dlg.lyr_artist_edit.text() != ""
    assert scrape_dlg.lyr_album_edit.text() == ""
    scrape_dlg.close()

    batch_dlg = BatchScrapeDialog(win.workspace, reg, [tid], win.app_settings, parent=win)
    assert batch_dlg.log_btn is not None
    assert batch_dlg.log_view is not None
    batch_dlg.close()

    win.close()
    app.processEvents()
