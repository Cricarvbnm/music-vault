"""Right-pane TrackInspector with sticky footer, multi-select summary, and tabbed editors."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...domain.models import TrackMeta
from ...domain.utils import format_duration
from ...i18n import t
from ...storage.workspace import Workspace
from ..icons import make_icon, make_pixmap
from .cover_card import CoverCard
from .inspector_lyrics import LyricsEditorTab, format_lyric_ts, parse_lyric_ts
from .inspector_panels import FileExportTab, MetadataEditorTab, MultiSelectPanel

__all__ = ["TrackInspector", "format_lyric_ts", "parse_lyric_ts"]


class TrackInspector(QWidget):
    """Coordinator for empty, single-track, and multi-select inspector states."""

    track_saved = Signal(str)
    track_removed = Signal(str)
    export_single_requested = Signal(str, str)  # (track_id, profile_id)
    scrape_metadata_requested = Signal(str)
    scrape_lyrics_requested = Signal(str)
    batch_scrape_requested = Signal(list)
    batch_export_requested = Signal(list)
    batch_remove_requested = Signal(list)
    clear_selection_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("inspectorPane")
        self._workspace: Workspace | None = None
        self._meta: TrackMeta | None = None
        self._pending_cover_bytes: bytes | None = None
        self._cover_cleared: bool = False
        self._dirty: bool = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        # Page 0: Empty placeholder
        self.stack.addWidget(self._build_empty_page())

        # Page 1: Single-track editor (Header + Tabs + Sticky Footer)
        self.stack.addWidget(self._build_single_editor_page())

        # Page 2: Multi-select summary panel
        self.multi_panel = MultiSelectPanel()
        self.multi_panel.batch_scrape_requested.connect(self.batch_scrape_requested.emit)
        self.multi_panel.batch_export_requested.connect(self.batch_export_requested.emit)
        self.multi_panel.batch_remove_requested.connect(self.batch_remove_requested.emit)
        self.multi_panel.clear_selection_requested.connect(self.clear_selection_requested.emit)
        self.stack.addWidget(self.multi_panel)

        # Compatibility aliases for direct widget access in tests/callers
        self.edit_title = self.metadata_tab.edit_title
        self.edit_artists = self.metadata_tab.edit_artists
        self.edit_composers = self.metadata_tab.edit_composers
        self.edit_album = self.metadata_tab.edit_album
        self.edit_album_artists = self.metadata_tab.edit_album_artists
        self.edit_track_num = self.metadata_tab.edit_track_num
        self.edit_track_tot = self.metadata_tab.edit_track_tot
        self.edit_disc_num = self.metadata_tab.edit_disc_num
        self.edit_disc_tot = self.metadata_tab.edit_disc_tot
        self.edit_year = self.metadata_tab.edit_year
        self.edit_genres = self.metadata_tab.edit_genres
        self.edit_comment = self.metadata_tab.edit_comment

        self.lyrics_table = self.lyrics_tab.lyrics_table
        self.lyrics_preview = self.lyrics_tab.lyrics_preview
        self.ruby_col_btn = self.lyrics_tab.ruby_col_btn
        self.lyrics_more_btn = self.lyrics_tab.lyrics_more_btn
        self.ruby_warn_lbl = self.lyrics_tab.ruby_warn_lbl
        self.doc_lang_combo = self.lyrics_tab.doc_lang_combo
        self.trans_lang_combo = self.lyrics_tab.trans_lang_combo
        self.profile_combo = self.file_tab.profile_combo

    def _build_empty_page(self) -> QWidget:
        ph = QWidget()
        ph_l = QVBoxLayout(ph)
        ph_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_l.setSpacing(10)

        ph_icon = QLabel()
        ph_icon.setFixedSize(54, 54)
        ph_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_icon.setStyleSheet("background-color: #212736; border: 1px solid #2d3548; border-radius: 14px;")
        ph_icon.setPixmap(make_pixmap("music_note", color="#687490", size=24))

        ph_title = QLabel(t("inspector.empty_title"))
        ph_title.setStyleSheet("font-size: 14px; font-weight: 600; color: #c7d0e3;")
        ph_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        ph_lbl = QLabel(t("inspector.empty_body"))
        ph_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_lbl.setObjectName("mutedText")

        ph_l.addWidget(ph_icon, alignment=Qt.AlignmentFlag.AlignHCenter)
        ph_l.addWidget(ph_title)
        ph_l.addWidget(ph_lbl)
        return ph

    def _build_single_editor_page(self) -> QWidget:
        editor = QWidget()
        el = QVBoxLayout(editor)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(0)

        el.addWidget(self._build_header())

        self.tabs = QTabWidget()
        self.metadata_tab = MetadataEditorTab()
        self.metadata_tab.modified.connect(self._mark_dirty)

        self.lyrics_tab = LyricsEditorTab()
        self.lyrics_tab.modified.connect(self._mark_dirty)
        self.lyrics_tab.scrape_lyrics_requested.connect(self._on_scrape_lyrics)

        self.file_tab = FileExportTab()
        self.file_tab.open_folder_requested.connect(self._on_open_folder)
        self.file_tab.copy_path_requested.connect(self._on_copy_path)
        self.file_tab.export_requested.connect(self._on_export_single)
        self.file_tab.remove_requested.connect(self._on_remove_record)

        self.tabs.addTab(self.metadata_tab, t("inspector.tab.metadata"))
        self.tabs.addTab(self.lyrics_tab, t("inspector.tab.lyrics"))
        self.tabs.addTab(self.file_tab, t("inspector.tab.file"))
        el.addWidget(self.tabs, 1)

        el.addWidget(self._build_footer())
        return editor

    def _build_header(self) -> QWidget:
        self.hdr_wrap = QWidget()
        hdr = QHBoxLayout(self.hdr_wrap)
        hdr.setContentsMargins(14, 14, 14, 10)
        hdr.setSpacing(12)

        self.cover_card = CoverCard()
        self.cover_card.cover_changed.connect(self._on_cover_changed)
        hdr.addWidget(self.cover_card, alignment=Qt.AlignmentFlag.AlignTop)

        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 2, 0, 0)
        info_col.setSpacing(4)
        self.hdr_title = QLabel("")
        self.hdr_title.setObjectName("inspectorTitle")
        self.hdr_title.setWordWrap(True)
        self.hdr_artist = QLabel("")
        self.hdr_artist.setStyleSheet("color: #a6b1c9; font-size: 13px;")
        self.hdr_artist.setWordWrap(True)

        self.tech_pills_row = QHBoxLayout()
        self.tech_pills_row.setContentsMargins(0, 2, 0, 0)
        self.tech_pills_row.setSpacing(4)
        self.tech_pills_row.addStretch(1)

        hdr_act_row = QHBoxLayout()
        hdr_act_row.setContentsMargins(0, 4, 0, 0)
        self.scrape_btn = QPushButton(t("inspector.scrape"))
        self.scrape_btn.setIcon(make_icon("sparkles", "#93c5fd", 14))
        self.scrape_btn.setFixedHeight(28)
        self.scrape_btn.clicked.connect(self._on_scrape_metadata)
        hdr_act_row.addWidget(self.scrape_btn)
        hdr_act_row.addStretch(1)

        info_col.addWidget(self.hdr_title)
        info_col.addWidget(self.hdr_artist)
        info_col.addLayout(self.tech_pills_row)
        info_col.addStretch(1)
        info_col.addLayout(hdr_act_row)
        hdr.addLayout(info_col, 1)
        return self.hdr_wrap

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer.setObjectName("inspectorFooter")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(14, 10, 14, 10)
        fl.setSpacing(8)

        self.dirty_label = QLabel(t("inspector.saved"))
        self.dirty_label.setObjectName("savedBadge")
        self.revert_btn = QPushButton(t("inspector.revert"))
        self.revert_btn.setIcon(make_icon("rotate_ccw", "#cbd5e1", 13))
        self.revert_btn.setEnabled(False)
        self.revert_btn.clicked.connect(self.revert)

        self.save_btn = QPushButton(t("inspector.save"))
        self.save_btn.setObjectName("primaryBtn")
        self.save_btn.setIcon(make_icon("save", "#ffffff", 13))
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self.save)

        fl.addWidget(self.dirty_label)
        fl.addStretch(1)
        fl.addWidget(self.revert_btn)
        fl.addWidget(self.save_btn)
        return footer

    # ---- Public API ----
    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def current_track_id(self) -> str | None:
        return self._meta.track_id if self._meta else None

    def set_profiles(self, profiles: list[tuple[str, str]]) -> None:
        self.file_tab.set_profiles(profiles)

    def clear(self) -> None:
        self._meta = None
        self._pending_cover_bytes = None
        self._cover_cleared = False
        self.lyrics_tab.clear()
        self.multi_panel.clear()
        self._set_dirty(False)
        self.stack.setCurrentIndex(0)

    def show_multi_selection(self, workspace: Workspace, track_ids: list[str]) -> None:
        """Switch inspector to the multi-select summary panel."""
        self._workspace = workspace
        self._meta = None
        self.lyrics_tab.clear()
        self._set_dirty(False)
        self.multi_panel.show_tracks(workspace, track_ids)
        self.stack.setCurrentIndex(2)

    def confirm_discard_if_dirty(self) -> bool:
        """Return True if it is safe to leave the current track."""
        if not self._dirty:
            return True
        ans = QMessageBox.question(
            self,
            t("inspector.unsaved_title"),
            t("inspector.unsaved_body"),
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if ans == QMessageBox.StandardButton.Save:
            return self.save()
        if ans == QMessageBox.StandardButton.Discard:
            self._set_dirty(False)
            return True
        return False

    def load_track(self, workspace: Workspace, track_id: str) -> None:
        self._workspace = workspace
        self.multi_panel.clear()
        meta = workspace.load_track_meta(track_id)
        lyrics = workspace.load_lyrics(track_id)
        self._meta = meta
        self._pending_cover_bytes = None
        self._cover_cleared = False

        self._update_header(meta)
        self.cover_card.set_cover_bytes(workspace.load_cover_bytes(meta.cover_hash))
        self.metadata_tab.load_meta(meta)
        self.lyrics_tab.load_lyrics(lyrics, duration_ms=meta.source.duration_ms)
        self.file_tab.populate(workspace, meta)
        self._set_dirty(False)

        self.stack.setCurrentIndex(1)
        self.hdr_wrap.updateGeometry()
        self.hdr_wrap.update()

    def revert(self) -> None:
        if self._workspace and self._meta:
            self.load_track(self._workspace, self._meta.track_id)

    def save(self) -> bool:
        if self._workspace is None or self._meta is None:
            return False
        meta = self._meta
        self.metadata_tab.apply_to_meta(meta)

        if self._cover_cleared:
            meta.cover_hash = None
        elif self._pending_cover_bytes is not None:
            meta.cover_hash = self._workspace.store_cover(self._pending_cover_bytes)

        try:
            doc = self.lyrics_tab.collect_lyrics(strict=True)
        except ValueError as exc:
            self.lyrics_tab.ruby_col_btn.setChecked(True)
            QMessageBox.warning(self, t("inspector.ruby_invalid_title"), str(exc))
            return False

        self._workspace.save_track_meta(meta)
        self._workspace.save_lyrics(meta.track_id, doc)
        self.lyrics_tab.set_saved_doc(doc)
        self._pending_cover_bytes = None
        self._cover_cleared = False
        self._update_header(meta)
        self.file_tab.populate(self._workspace, meta)
        self._set_dirty(False)
        self.track_saved.emit(meta.track_id)
        return True

    def _add_lyric_row(self) -> None:
        self.lyrics_tab.add_lyric_row()

    # ---- Internals ----
    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        if dirty:
            self.dirty_label.setText(t("inspector.dirty"))
            self.dirty_label.setObjectName("dirtyBadge")
        else:
            self.dirty_label.setText(t("inspector.saved"))
            self.dirty_label.setObjectName("savedBadge")
        self.dirty_label.style().unpolish(self.dirty_label)
        self.dirty_label.style().polish(self.dirty_label)
        self.revert_btn.setEnabled(dirty)
        self.save_btn.setEnabled(dirty)

    def _mark_dirty(self, *_args: object) -> None:
        self._set_dirty(True)

    def _clear_tech_pills(self) -> None:
        while self.tech_pills_row.count() > 1:
            item = self.tech_pills_row.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _update_header(self, meta: TrackMeta) -> None:
        self.hdr_title.setText(meta.title)
        self.hdr_artist.setText(" / ".join(meta.artists) if meta.artists else t("inspector.unknown_artist"))
        self._clear_tech_pills()
        pills: list[tuple[str, str]] = [
            (meta.source.format.upper(), "techPill"),
            (format_duration(meta.source.duration_ms), "techPill"),
        ]
        if meta.source.sample_rate:
            pills.append((f"{meta.source.sample_rate / 1000:.1f} kHz", "techPill"))
        if meta.source.bitrate:
            pills.append((f"{int(meta.source.bitrate / 1000)} kbps", "techPill"))
        if meta.source.missing:
            pills.append((t("inspector.pill.missing"), "statusErrPill"))
        for idx, (txt, obj_name) in enumerate(pills):
            lbl = QLabel(txt)
            lbl.setObjectName(obj_name)
            self.tech_pills_row.insertWidget(idx, lbl)

    # ---- Events ----
    def _on_cover_changed(self, data: object) -> None:
        if data is None:
            self._pending_cover_bytes = None
            self._cover_cleared = True
            self.cover_card.set_cover_bytes(None)
        elif isinstance(data, (bytes, bytearray)):
            self._pending_cover_bytes = bytes(data)
            self._cover_cleared = False
            self.cover_card.set_cover_bytes(self._pending_cover_bytes)
        self._mark_dirty()

    def _on_open_folder(self) -> None:
        if self._workspace is None or self._meta is None:
            return
        full = self._workspace.resolve_source_file(self._meta)
        if full is not None and full.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(full.parent)))

    def _on_copy_path(self) -> None:
        if self._workspace is None or self._meta is None:
            return
        full = self._workspace.resolve_source_file(self._meta)
        if full is not None:
            QApplication.clipboard().setText(str(full))

    def _on_scrape_metadata(self) -> None:
        if self._meta is not None:
            self.scrape_metadata_requested.emit(self._meta.track_id)

    def _on_scrape_lyrics(self) -> None:
        if self._meta is not None:
            self.scrape_lyrics_requested.emit(self._meta.track_id)

    def _on_export_single(self, profile_id: str) -> None:
        if self._meta is None or not profile_id:
            return
        if not self.confirm_discard_if_dirty():
            return
        self.export_single_requested.emit(self._meta.track_id, profile_id)

    def _on_remove_record(self) -> None:
        if self._workspace is None or self._meta is None:
            return
        ans = QMessageBox.question(
            self,
            t("inspector.remove_title"),
            t("inspector.remove_body", title=self._meta.title),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        tid = self._meta.track_id
        self._workspace.delete_track_record(tid)
        self.clear()
        self.track_removed.emit(tid)
