"""Single-track multi-source scraping dialog with per-field diff checkboxes and lyrics preview."""

from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...audio.lyrics import compile_lrc
from ...domain.models import LyricsDocument
from ...domain.utils import format_duration
from ...i18n import t
from ...sources.matcher import (
    MetadataFieldDiff,
    apply_metadata_fields,
    build_query_from_meta,
    compute_metadata_diff,
    download_cover_bytes,
    fetch_lyrics_document,
    fetch_metadata_detail,
    format_traces_log,
    merge_lyrics_translations_into_doc,
    search_lyrics_for_track,
    search_metadata_for_track,
)
from ...sources.models import LyricsCandidate, MetadataCandidate, SourceExecutionTrace
from ...sources.registry import SourceRegistry
from ...sources.runner import SourceRunner
from ...storage.paths import AppSettings
from ...storage.workspace import Workspace
from ..icons import make_icon, rounded_pixmap
from ..workers import WorkerThread


class ScrapeDialog(QDialog):
    track_updated = Signal(str)

    def __init__(
        self,
        workspace: Workspace,
        registry: SourceRegistry,
        track_id: str,
        app_settings: AppSettings,
        initial_tab: str = "metadata",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self.registry = registry
        self.track_id = track_id
        self.app_settings = app_settings
        self.meta = workspace.load_track_meta(track_id)
        self.runner = SourceRunner(proxy_url=app_settings.proxy_url)
        self._cancel = threading.Event()
        self._workers: list[WorkerThread] = []

        self._meta_candidates: list[MetadataCandidate] = []
        self._active_meta_cand: MetadataCandidate | None = None
        self._active_cover_bytes: bytes | None = None
        self._current_diffs: list[MetadataFieldDiff] = []

        self._lyrics_candidates: list[LyricsCandidate] = []
        self._active_lyrics_doc: LyricsDocument | None = None
        self._meta_traces: list[SourceExecutionTrace] = []
        self._meta_notes: list[str] = []
        self._lyr_traces: list[SourceExecutionTrace] = []
        self._lyr_notes: list[str] = []

        self.setWindowTitle(t("scrape.title", title=self.meta.title))
        self.resize(1060, 700)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        self._build_metadata_tab()
        self._build_lyrics_tab()

        footer = QHBoxLayout()
        footer.addStretch(1)
        close_btn = QPushButton(t("common.close"))
        close_btn.setMinimumWidth(84)
        close_btn.clicked.connect(self.close)
        footer.addWidget(close_btn)
        layout.addLayout(footer)

        if initial_tab == "lyrics":
            self.tabs.setCurrentIndex(1)

    def _build_metadata_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(8)

        search_card = QWidget()
        search_card.setObjectName("panelCard")
        sc_l = QVBoxLayout(search_card)
        sc_l.setContentsMargins(12, 10, 12, 10)
        sc_l.setSpacing(8)

        q = build_query_from_meta(self.meta)
        q_row = QHBoxLayout()
        q_row.setSpacing(8)
        self.meta_title_edit = QLineEdit(q.title)
        self.meta_artist_edit = QLineEdit(q.artist)
        self.meta_artist_edit.setPlaceholderText(t("scrape.artist_placeholder"))
        self.meta_album_edit = QLineEdit("")
        self.meta_album_edit.setPlaceholderText(t("scrape.optional_placeholder"))
        for le in (self.meta_title_edit, self.meta_artist_edit, self.meta_album_edit):
            le.setClearButtonEnabled(True)
            le.returnPressed.connect(self._on_search_metadata)
        self.meta_search_btn = QPushButton(t("scrape.search_meta_btn"))
        self.meta_search_btn.setObjectName("primaryBtn")
        self.meta_search_btn.setIcon(make_icon("search", "#ffffff", 13))
        self.meta_search_btn.clicked.connect(self._on_search_metadata)
        q_row.addWidget(QLabel(t("panel.field.title")))
        q_row.addWidget(self.meta_title_edit, 2)
        q_row.addWidget(QLabel(t("panel.field.artists")))
        q_row.addWidget(self.meta_artist_edit, 2)
        q_row.addWidget(QLabel(t("panel.field.album")))
        q_row.addWidget(self.meta_album_edit, 1)
        q_row.addWidget(self.meta_search_btn)
        sc_l.addLayout(q_row)

        src_row = QHBoxLayout()
        src_row.setSpacing(12)
        src_lbl = QLabel(t("scrape.sources_label"))
        src_lbl.setObjectName("mutedText")
        src_row.addWidget(src_lbl)
        self._meta_source_checks: dict[str, QCheckBox] = {}
        for s in self.registry.list_sources(capability="metadata"):
            cb = QCheckBox(s.manifest.name)
            cb.setChecked(s.enabled)
            src_row.addWidget(cb)
            self._meta_source_checks[s.manifest.id] = cb
        src_row.addStretch(1)
        self.meta_status = QLabel(t("scrape.meta_idle_status"))
        self.meta_status.setObjectName("mutedText")
        src_row.addWidget(self.meta_status)
        self.meta_log_btn = QPushButton(t("batch_scrape.log_btn"))
        self.meta_log_btn.clicked.connect(
            lambda: self.meta_log_view.setVisible(not self.meta_log_view.isVisible())
        )
        src_row.addWidget(self.meta_log_btn)
        sc_l.addLayout(src_row)
        layout.addWidget(search_card)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.meta_cand_list = QListWidget()
        self.meta_cand_list.setSpacing(3)
        self.meta_cand_list.currentRowChanged.connect(self._on_meta_cand_selected)
        splitter.addWidget(self.meta_cand_list)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 0, 0, 0)
        rl.setSpacing(8)

        cov_card = QWidget()
        cov_card.setObjectName("panelCard")
        cov_row = QHBoxLayout(cov_card)
        cov_row.setContentsMargins(10, 8, 12, 8)
        cov_row.setSpacing(12)
        self.cand_cover_lbl = QLabel(t("scrape.no_cover"))
        self.cand_cover_lbl.setFixedSize(76, 76)
        self.cand_cover_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cand_cover_lbl.setStyleSheet(
            "background-color: #1f2431; border: 1px solid #2d3548; border-radius: 8px; color: #7e89a2; font-size: 11px;"
        )
        self.cand_detail_lbl = QLabel(t("scrape.select_candidate_hint"))
        self.cand_detail_lbl.setWordWrap(True)
        cov_row.addWidget(self.cand_cover_lbl)
        cov_row.addWidget(self.cand_detail_lbl, 1)
        rl.addWidget(cov_card)

        self.diff_table = QTableWidget(0, 4)
        self.diff_table.setHorizontalHeaderLabels(
            [
                t("scrape.col.apply"),
                t("scrape.col.field"),
                t("scrape.col.current"),
                t("scrape.col.candidate"),
            ]
        )
        self.diff_table.verticalHeader().setVisible(False)
        self.diff_table.verticalHeader().setDefaultSectionSize(32)
        self.diff_table.setAlternatingRowColors(True)
        hdr = self.diff_table.horizontalHeader()
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        rl.addWidget(self.diff_table, 1)

        btn_row = QHBoxLayout()
        sel_empty_btn = QPushButton(t("scrape.select_empty_fields"))
        sel_empty_btn.clicked.connect(lambda: self._select_diff_mode("empty"))
        sel_all_btn = QPushButton(t("scrape.select_all_candidates"))
        sel_all_btn.clicked.connect(lambda: self._select_diff_mode("all"))
        self.apply_meta_btn = QPushButton(t("scrape.apply_meta_btn"))
        self.apply_meta_btn.setObjectName("primaryBtn")
        self.apply_meta_btn.setIcon(make_icon("check", "#ffffff", 13))
        self.apply_meta_btn.setEnabled(False)
        self.apply_meta_btn.clicked.connect(self._on_apply_metadata)
        btn_row.addWidget(sel_empty_btn)
        btn_row.addWidget(sel_all_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(self.apply_meta_btn)
        rl.addLayout(btn_row)
        splitter.addWidget(right)
        splitter.setSizes([370, 630])
        layout.addWidget(splitter, 1)

        self.meta_log_view = QPlainTextEdit()
        self.meta_log_view.setObjectName("monoEdit")
        self.meta_log_view.setReadOnly(True)
        self.meta_log_view.setMaximumHeight(130)
        self.meta_log_view.setPlaceholderText(t("batch_scrape.log_placeholder"))
        self.meta_log_view.setVisible(False)
        layout.addWidget(self.meta_log_view)

        self.tabs.addTab(tab, t("scrape.tab.metadata"))

    def _build_lyrics_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 10, 0, 0)
        layout.setSpacing(8)

        search_card = QWidget()
        search_card.setObjectName("panelCard")
        sc_l = QVBoxLayout(search_card)
        sc_l.setContentsMargins(12, 10, 12, 10)
        sc_l.setSpacing(8)

        q = build_query_from_meta(self.meta)
        q_row = QHBoxLayout()
        q_row.setSpacing(8)
        self.lyr_title_edit = QLineEdit(q.title)
        self.lyr_artist_edit = QLineEdit(q.artist)
        self.lyr_artist_edit.setPlaceholderText(t("scrape.artist_placeholder"))
        self.lyr_album_edit = QLineEdit("")
        self.lyr_album_edit.setPlaceholderText(t("scrape.optional_placeholder"))
        for le in (self.lyr_title_edit, self.lyr_artist_edit, self.lyr_album_edit):
            le.setClearButtonEnabled(True)
            le.returnPressed.connect(self._on_search_lyrics)
        self.lyr_search_btn = QPushButton(t("scrape.search_lyrics_btn"))
        self.lyr_search_btn.setObjectName("primaryBtn")
        self.lyr_search_btn.setIcon(make_icon("search", "#ffffff", 13))
        self.lyr_search_btn.clicked.connect(self._on_search_lyrics)
        q_row.addWidget(QLabel(t("panel.field.title")))
        q_row.addWidget(self.lyr_title_edit, 2)
        q_row.addWidget(QLabel(t("panel.field.artists")))
        q_row.addWidget(self.lyr_artist_edit, 2)
        q_row.addWidget(QLabel(t("panel.field.album")))
        q_row.addWidget(self.lyr_album_edit, 1)
        q_row.addWidget(self.lyr_search_btn)
        sc_l.addLayout(q_row)

        src_row = QHBoxLayout()
        src_row.setSpacing(12)
        src_lbl = QLabel(t("scrape.sources_label"))
        src_lbl.setObjectName("mutedText")
        src_row.addWidget(src_lbl)
        self._lyr_source_checks: dict[str, QCheckBox] = {}
        for s in self.registry.list_sources(capability="lyrics"):
            cb = QCheckBox(s.manifest.name)
            cb.setChecked(s.enabled)
            src_row.addWidget(cb)
            self._lyr_source_checks[s.manifest.id] = cb
        src_row.addStretch(1)
        self.lyr_status = QLabel(t("scrape.lyrics_idle_status"))
        self.lyr_status.setObjectName("mutedText")
        src_row.addWidget(self.lyr_status)
        self.lyr_log_btn = QPushButton(t("batch_scrape.log_btn"))
        self.lyr_log_btn.clicked.connect(
            lambda: self.lyr_log_view.setVisible(not self.lyr_log_view.isVisible())
        )
        src_row.addWidget(self.lyr_log_btn)
        sc_l.addLayout(src_row)
        layout.addWidget(search_card)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.lyr_cand_list = QListWidget()
        self.lyr_cand_list.setSpacing(3)
        self.lyr_cand_list.currentRowChanged.connect(self._on_lyr_cand_selected)
        splitter.addWidget(self.lyr_cand_list)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 0, 0, 0)
        rl.setSpacing(8)
        self.lyr_preview = QPlainTextEdit()
        self.lyr_preview.setObjectName("monoEdit")
        self.lyr_preview.setReadOnly(True)
        self.lyr_preview.setPlaceholderText(t("scrape.lyrics_preview_placeholder"))
        rl.addWidget(self.lyr_preview, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.merge_lyr_btn = QPushButton(t("scrape.merge_lyrics_btn"))
        self.merge_lyr_btn.setEnabled(False)
        self.merge_lyr_btn.clicked.connect(lambda: self._on_apply_lyrics(merge_only=True))
        self.apply_lyr_btn = QPushButton(t("scrape.overwrite_lyrics_btn"))
        self.apply_lyr_btn.setObjectName("primaryBtn")
        self.apply_lyr_btn.setIcon(make_icon("check", "#ffffff", 13))
        self.apply_lyr_btn.setEnabled(False)
        self.apply_lyr_btn.clicked.connect(lambda: self._on_apply_lyrics(merge_only=False))
        btn_row.addWidget(self.merge_lyr_btn)
        btn_row.addWidget(self.apply_lyr_btn)
        rl.addLayout(btn_row)
        splitter.addWidget(right)
        splitter.setSizes([370, 630])
        layout.addWidget(splitter, 1)

        self.lyr_log_view = QPlainTextEdit()
        self.lyr_log_view.setObjectName("monoEdit")
        self.lyr_log_view.setReadOnly(True)
        self.lyr_log_view.setMaximumHeight(130)
        self.lyr_log_view.setPlaceholderText(t("batch_scrape.log_placeholder"))
        self.lyr_log_view.setVisible(False)
        layout.addWidget(self.lyr_log_view)

        self.tabs.addTab(tab, t("inspector.tab.lyrics"))

    @staticmethod
    def _set_log_button_state(btn: QPushButton, error_count: int) -> None:
        if error_count > 0:
            btn.setObjectName("warnBtn")
            btn.setText(t("batch_scrape.log_errors", count=error_count))
        else:
            btn.setObjectName("")
            btn.setText(t("batch_scrape.log_btn"))
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _refresh_meta_log(self) -> None:
        self.meta_log_view.setPlainText(format_traces_log(self._meta_traces, self._meta_notes))
        err_cnt = sum(1 for t in self._meta_traces if not t.ok)
        self._set_log_button_state(self.meta_log_btn, err_cnt)

    def _refresh_lyr_log(self) -> None:
        self.lyr_log_view.setPlainText(format_traces_log(self._lyr_traces, self._lyr_notes))
        err_cnt = sum(1 for t in self._lyr_traces if not t.ok)
        self._set_log_button_state(self.lyr_log_btn, err_cnt)

    def _spawn(self, fn: Any, on_ok: Any, on_err: Any) -> None:
        w = WorkerThread(fn)
        self._workers.append(w)

        def _done() -> None:
            if w in self._workers:
                self._workers.remove(w)

        w.finished_ok.connect(lambda res: (_done(), on_ok(res)))
        w.failed.connect(lambda msg: (_done(), on_err(msg)))
        w.start()

    # ---- Metadata flow ----
    def _on_search_metadata(self) -> None:
        title = self.meta_title_edit.text().strip()
        artist = self.meta_artist_edit.text().strip()
        album = self.meta_album_edit.text().strip()
        if not (title or artist):
            return
        selected_ids = [sid for sid, cb in self._meta_source_checks.items() if cb.isChecked()]
        self.meta_search_btn.setEnabled(False)
        self.meta_status.setText(t("scrape.searching"))
        self.meta_cand_list.clear()
        self.diff_table.setRowCount(0)
        self.apply_meta_btn.setEnabled(False)

        def _work():
            return search_metadata_for_track(
                self.registry,
                self.runner,
                self.meta,
                title=title,
                artist=artist,
                album=album,
                source_ids=selected_ids,
                cancel_event=self._cancel,
            )

        def _ok(res) -> None:
            self.meta_search_btn.setEnabled(True)
            cands, traces = res
            self._meta_candidates = cands
            self._meta_traces = list(traces)
            self._meta_notes = []
            errs = [tr for tr in traces if not tr.ok]
            err_suffix = t("scrape.sources_error_suffix", count=len(errs)) if errs else ""
            self.meta_status.setText(t("scrape.found_candidates", count=len(cands)) + err_suffix)
            self._refresh_meta_log()
            if errs and len(errs) == len(traces):
                self.meta_log_view.setVisible(True)
            for c in cands:
                dur = format_duration(c.duration_ms) if c.duration_ms else "—"
                artist_str = " / ".join(c.artists) or t("scrape.unknown_short")
                summary_suffix = f"  ({c.summary})" if c.summary else ""
                text = t(
                    "scrape.meta_candidate_line",
                    source=c.source_id,
                    score=int(c.score * 100),
                    dur=dur,
                    title=c.title,
                    artist=artist_str,
                    album=c.album,
                    summary_suffix=summary_suffix,
                )
                self.meta_cand_list.addItem(QListWidgetItem(text))
            if cands:
                self.meta_cand_list.setCurrentRow(0)

        def _err(msg: str) -> None:
            self.meta_search_btn.setEnabled(True)
            self.meta_status.setText(t("scrape.search_error_status"))
            QMessageBox.warning(self, t("scrape.search_failed_title"), msg)

        self._spawn(_work, _ok, _err)

    def _fetch_meta_detail_and_cover(
        self, cand: MetadataCandidate
    ) -> tuple[MetadataCandidate, bytes | None, SourceExecutionTrace | None, str]:
        detailed, dt = fetch_metadata_detail(self.registry, self.runner, cand, cancel_event=self._cancel)
        cov_bytes: bytes | None = None
        cov_err = ""
        if detailed.cover_url:
            try:
                cov_bytes = download_cover_bytes(
                    detailed.cover_url,
                    headers=detailed.cover_headers,
                    proxy_url=self.app_settings.proxy_url,
                )
            except Exception as exc:
                cov_err = f"封面下载失败 ({detailed.cover_url}): {exc}"
        return detailed, cov_bytes, dt, cov_err

    def _apply_meta_detail_result(
        self,
        requested_id: str,
        res: tuple[MetadataCandidate, bytes | None, SourceExecutionTrace | None, str],
    ) -> None:
        detailed, cov_bytes, dt, cov_err = res
        if dt is not None:
            self._meta_traces.append(dt)
        if cov_err:
            self._meta_notes.append(cov_err)
        if dt is not None or cov_err:
            self._refresh_meta_log()
        if self._active_meta_cand is None or self._active_meta_cand.id != requested_id:
            return

        self._active_meta_cand = detailed
        self._active_cover_bytes = cov_bytes
        self.cand_detail_lbl.setText(
            t(
                "scrape.detail_summary",
                source=detailed.source_id,
                score=int(detailed.score * 100),
                cand_id=detailed.id,
            )
        )
        if cov_bytes:
            pix = QPixmap()
            if pix.loadFromData(cov_bytes):
                self.cand_cover_lbl.setPixmap(rounded_pixmap(pix, size=74, radius=7))
                self.cand_cover_lbl.setText("")
        else:
            self.cand_cover_lbl.setText(t("scrape.no_cover"))
        self._populate_diff_table(detailed)

    def _on_meta_cand_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._meta_candidates):
            return
        cand = self._meta_candidates[row]
        self._active_meta_cand = cand
        self._active_cover_bytes = None
        self.cand_cover_lbl.setPixmap(QPixmap())
        self.cand_cover_lbl.setText(t("scrape.loading"))
        self.cand_detail_lbl.setText(t("scrape.fetching_detail", title=cand.title))
        self._populate_diff_table(cand)
        self._spawn(
            lambda: self._fetch_meta_detail_and_cover(cand),
            lambda res: self._apply_meta_detail_result(cand.id, res),
            lambda _msg: self.cand_cover_lbl.setText(t("scrape.load_failed")),
        )

    def _populate_diff_table(self, cand: MetadataCandidate) -> None:
        self._current_diffs = compute_metadata_diff(self.meta, cand)
        self.diff_table.setRowCount(len(self._current_diffs))
        empty_label = t("scrape.empty_value")
        for idx, d in enumerate(self._current_diffs):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Checked if d.default_checked else Qt.CheckState.Unchecked)
            chk.setData(Qt.ItemDataRole.UserRole, d.field)
            self.diff_table.setItem(idx, 0, chk)
            self.diff_table.setItem(idx, 1, QTableWidgetItem(d.label))
            cur_item = QTableWidgetItem(d.current_display or empty_label)
            if not d.current_display:
                cur_item.setForeground(QColor("#6b7690"))
            cand_item = QTableWidgetItem(d.candidate_display or empty_label)
            if d.is_different and d.has_candidate_value:
                cand_item.setForeground(QColor("#60a5fa") if d.is_current_empty else QColor("#fbbf24"))
            elif not d.has_candidate_value:
                cand_item.setForeground(QColor("#6b7690"))
            self.diff_table.setItem(idx, 2, cur_item)
            self.diff_table.setItem(idx, 3, cand_item)
        self.apply_meta_btn.setEnabled(True)

    def _select_diff_mode(self, mode: str) -> None:
        for idx, d in enumerate(self._current_diffs):
            item = self.diff_table.item(idx, 0)
            if not item:
                continue
            if mode == "empty":
                checked = d.is_current_empty and d.has_candidate_value
            else:
                checked = d.has_candidate_value
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def _on_apply_metadata(self) -> None:
        if not self._active_meta_cand:
            return
        selected: set[str] = set()
        for r in range(self.diff_table.rowCount()):
            item = self.diff_table.item(r, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                selected.add(str(item.data(Qt.ItemDataRole.UserRole)))
        if not selected:
            QMessageBox.information(self, t("common.info"), t("scrape.select_field_prompt"))
            return
        self.meta = apply_metadata_fields(
            self.workspace,
            self.meta,
            self._active_meta_cand,
            selected,
            cover_bytes=self._active_cover_bytes,
        )
        self.track_updated.emit(self.track_id)
        self._populate_diff_table(self._active_meta_cand)
        self.meta_status.setText(t("scrape.applied_fields", count=len(selected)))

    # ---- Lyrics flow ----
    def _on_search_lyrics(self) -> None:
        title = self.lyr_title_edit.text().strip()
        artist = self.lyr_artist_edit.text().strip()
        album = self.lyr_album_edit.text().strip()
        if not (title or artist):
            return
        selected_ids = [sid for sid, cb in self._lyr_source_checks.items() if cb.isChecked()]
        self.lyr_search_btn.setEnabled(False)
        self.lyr_status.setText(t("scrape.searching_lyrics"))
        self.lyr_cand_list.clear()
        self.lyr_preview.clear()
        self.apply_lyr_btn.setEnabled(False)
        self.merge_lyr_btn.setEnabled(False)

        def _work():
            return search_lyrics_for_track(
                self.registry,
                self.runner,
                self.meta,
                title=title,
                artist=artist,
                album=album,
                source_ids=selected_ids,
                cancel_event=self._cancel,
            )

        def _ok(res) -> None:
            self.lyr_search_btn.setEnabled(True)
            cands, traces = res
            self._lyrics_candidates = cands
            self._lyr_traces = list(traces)
            self._lyr_notes = []
            errs = [tr for tr in traces if not tr.ok]
            err_suffix = t("scrape.sources_error_suffix", count=len(errs)) if errs else ""
            self.lyr_status.setText(t("scrape.found_candidates", count=len(cands)) + err_suffix)
            self._refresh_lyr_log()
            if errs and len(errs) == len(traces):
                self.lyr_log_view.setVisible(True)
            for c in cands:
                dur = format_duration(c.duration_ms) if c.duration_ms else "—"
                tags = [t("scrape.tag_synced") if c.has_synced else t("scrape.tag_plain")]
                if c.has_translation:
                    tags.append(t("scrape.tag_translated"))
                artists_txt = " / ".join(c.artists) or t("scrape.unknown_short")
                text = t(
                    "scrape.lyrics_candidate_line",
                    source=c.source_id,
                    score=int(c.score * 100),
                    dur=dur,
                    tags="/".join(tags),
                    title=c.title,
                    artist=artists_txt,
                )
                self.lyr_cand_list.addItem(QListWidgetItem(text))
            if cands:
                self.lyr_cand_list.setCurrentRow(0)

        def _err(msg: str) -> None:
            self.lyr_search_btn.setEnabled(True)
            self.lyr_status.setText(t("scrape.search_lyrics_error_status"))
            QMessageBox.warning(self, t("scrape.search_failed_title"), msg)

        self._spawn(_work, _ok, _err)

    def _on_lyr_cand_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._lyrics_candidates):
            return
        cand = self._lyrics_candidates[row]
        self._active_lyrics_doc = None
        self.lyr_preview.setPlainText(t("scrape.fetching_lyrics"))
        self.apply_lyr_btn.setEnabled(False)
        self.merge_lyr_btn.setEnabled(False)

        def _work():
            return fetch_lyrics_document(self.registry, self.runner, cand, cancel_event=self._cancel)

        def _ok(res) -> None:
            doc, trace = res
            self._lyr_traces.append(trace)
            self._refresh_lyr_log()
            if not trace.ok:
                self.lyr_preview.setPlainText(
                    t(
                        "scrape.fetch_lyrics_failed",
                        code=trace.error_code,
                        message=trace.error_message,
                    )
                )
                return
            self._active_lyrics_doc = doc
            self.lyr_preview.setPlainText(compile_lrc(doc, layout="same_ts"))
            self.apply_lyr_btn.setEnabled(bool(doc.lines))
            self.merge_lyr_btn.setEnabled(bool(doc.lines))

        def _err(msg: str) -> None:
            self.lyr_preview.setPlainText(t("scrape.fetch_lyrics_error", message=msg))

        self._spawn(_work, _ok, _err)

    def _on_apply_lyrics(self, merge_only: bool) -> None:
        if not self._active_lyrics_doc or not self._active_lyrics_doc.lines:
            return
        if merge_only:
            existing = self.workspace.load_lyrics(self.track_id)
            doc = merge_lyrics_translations_into_doc(existing, self._active_lyrics_doc)
            self.lyr_status.setText(t("scrape.merged_translations"))
        else:
            doc = self._active_lyrics_doc
            self.lyr_status.setText(t("scrape.overwrote_lyrics"))
        self.workspace.save_lyrics(self.track_id, doc)
        self.track_updated.emit(self.track_id)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._cancel.set()
        self.runner.close_all()
        for w in list(self._workers):
            w.wait(1000)
        super().closeEvent(event)

    def done(self, r: int) -> None:
        self._cancel.set()
        self.runner.close_all()
        super().done(r)
