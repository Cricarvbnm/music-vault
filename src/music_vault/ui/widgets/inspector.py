"""Right-pane TrackInspector with dirty tracking, cover card, metadata, multi-language lyrics, and file info."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...audio.lyrics import compile_lrc, parse_lrc, read_text_with_fallback
from ...domain.models import LyricLine, LyricsDocument, TrackMeta
from ...domain.utils import format_duration, split_multi_value
from ...storage.workspace import Workspace
from .cover_card import CoverCard


class TrackInspector(QWidget):
    track_saved = Signal(str)
    track_removed = Signal(str)
    export_single_requested = Signal(str, str)  # (track_id, profile_id)
    scrape_metadata_requested = Signal(str)
    scrape_lyrics_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("inspectorPane")
        self._workspace: Workspace | None = None
        self._meta: TrackMeta | None = None
        self._lyrics: LyricsDocument | None = None
        self._pending_cover_bytes: bytes | None = None
        self._cover_cleared: bool = False
        self._loading: bool = False
        self._dirty: bool = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        # Page 0: Placeholder
        ph = QWidget()
        ph_l = QVBoxLayout(ph)
        ph_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl = QLabel("选择左侧曲目\n查看或编辑元数据、歌词与导出信息")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setObjectName("mutedText")
        ph_l.addWidget(lbl)
        self.stack.addWidget(ph)

        # Page 1: Active editor
        editor = QWidget()
        el = QVBoxLayout(editor)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(10)

        # Header
        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        self.cover_card = CoverCard()
        self.cover_card.cover_changed.connect(self._on_cover_changed)
        hdr.addWidget(self.cover_card)

        info_col = QVBoxLayout()
        info_col.setSpacing(4)
        self.hdr_title = QLabel("")
        self.hdr_title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f3f5fa;")
        self.hdr_title.setWordWrap(True)
        self.hdr_artist = QLabel("")
        self.hdr_artist.setStyleSheet("color: #aeb7cb; font-size: 13px;")
        self.hdr_artist.setWordWrap(True)
        self.hdr_tech = QLabel("")
        self.hdr_tech.setObjectName("mutedText")
        info_col.addWidget(self.hdr_title)
        info_col.addWidget(self.hdr_artist)
        info_col.addWidget(self.hdr_tech)
        info_col.addStretch(1)

        act_row = QHBoxLayout()
        self.dirty_label = QLabel("● 未保存")
        self.dirty_label.setObjectName("dirtyBadge")
        self.dirty_label.setVisible(False)
        self.scrape_btn = QPushButton("在线刮削")
        self.scrape_btn.clicked.connect(self._on_scrape_metadata)
        self.revert_btn = QPushButton("还原")
        self.revert_btn.clicked.connect(self.revert)
        self.save_btn = QPushButton("保存修改")
        self.save_btn.setObjectName("primaryBtn")
        self.save_btn.clicked.connect(self.save)
        act_row.addWidget(self.dirty_label)
        act_row.addStretch(1)
        act_row.addWidget(self.scrape_btn)
        act_row.addWidget(self.revert_btn)
        act_row.addWidget(self.save_btn)
        info_col.addLayout(act_row)
        hdr.addLayout(info_col, 1)
        el.addLayout(hdr)

        # Tabs
        self.tabs = QTabWidget()
        self._build_metadata_tab()
        self._build_lyrics_tab()
        self._build_file_tab()
        el.addWidget(self.tabs, 1)
        self.stack.addWidget(editor)

    def _build_metadata_tab(self) -> None:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(12, 12, 12, 12)
        form.setSpacing(8)

        self.edit_title = QLineEdit()
        self.edit_artists = QLineEdit()
        self.edit_artists.setPlaceholderText("多位艺术家用 ; 分隔")
        self.edit_composers = QLineEdit()
        self.edit_composers.setPlaceholderText("多位作曲用 ; 分隔")
        self.edit_album = QLineEdit()
        self.edit_album_artists = QLineEdit()
        self.edit_album_artists.setPlaceholderText("多位专辑艺术家用 ; 分隔")

        num_row = QHBoxLayout()
        self.edit_track_num = self._opt_spin(999)
        self.edit_track_tot = self._opt_spin(999)
        self.edit_disc_num = self._opt_spin(99)
        self.edit_disc_tot = self._opt_spin(99)
        num_row.addWidget(QLabel("曲目:"))
        num_row.addWidget(self.edit_track_num)
        num_row.addWidget(QLabel("/"))
        num_row.addWidget(self.edit_track_tot)
        num_row.addSpacing(12)
        num_row.addWidget(QLabel("碟号:"))
        num_row.addWidget(self.edit_disc_num)
        num_row.addWidget(QLabel("/"))
        num_row.addWidget(self.edit_disc_tot)

        self.edit_year = QLineEdit()
        self.edit_year.setPlaceholderText("例如 2024")
        self.edit_genres = QLineEdit()
        self.edit_genres.setPlaceholderText("多个流派用 ; 分隔")
        self.edit_comment = QPlainTextEdit()
        self.edit_comment.setMaximumHeight(90)

        for widget in (
            self.edit_title,
            self.edit_artists,
            self.edit_composers,
            self.edit_album,
            self.edit_album_artists,
            self.edit_year,
            self.edit_genres,
        ):
            widget.textChanged.connect(self._mark_dirty)
        for sp in (self.edit_track_num, self.edit_track_tot, self.edit_disc_num, self.edit_disc_tot):
            sp.valueChanged.connect(self._mark_dirty)
        self.edit_comment.textChanged.connect(self._mark_dirty)

        form.addRow("标题", self.edit_title)
        form.addRow("艺术家", self.edit_artists)
        form.addRow("作曲", self.edit_composers)
        form.addRow("专辑", self.edit_album)
        form.addRow("专辑艺术家", self.edit_album_artists)
        form.addRow("序号", num_row)
        form.addRow("年份", self.edit_year)
        form.addRow("流派", self.edit_genres)
        form.addRow("备注", self.edit_comment)
        self.tabs.addTab(w, "元数据")

    @staticmethod
    def _opt_spin(max_val: int) -> QSpinBox:
        sp = QSpinBox()
        sp.setRange(0, max_val)
        sp.setSpecialValueText("—")
        sp.setMinimumWidth(58)
        return sp

    def _build_lyrics_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        bar = QHBoxLayout()
        import_btn = QPushButton("导入 .lrc / 文本")
        import_btn.clicked.connect(self._on_import_lyrics_file)
        bar.addWidget(import_btn)
        search_lyr_btn = QPushButton("在线搜索歌词")
        search_lyr_btn.clicked.connect(self._on_scrape_lyrics)
        bar.addWidget(search_lyr_btn)
        bar.addWidget(QLabel("译文语言:"))
        self.trans_lang_combo = QComboBox()
        self.trans_lang_combo.setEditable(True)
        self.trans_lang_combo.addItems(["zh", "en", "ja", "ko", "trans"])
        self.trans_lang_combo.setCurrentText("zh")
        self.trans_lang_combo.currentTextChanged.connect(self._on_trans_lang_changed)
        self.trans_lang_combo.setFixedWidth(82)
        bar.addWidget(self.trans_lang_combo)
        bar.addStretch(1)
        add_btn = QPushButton("+ 行")
        add_btn.clicked.connect(self._add_lyric_row)
        del_btn = QPushButton("删除行")
        del_btn.clicked.connect(self._delete_lyric_row)
        bar.addWidget(add_btn)
        bar.addWidget(del_btn)
        layout.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.lyrics_table = QTableWidget(0, 3)
        self.lyrics_table.setHorizontalHeaderLabels(["时间 (ms)", "原文", "译文"])
        self.lyrics_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.lyrics_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.lyrics_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.lyrics_table.verticalHeader().setVisible(False)
        self.lyrics_table.cellChanged.connect(self._on_lyrics_cell_changed)
        splitter.addWidget(self.lyrics_table)

        self.lyrics_preview = QPlainTextEdit()
        self.lyrics_preview.setReadOnly(True)
        self.lyrics_preview.setPlaceholderText("同步 LRC 导出预览...")
        splitter.addWidget(self.lyrics_preview)
        splitter.setSizes([320, 140])
        layout.addWidget(splitter, 1)
        self.tabs.addTab(w, "歌词与翻译")

    def _build_file_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.file_info_edit = QPlainTextEdit()
        self.file_info_edit.setReadOnly(True)
        layout.addWidget(self.file_info_edit, 1)

        exp_row = QHBoxLayout()
        exp_row.addWidget(QLabel("导出配置:"))
        self.profile_combo = QComboBox()
        exp_row.addWidget(self.profile_combo, 1)
        exp_btn = QPushButton("导出此曲目")
        exp_btn.setObjectName("primaryBtn")
        exp_btn.clicked.connect(self._on_export_single)
        exp_row.addWidget(exp_btn)
        layout.addLayout(exp_row)

        rm_btn = QPushButton("从工作库移除记录（不删除原文件）")
        rm_btn.setObjectName("dangerBtn")
        rm_btn.clicked.connect(self._on_remove_record)
        layout.addWidget(rm_btn)
        self.tabs.addTab(w, "文件与导出")

    # ---- Public API ----
    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def current_track_id(self) -> str | None:
        return self._meta.track_id if self._meta else None

    def set_profiles(self, profiles: list[tuple[str, str]]) -> None:
        prev = self.profile_combo.currentData()
        self.profile_combo.clear()
        for pid, pname in profiles:
            self.profile_combo.addItem(pname, pid)
        if prev:
            idx = self.profile_combo.findData(prev)
            if idx >= 0:
                self.profile_combo.setCurrentIndex(idx)

    def clear(self) -> None:
        self._meta = None
        self._lyrics = None
        self._pending_cover_bytes = None
        self._cover_cleared = False
        self._set_dirty(False)
        self.stack.setCurrentIndex(0)

    def confirm_discard_if_dirty(self) -> bool:
        """Return True if it is safe to leave the current track."""
        if not self._dirty:
            return True
        ans = QMessageBox.question(
            self,
            "未保存的修改",
            "当前曲目有未保存的修改，是否放弃修改并继续？",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel,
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
        self._meta = workspace.load_track_meta(track_id)
        self._lyrics = workspace.load_lyrics(track_id)
        self._pending_cover_bytes = None
        self._cover_cleared = False
        self._populate_all()
        self.stack.setCurrentIndex(1)

    def revert(self) -> None:
        if self._workspace and self._meta:
            self.load_track(self._workspace, self._meta.track_id)

    def save(self) -> bool:
        if self._workspace is None or self._meta is None:
            return False
        meta = self._meta
        meta.title = self.edit_title.text().strip() or meta.title
        meta.artists = split_multi_value(self.edit_artists.text())
        meta.composers = split_multi_value(self.edit_composers.text())
        meta.album = self.edit_album.text().strip()
        meta.album_artists = split_multi_value(self.edit_album_artists.text())
        meta.track_number = self.edit_track_num.value() or None
        meta.track_total = self.edit_track_tot.value() or None
        meta.disc_number = self.edit_disc_num.value() or None
        meta.disc_total = self.edit_disc_tot.value() or None
        meta.year = self.edit_year.text().strip()[:4]
        meta.genres = split_multi_value(self.edit_genres.text())
        meta.comment = self.edit_comment.toPlainText().strip()

        if self._cover_cleared:
            meta.cover_hash = None
        elif self._pending_cover_bytes is not None:
            meta.cover_hash = self._workspace.store_cover(self._pending_cover_bytes)

        self._workspace.save_track_meta(meta)
        doc = self._collect_lyrics_doc()
        self._workspace.save_lyrics(meta.track_id, doc)
        self._lyrics = doc
        self._pending_cover_bytes = None
        self._cover_cleared = False
        self._update_header(meta)
        self._set_dirty(False)
        self.track_saved.emit(meta.track_id)
        return True

    # ---- Internals ----
    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        self.dirty_label.setVisible(dirty)
        self.revert_btn.setEnabled(dirty)

    def _mark_dirty(self, *_args: object) -> None:
        if not self._loading:
            self._set_dirty(True)

    def _update_header(self, meta: TrackMeta) -> None:
        self.hdr_title.setText(meta.title)
        self.hdr_artist.setText(" / ".join(meta.artists) if meta.artists else "未知艺术家")
        parts = [meta.source.format.upper(), format_duration(meta.source.duration_ms)]
        if meta.source.sample_rate:
            parts.append(f"{meta.source.sample_rate / 1000:.1f} kHz")
        if meta.source.bitrate:
            parts.append(f"{int(meta.source.bitrate / 1000)} kbps")
        if meta.source.missing:
            parts.append("原件缺失")
        self.hdr_tech.setText(" · ".join(parts))

    def _populate_all(self) -> None:
        assert self._workspace is not None and self._meta is not None and self._lyrics is not None
        meta = self._meta
        self._loading = True
        try:
            self._update_header(meta)
            self.cover_card.set_cover_bytes(self._workspace.load_cover_bytes(meta.cover_hash))
            self.edit_title.setText(meta.title)
            self.edit_artists.setText("; ".join(meta.artists))
            self.edit_composers.setText("; ".join(meta.composers))
            self.edit_album.setText(meta.album)
            self.edit_album_artists.setText("; ".join(meta.album_artists))
            self.edit_track_num.setValue(meta.track_number or 0)
            self.edit_track_tot.setValue(meta.track_total or 0)
            self.edit_disc_num.setValue(meta.disc_number or 0)
            self.edit_disc_tot.setValue(meta.disc_total or 0)
            self.edit_year.setText(meta.year)
            self.edit_genres.setText("; ".join(meta.genres))
            self.edit_comment.setPlainText(meta.comment)

            # Pick first existing translation language if present
            existing_langs = []
            for ln in self._lyrics.lines:
                for k in ln.translations.keys():
                    if k not in existing_langs:
                        existing_langs.append(k)
            if existing_langs:
                lang = existing_langs[0]
                if self.trans_lang_combo.findText(lang) < 0:
                    self.trans_lang_combo.addItem(lang)
                self.trans_lang_combo.setCurrentText(lang)

            self._populate_lyrics_table(self._lyrics)
            self._populate_file_info(meta)
        finally:
            self._loading = False
        self._set_dirty(False)

    def _populate_lyrics_table(self, doc: LyricsDocument) -> None:
        lang = self.trans_lang_combo.currentText().strip() or "trans"
        self.lyrics_table.blockSignals(True)
        self.lyrics_table.setRowCount(0)
        for line in doc.lines:
            r = self.lyrics_table.rowCount()
            self.lyrics_table.insertRow(r)
            self.lyrics_table.setItem(r, 0, QTableWidgetItem(str(line.start_ms)))
            self.lyrics_table.setItem(r, 1, QTableWidgetItem(line.text))
            self.lyrics_table.setItem(r, 2, QTableWidgetItem(line.translations.get(lang, "")))
        self.lyrics_table.blockSignals(False)
        self._refresh_lyrics_preview()

    def _collect_lyrics_doc(self) -> LyricsDocument:
        lang = self.trans_lang_combo.currentText().strip() or "trans"
        prev_origin = self._lyrics.origin if self._lyrics else ""
        lines: list[LyricLine] = []
        for r in range(self.lyrics_table.rowCount()):
            ts_item = self.lyrics_table.item(r, 0)
            txt_item = self.lyrics_table.item(r, 1)
            tr_item = self.lyrics_table.item(r, 2)
            txt = (txt_item.text() if txt_item else "").strip()
            if not txt:
                continue
            try:
                ts = max(0, int((ts_item.text() if ts_item else "0").strip()))
            except ValueError:
                ts = 0
            existing_trans: dict[str, str] = {}
            if self._lyrics and r < len(self._lyrics.lines):
                existing_trans = dict(self._lyrics.lines[r].translations)
            tr = (tr_item.text() if tr_item else "").strip()
            if tr:
                existing_trans[lang] = tr
            else:
                existing_trans.pop(lang, None)
            lines.append(LyricLine(start_ms=ts, text=txt, translations=existing_trans))
        lines.sort(key=lambda x: x.start_ms)
        return LyricsDocument(origin=prev_origin, lines=lines)

    def _refresh_lyrics_preview(self) -> None:
        lang = self.trans_lang_combo.currentText().strip() or "trans"
        doc = self._collect_lyrics_doc()
        self.lyrics_preview.setPlainText(compile_lrc(doc, template="bilingual_same_ts", trans_lang=lang))

    def _populate_file_info(self, meta: TrackMeta) -> None:
        assert self._workspace is not None
        src = self._workspace.get_source(meta.source.source_id)
        full = self._workspace.resolve_source_file(meta)
        lines = [
            f"Track ID: {meta.track_id}",
            f"歌曲源: {src.name if src else meta.source.source_id}",
            f"相对路径: {meta.source.rel_path}",
            f"完整路径: {full if full else '源已移除'}",
            f"原件状态: {'原件缺失（元数据已保留）' if meta.source.missing else '正常（只读）'}",
            f"文件大小: {meta.source.size_bytes:,} bytes",
            f"Fast SHA-256: {meta.source.fast_sha256}",
        ]
        if meta.loudness:
            lines.extend(
                [
                    "",
                    f"响度测量: {meta.loudness.integrated_lufs:.2f} LUFS (真峰值 {meta.loudness.true_peak_dbfs:.2f} dBFS)",
                    f"ReplayGain 2.0: {meta.loudness.track_gain_db:+.2f} dB (基准 {meta.loudness.reference_lufs:.1f} LUFS)",
                ]
            )
        self.file_info_edit.setPlainText("\n".join(lines))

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

    def _on_trans_lang_changed(self, _lang: str) -> None:
        if self._loading or self._lyrics is None:
            return
        self._populate_lyrics_table(self._lyrics)

    def _on_lyrics_cell_changed(self, *_args: object) -> None:
        if self._loading:
            return
        self._refresh_lyrics_preview()
        self._mark_dirty()

    def _on_import_lyrics_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入歌词文件", "", "Lyrics (*.lrc *.txt)")
        if not path:
            return
        lang = self.trans_lang_combo.currentText().strip() or "trans"
        doc = parse_lrc(read_text_with_fallback(Path(path)), origin=f"lrc:{Path(path).name}", default_trans_lang=lang)
        self._lyrics = doc
        self._populate_lyrics_table(doc)
        self._mark_dirty()

    def _add_lyric_row(self) -> None:
        r = self.lyrics_table.rowCount()
        self.lyrics_table.insertRow(r)
        self.lyrics_table.setItem(r, 0, QTableWidgetItem("0"))
        self.lyrics_table.setItem(r, 1, QTableWidgetItem(""))
        self.lyrics_table.setItem(r, 2, QTableWidgetItem(""))
        self._mark_dirty()

    def _delete_lyric_row(self) -> None:
        row = self.lyrics_table.currentRow()
        if row >= 0:
            self.lyrics_table.removeRow(row)
            self._refresh_lyrics_preview()
            self._mark_dirty()

    def _on_scrape_metadata(self) -> None:
        if self._meta is not None:
            self.scrape_metadata_requested.emit(self._meta.track_id)

    def _on_scrape_lyrics(self) -> None:
        if self._meta is not None:
            self.scrape_lyrics_requested.emit(self._meta.track_id)

    def _on_export_single(self) -> None:
        if self._meta is None:
            return
        pid = str(self.profile_combo.currentData() or "")
        if not pid:
            return
        if not self.confirm_discard_if_dirty():
            return
        self.export_single_requested.emit(self._meta.track_id, pid)

    def _on_remove_record(self) -> None:
        if self._workspace is None or self._meta is None:
            return
        ans = QMessageBox.question(
            self,
            "移除工作库记录",
            f"确定移除「{self._meta.title}」在工作库中的元数据与歌词记录吗？\n\n源目录中的原始音频文件不会被删除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        tid = self._meta.track_id
        self._workspace.delete_track_record(tid)
        self.clear()
        self.track_removed.emit(tid)
