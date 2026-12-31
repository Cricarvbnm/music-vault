"""Safe batch scraping dialog that previews matches and ONLY fills empty fields."""

from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...i18n import t
from ...sources.matcher import (
    BatchTrackProposal,
    apply_batch_proposals,
    format_traces_log,
    prepare_batch_proposals,
)
from ...sources.models import SourceExecutionTrace
from ...sources.registry import SourceRegistry
from ...sources.runner import SourceRunner
from ...storage.paths import AppSettings
from ...storage.workspace import Workspace
from ..diagnostics import record_errors
from ..icons import make_icon
from ..workers import WorkerThread


class BatchScrapeDialog(QDialog):
    batch_applied = Signal()

    def __init__(
        self,
        workspace: Workspace,
        registry: SourceRegistry,
        track_ids: list[str],
        app_settings: AppSettings,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self.registry = registry
        self.track_ids = list(track_ids)
        self.app_settings = app_settings
        self.runner = SourceRunner(proxy_url=app_settings.proxy_url)
        self._cancel = threading.Event()
        self._workers: list[WorkerThread] = []
        self._proposals: list[BatchTrackProposal] = []
        self._traces: list[SourceExecutionTrace] = []
        self._notes: list[str] = []

        self.setWindowTitle(t("batch_scrape.title", count=len(track_ids)))
        self.resize(920, 600)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        # Info banner
        banner = QWidget()
        banner.setObjectName("infoBanner")
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(12, 8, 12, 8)
        tip = QLabel(t("batch_scrape.safe_banner"))
        tip.setStyleSheet("color: #9bb8ff; font-size: 12px;")
        bl.addWidget(tip)
        layout.addWidget(banner)

        # Controls card
        opts_card = QWidget()
        opts_card.setObjectName("panelCard")
        opts = QHBoxLayout(opts_card)
        opts.setContentsMargins(14, 10, 14, 10)
        opts.setSpacing(14)
        self.chk_meta = QCheckBox(t("batch_scrape.fill_meta"))
        self.chk_meta.setChecked(True)
        self.chk_cover = QCheckBox(t("batch_scrape.fill_cover"))
        self.chk_cover.setChecked(True)
        self.chk_lyrics = QCheckBox(t("batch_scrape.fill_lyrics"))
        self.chk_lyrics.setChecked(True)
        opts.addWidget(self.chk_meta)
        opts.addWidget(self.chk_cover)
        opts.addWidget(self.chk_lyrics)
        opts.addStretch(1)
        conf_lbl = QLabel(t("batch_scrape.confidence_label"))
        conf_lbl.setObjectName("mutedText")
        opts.addWidget(conf_lbl)
        self.conf_spin = QSpinBox()
        self.conf_spin.setRange(0, 100)
        self.conf_spin.setValue(65)
        self.conf_spin.setSuffix("%")
        self.conf_spin.setMinimumWidth(74)
        opts.addWidget(self.conf_spin)
        self.start_btn = QPushButton(t("batch_scrape.start_match"))
        self.start_btn.setObjectName("primaryBtn")
        self.start_btn.setIcon(make_icon("sparkles", "#ffffff", 13))
        self.start_btn.clicked.connect(self._on_start_match)
        self.cancel_btn = QPushButton(t("common.cancel"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel.set)
        opts.addWidget(self.start_btn)
        opts.addWidget(self.cancel_btn)
        layout.addWidget(opts_card)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, max(1, len(self.track_ids)))
        self.progress_bar.setValue(0)
        status_row = QHBoxLayout()
        self.status_lbl = QLabel(t("main.status.ready"))
        self.status_lbl.setObjectName("mutedText")
        self.log_btn = QPushButton(t("batch_scrape.log_btn"))
        self.log_btn.clicked.connect(lambda: self.log_view.setVisible(not self.log_view.isVisible()))
        status_row.addWidget(self.status_lbl, 1)
        status_row.addWidget(self.log_btn)
        layout.addWidget(self.progress_bar)
        layout.addLayout(status_row)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            [
                t("batch_scrape.col.select"),
                t("batch_scrape.col.track"),
                t("batch_scrape.col.source"),
                t("batch_scrape.col.confidence"),
                t("batch_scrape.col.summary"),
            ]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setAlternatingRowColors(True)
        hdr = self.table.horizontalHeader()
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)

        # Collapsible log view sits ABOVE the bottom footer
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("monoEdit")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(130)
        self.log_view.setPlaceholderText(t("batch_scrape.log_placeholder"))
        self.log_view.setVisible(False)
        layout.addWidget(self.log_view)

        # Bottom action footer (always last)
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        bottom.addStretch(1)
        close_btn = QPushButton(t("common.close"))
        close_btn.clicked.connect(self.close)
        self.apply_btn = QPushButton(t("batch_scrape.apply_btn"))
        self.apply_btn.setObjectName("primaryBtn")
        self.apply_btn.setIcon(make_icon("check", "#ffffff", 13))
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._on_apply)
        bottom.addWidget(close_btn)
        bottom.addWidget(self.apply_btn)
        layout.addLayout(bottom)

    def _refresh_log_view(self) -> None:
        self.log_view.setPlainText(format_traces_log(self._traces, self._notes))
        err_cnt = sum(1 for t in self._traces if not t.ok)
        if err_cnt > 0:
            self.log_btn.setObjectName("warnBtn")
            self.log_btn.setText(t("batch_scrape.log_errors", count=err_cnt))
        else:
            self.log_btn.setObjectName("")
            self.log_btn.setText(t("batch_scrape.log_btn"))
        self.log_btn.style().unpolish(self.log_btn)
        self.log_btn.style().polish(self.log_btn)

    def _on_start_match(self) -> None:
        self._cancel.clear()
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.apply_btn.setEnabled(False)
        self.table.setRowCount(0)
        self.progress_bar.setRange(0, max(1, len(self.track_ids)))
        self.progress_bar.setValue(0)
        self.status_lbl.setText(t("batch_scrape.matching_bg"))

        fill_meta = self.chk_meta.isChecked()
        fill_cover = self.chk_cover.isChecked()
        fill_lyrics = self.chk_lyrics.isChecked()
        min_conf = self.conf_spin.value() / 100.0

        def _work(prog: Any):
            traces: list[SourceExecutionTrace] = []
            proposals = prepare_batch_proposals(
                self.workspace,
                self.registry,
                self.runner,
                self.track_ids,
                fill_metadata=fill_meta,
                fill_cover=fill_cover,
                fill_lyrics=fill_lyrics,
                min_confidence=min_conf,
                cancel_event=self._cancel,
                progress_cb=prog,
                traces_out=traces,
            )
            return proposals, traces

        w = WorkerThread(_work, pass_progress=True)
        self._workers.append(w)

        def _prog(cur: int, tot: int, msg: str) -> None:
            self.progress_bar.setRange(0, max(1, tot))
            self.progress_bar.setValue(cur)
            self.status_lbl.setText(t("batch_scrape.matching_progress", cur=cur, tot=tot, msg=msg))

        def _ok(res) -> None:
            proposals, traces = res
            if w in self._workers:
                self._workers.remove(w)
            self.start_btn.setEnabled(True)
            self.cancel_btn.setEnabled(False)
            self._proposals = proposals
            self._traces = list(traces)
            self._notes = []
            self._refresh_log_view()
            self._populate_table(min_conf)
            checked_cnt = sum(1 for p in proposals if p.checked)
            self.status_lbl.setText(t("batch_scrape.match_done", total=len(proposals), checked=checked_cnt))
            self.apply_btn.setEnabled(bool(proposals))

        def _err(msg: str) -> None:
            if w in self._workers:
                self._workers.remove(w)
            self.start_btn.setEnabled(True)
            self.cancel_btn.setEnabled(False)
            self.status_lbl.setText(t("batch_scrape.match_error_status"))
            QMessageBox.warning(self, t("batch_scrape.match_error_title"), msg)

        w.progress.connect(_prog)
        w.finished_ok.connect(_ok)
        w.failed.connect(_err)
        w.start()

    def _populate_table(self, min_conf: float) -> None:
        self.table.setRowCount(len(self._proposals))
        for idx, p in enumerate(self._proposals):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Checked if p.checked else Qt.CheckState.Unchecked)
            self.table.setItem(idx, 0, chk)
            self.table.setItem(idx, 1, QTableWidgetItem(p.title))
            src_txt = p.source_id or "—"
            if p.lyrics_source_id and p.lyrics_source_id != p.source_id:
                src_txt = f"{src_txt} / {p.lyrics_source_id}"
            self.table.setItem(idx, 2, QTableWidgetItem(src_txt))
            conf_item = QTableWidgetItem(f"{int(p.confidence * 100)}%")
            if 0 < p.confidence < min_conf:
                conf_item.setForeground(QColor("#fbbf24"))
            elif p.confidence >= min_conf:
                conf_item.setForeground(QColor("#4ade80"))
            self.table.setItem(idx, 3, conf_item)
            self.table.setItem(idx, 4, QTableWidgetItem(p.summary_text()))

    def _on_apply(self) -> None:
        for idx, p in enumerate(self._proposals):
            item = self.table.item(idx, 0)
            p.checked = bool(item and item.checkState() == Qt.CheckState.Checked)
        selected_cnt = sum(1 for p in self._proposals if p.checked)
        if selected_cnt == 0:
            QMessageBox.information(self, t("common.info"), t("batch_scrape.none_selected"))
            return
        self.apply_btn.setEnabled(False)
        self.status_lbl.setText(t("batch_scrape.applying", count=selected_cnt))

        def _work(prog: Any):
            return apply_batch_proposals(
                self.workspace,
                self._proposals,
                proxy_url=self.app_settings.proxy_url,
                progress_cb=prog,
            )

        w = WorkerThread(_work, pass_progress=True)
        self._workers.append(w)

        def _ok(summary: dict[str, Any]) -> None:
            if w in self._workers:
                self._workers.remove(w)
            for err in summary.get("errors") or []:
                self._notes.append(f"{err.get('track_id', '')}: {err.get('error', '')}")
            if summary.get("errors"):
                record_errors(
                    "batch_scrape",
                    [(str(e.get("track_id", "")), str(e.get("error", ""))) for e in summary["errors"]],
                    summary=f"errors={len(summary['errors'])}",
                )
                self._refresh_log_view()
            self.batch_applied.emit()
            self.status_lbl.setText(
                t(
                    "batch_scrape.apply_done_summary",
                    updated=summary["updated"],
                    covers=summary["covers"],
                    lyrics=summary["lyrics"],
                    errors=len(summary["errors"]),
                )
            )
            QMessageBox.information(self, t("batch_scrape.apply_done_title"), self.status_lbl.text())
            self.accept()

        def _err(msg: str) -> None:
            if w in self._workers:
                self._workers.remove(w)
            self.apply_btn.setEnabled(True)
            QMessageBox.warning(self, t("batch_scrape.apply_error_title"), msg)

        w.finished_ok.connect(_ok)
        w.failed.connect(_err)
        w.start()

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
