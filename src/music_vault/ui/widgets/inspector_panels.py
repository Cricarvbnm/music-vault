"""Metadata form, file/export tab, and multi-select summary panels for TrackInspector."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...domain.models import TrackMeta
from ...domain.utils import format_duration, split_multi_value
from ...i18n import t
from ...storage.workspace import Workspace
from ..icons import make_icon, make_pixmap


def make_metric_chip(label: str) -> tuple[QLabel, QFrame]:
    """Create a compact KPI chip returning ``(value_label, frame_widget)``."""
    box = QFrame()
    box.setObjectName("metricChip")
    box.setMinimumWidth(0)
    bl = QVBoxLayout(box)
    bl.setContentsMargins(8, 6, 8, 6)
    bl.setSpacing(2)
    val = QLabel("—")
    val.setObjectName("metricValue")
    cap = QLabel(label)
    cap.setStyleSheet("color: #7c879f; font-size: 11px;")
    bl.addWidget(val)
    bl.addWidget(cap)
    return val, box


def _opt_spin(max_val: int) -> QSpinBox:
    sp = QSpinBox()
    sp.setRange(0, max_val)
    sp.setSpecialValueText("—")
    sp.setMinimumWidth(68)
    return sp


class MetadataEditorTab(QScrollArea):
    """Scrollable form tab for editing TrackMeta fields."""

    modified = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self._loading: bool = False

        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(14, 14, 14, 14)
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.edit_title = QLineEdit()
        self.edit_artists = QLineEdit()
        self.edit_artists.setPlaceholderText(t("panel.artists_placeholder"))
        self.edit_composers = QLineEdit()
        self.edit_composers.setPlaceholderText(t("panel.composers_placeholder"))
        self.edit_album = QLineEdit()
        self.edit_album_artists = QLineEdit()
        self.edit_album_artists.setPlaceholderText(t("panel.album_artists_placeholder"))

        track_row = QHBoxLayout()
        track_row.setSpacing(6)
        self.edit_track_num = _opt_spin(999)
        self.edit_track_tot = _opt_spin(999)
        track_row.addWidget(self.edit_track_num, 1)
        slash1 = QLabel("/")
        slash1.setObjectName("mutedText")
        track_row.addWidget(slash1)
        track_row.addWidget(self.edit_track_tot, 1)

        disc_row = QHBoxLayout()
        disc_row.setSpacing(6)
        self.edit_disc_num = _opt_spin(99)
        self.edit_disc_tot = _opt_spin(99)
        disc_row.addWidget(self.edit_disc_num, 1)
        slash2 = QLabel("/")
        slash2.setObjectName("mutedText")
        disc_row.addWidget(slash2)
        disc_row.addWidget(self.edit_disc_tot, 1)

        self.edit_year = QLineEdit()
        self.edit_year.setPlaceholderText(t("panel.year_placeholder"))
        self.edit_year.setMaximumWidth(120)
        self.edit_genres = QLineEdit()
        self.edit_genres.setPlaceholderText(t("panel.genres_placeholder"))
        self.edit_comment = QPlainTextEdit()
        self.edit_comment.setMinimumHeight(76)
        self.edit_comment.setMaximumHeight(110)

        for widget in (
            self.edit_title,
            self.edit_artists,
            self.edit_composers,
            self.edit_album,
            self.edit_album_artists,
            self.edit_year,
            self.edit_genres,
        ):
            widget.textChanged.connect(self._on_changed)
        for sp in (self.edit_track_num, self.edit_track_tot, self.edit_disc_num, self.edit_disc_tot):
            sp.valueChanged.connect(self._on_changed)
        self.edit_comment.textChanged.connect(self._on_changed)

        form.addRow(t("panel.field.title"), self.edit_title)
        form.addRow(t("panel.field.artists"), self.edit_artists)
        form.addRow(t("panel.field.composers"), self.edit_composers)
        form.addRow(t("panel.field.album"), self.edit_album)
        form.addRow(t("panel.field.album_artists"), self.edit_album_artists)
        form.addRow(t("panel.field.track_no"), track_row)
        form.addRow(t("panel.field.disc_no"), disc_row)
        form.addRow(t("panel.field.year"), self.edit_year)
        form.addRow(t("panel.field.genres"), self.edit_genres)
        form.addRow(t("panel.field.comment"), self.edit_comment)

        self.setWidget(w)

    def _on_changed(self, *_args: object) -> None:
        if not self._loading:
            self.modified.emit()

    def load_meta(self, meta: TrackMeta) -> None:
        self._loading = True
        try:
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
        finally:
            self._loading = False

    def apply_to_meta(self, meta: TrackMeta) -> None:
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


class FileExportTab(QScrollArea):
    """Structured cards for read-only file info, loudness metrics, single export, and removal."""

    open_folder_requested = Signal()
    copy_path_requested = Signal()
    export_requested = Signal(str)  # profile_id
    remove_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        w = QWidget()
        w.setMinimumWidth(0)
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        layout.addWidget(self._build_info_card())
        layout.addWidget(self._build_loudness_card())
        layout.addWidget(self._build_export_card())
        layout.addStretch(1)
        layout.addWidget(self._build_danger_card())

        self.setWidget(w)

    def _build_info_card(self) -> QWidget:
        info_card = QWidget()
        info_card.setObjectName("panelCard")
        il = QVBoxLayout(info_card)
        il.setContentsMargins(14, 12, 14, 12)
        il.setSpacing(8)

        info_hdr = QHBoxLayout()
        info_title = QLabel(t("panel.file_info"))
        info_title.setObjectName("cardTitle")
        self.file_status_pill = QLabel(t("panel.status_ok_readonly"))
        self.file_status_pill.setObjectName("statusOkPill")
        info_hdr.addWidget(info_title)
        info_hdr.addStretch(1)
        info_hdr.addWidget(self.file_status_pill)
        il.addLayout(info_hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)

        def _kv(row_idx: int, key: str, mono: bool = False) -> QLabel:
            kl = QLabel(key)
            kl.setObjectName("mutedText")
            vl = QLabel("—")
            if mono:
                vl.setObjectName("monoText")
            vl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            vl.setWordWrap(True)
            vl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            grid.addWidget(kl, row_idx, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(vl, row_idx, 1)
            return vl

        self.fi_source = _kv(0, t("panel.fi.source"))
        self.fi_relpath = _kv(1, t("panel.fi.relpath"), mono=True)
        self.fi_fullpath = _kv(2, t("panel.fi.fullpath"), mono=True)
        self.fi_size = _kv(3, t("panel.fi.size"), mono=True)
        self.fi_track_id = _kv(4, "Track ID", mono=True)
        self.fi_hash = _kv(5, t("panel.fi.hash"), mono=True)
        il.addLayout(grid)

        path_acts = QHBoxLayout()
        path_acts.setSpacing(6)
        self.open_folder_btn = QPushButton(t("panel.open_folder"))
        self.open_folder_btn.setIcon(make_icon("folder_open", "#cbd5e1", 13))
        self.open_folder_btn.clicked.connect(self.open_folder_requested.emit)
        self.copy_path_btn = QPushButton(t("panel.copy_path"))
        self.copy_path_btn.setIcon(make_icon("copy", "#cbd5e1", 13))
        self.copy_path_btn.clicked.connect(self.copy_path_requested.emit)
        path_acts.addWidget(self.open_folder_btn)
        path_acts.addWidget(self.copy_path_btn)
        path_acts.addStretch(1)
        il.addLayout(path_acts)
        return info_card

    def _build_loudness_card(self) -> QWidget:
        loud_card = QWidget()
        loud_card.setObjectName("panelCard")
        ll = QVBoxLayout(loud_card)
        ll.setContentsMargins(14, 12, 14, 12)
        ll.setSpacing(8)
        lt = QLabel(t("panel.loudness_title"))
        lt.setObjectName("cardTitle")
        ll.addWidget(lt)

        self.loud_metrics_row = QHBoxLayout()
        self.loud_metrics_row.setSpacing(8)
        self.lm_lufs_val, lufs_box = make_metric_chip(t("panel.loudness_lufs"))
        self.lm_tp_val, tp_box = make_metric_chip(t("panel.loudness_tp"))
        self.lm_rg_val, rg_box = make_metric_chip("ReplayGain 2.0")
        self.loud_metrics_row.addWidget(lufs_box, 1)
        self.loud_metrics_row.addWidget(tp_box, 1)
        self.loud_metrics_row.addWidget(rg_box, 1)
        ll.addLayout(self.loud_metrics_row)

        self.loud_hint = QLabel(t("panel.loudness_unmeasured"))
        self.loud_hint.setObjectName("mutedText")
        ll.addWidget(self.loud_hint)
        return loud_card

    def _build_export_card(self) -> QWidget:
        exp_card = QWidget()
        exp_card.setObjectName("panelCard")
        el = QVBoxLayout(exp_card)
        el.setContentsMargins(14, 12, 14, 12)
        el.setSpacing(8)
        et = QLabel(t("panel.export_single_title"))
        et.setObjectName("cardTitle")
        el.addWidget(et)

        exp_row = QHBoxLayout()
        exp_row.setSpacing(8)
        self.profile_combo = QComboBox()
        self.profile_combo.setMinimumWidth(0)
        self.profile_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.profile_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        exp_btn = QPushButton(t("panel.export_single_btn"))
        exp_btn.setObjectName("primaryBtn")
        exp_btn.setIcon(make_icon("download", "#ffffff", 13))
        exp_btn.clicked.connect(self._on_export_clicked)
        exp_row.addWidget(self.profile_combo, 1)
        exp_row.addWidget(exp_btn)
        el.addLayout(exp_row)
        return exp_card

    def _build_danger_card(self) -> QWidget:
        danger_card = QWidget()
        danger_card.setObjectName("dangerCard")
        dl = QHBoxLayout(danger_card)
        dl.setContentsMargins(14, 10, 14, 10)
        dl.setSpacing(10)
        d_txt = QVBoxLayout()
        d_txt.setSpacing(2)
        d_t = QLabel(t("panel.remove_title"))
        d_t.setStyleSheet("color: #f8a5ae; font-weight: 600; font-size: 12px;")
        d_s = QLabel(t("panel.remove_desc"))
        d_s.setStyleSheet("color: #a8838a; font-size: 11px;")
        d_txt.addWidget(d_t)
        d_txt.addWidget(d_s)
        rm_btn = QPushButton(t("panel.remove_btn"))
        rm_btn.setObjectName("dangerGhostBtn")
        rm_btn.clicked.connect(self.remove_requested.emit)
        dl.addLayout(d_txt, 1)
        dl.addWidget(rm_btn)
        return danger_card

    def _on_export_clicked(self) -> None:
        pid = str(self.profile_combo.currentData() or "")
        if pid:
            self.export_requested.emit(pid)

    def set_profiles(self, profiles: list[tuple[str, str]]) -> None:
        prev = self.profile_combo.currentData()
        self.profile_combo.clear()
        for pid, pname in profiles:
            self.profile_combo.addItem(pname, pid)
        if prev:
            idx = self.profile_combo.findData(prev)
            if idx >= 0:
                self.profile_combo.setCurrentIndex(idx)

    def populate(self, workspace: Workspace, meta: TrackMeta) -> None:
        src = workspace.get_source(meta.source.source_id)
        full = workspace.resolve_source_file(meta)
        self.fi_source.setText(src.name if src else meta.source.source_id)
        rel_disp = meta.source.rel_path.replace("\\", "\\\u200b").replace("/", "/\u200b")
        full_raw = str(full) if full else t("panel.source_removed")
        full_disp = full_raw.replace("\\", "\\\u200b").replace("/", "/\u200b")
        self.fi_relpath.setText(rel_disp)
        self.fi_fullpath.setText(full_disp)
        self.fi_fullpath.setToolTip(str(full) if full else "")
        self.fi_size.setText(f"{meta.source.size_bytes:,} bytes")
        self.fi_track_id.setText(meta.track_id)
        h = meta.source.fast_sha256
        self.fi_hash.setText(f"{h[:18]}…{h[-10:]}" if len(h) > 32 else h)
        self.fi_hash.setToolTip(h)
        self.open_folder_btn.setEnabled(full is not None and full.exists())
        self.copy_path_btn.setEnabled(full is not None)

        if meta.source.missing:
            self.file_status_pill.setText(t("panel.status_missing_kept"))
            self.file_status_pill.setObjectName("statusErrPill")
        else:
            self.file_status_pill.setText(t("panel.status_ok_readonly"))
            self.file_status_pill.setObjectName("statusOkPill")
        self.file_status_pill.style().unpolish(self.file_status_pill)
        self.file_status_pill.style().polish(self.file_status_pill)

        if meta.loudness:
            self.lm_lufs_val.setText(f"{meta.loudness.integrated_lufs:.1f}")
            self.lm_tp_val.setText(f"{meta.loudness.true_peak_dbfs:.1f}")
            self.lm_rg_val.setText(f"{meta.loudness.track_gain_db:+.1f} dB")
            self.loud_hint.setText(f"源音频测量结果（基准响度：{meta.loudness.reference_lufs:.1f} LUFS）")
        else:
            self.lm_lufs_val.setText("—")
            self.lm_tp_val.setText("—")
            self.lm_rg_val.setText("—")
            self.loud_hint.setText("尚未测量源音频响度，导出时将按所选配置自动计算。")


class MultiSelectPanel(QWidget):
    """Summary panel shown when multiple tracks are selected in the track list."""

    batch_scrape_requested = Signal(list)
    batch_export_requested = Signal(list)
    batch_remove_requested = Signal(list)
    clear_selection_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._multi_ids: list[str] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 22, 18, 18)
        layout.setSpacing(14)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        icon_box = QLabel()
        icon_box.setFixedSize(44, 44)
        icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_box.setStyleSheet("background-color: #1e2d4d; border: 1px solid #2f4675; border-radius: 10px;")
        icon_box.setPixmap(make_pixmap("layers", color="#7da2ff", size=22))
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.multi_title = QLabel(t("panel.multi_title", count=0))
        self.multi_title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f4f7fc;")
        self.multi_sub = QLabel(t("panel.multi_sub"))
        self.multi_sub.setObjectName("mutedText")
        title_col.addWidget(self.multi_title)
        title_col.addWidget(self.multi_sub)
        hdr.addWidget(icon_box)
        hdr.addLayout(title_col, 1)
        layout.addLayout(hdr)

        stats_grid = QGridLayout()
        stats_grid.setSpacing(8)
        self.ms_dur_val, c1 = make_metric_chip(t("panel.ms.duration"))
        self.ms_no_cover_val, c2 = make_metric_chip(t("panel.ms.no_cover"))
        self.ms_no_lyr_val, c3 = make_metric_chip(t("panel.ms.no_lyrics"))
        self.ms_missing_val, c4 = make_metric_chip(t("panel.ms.missing"))
        stats_grid.addWidget(c1, 0, 0)
        stats_grid.addWidget(c2, 0, 1)
        stats_grid.addWidget(c3, 1, 0)
        stats_grid.addWidget(c4, 1, 1)
        layout.addLayout(stats_grid)

        act_card = QWidget()
        act_card.setObjectName("panelCard")
        al = QVBoxLayout(act_card)
        al.setContentsMargins(14, 14, 14, 14)
        al.setSpacing(8)
        at = QLabel(t("panel.batch_actions"))
        at.setObjectName("cardTitle")
        al.addWidget(at)

        self.ms_scrape_btn = QPushButton(t("panel.batch_scrape"))
        self.ms_scrape_btn.setObjectName("primaryBtn")
        self.ms_scrape_btn.setIcon(make_icon("sparkles", "#ffffff", 14))
        self.ms_scrape_btn.setFixedHeight(34)
        self.ms_scrape_btn.clicked.connect(lambda: self.batch_scrape_requested.emit(list(self._multi_ids)))

        self.ms_export_btn = QPushButton(t("panel.batch_export"))
        self.ms_export_btn.setIcon(make_icon("download", "#cbd5e1", 14))
        self.ms_export_btn.setFixedHeight(34)
        self.ms_export_btn.clicked.connect(lambda: self.batch_export_requested.emit(list(self._multi_ids)))

        self.ms_clear_btn = QPushButton(t("panel.clear_selection"))
        self.ms_clear_btn.setIcon(make_icon("x", "#cbd5e1", 14))
        self.ms_clear_btn.setFixedHeight(32)
        self.ms_clear_btn.clicked.connect(self.clear_selection_requested.emit)

        al.addWidget(self.ms_scrape_btn)
        al.addWidget(self.ms_export_btn)
        al.addWidget(self.ms_clear_btn)
        layout.addWidget(act_card)

        layout.addStretch(1)

        danger_card = QWidget()
        danger_card.setObjectName("dangerCard")
        dl = QHBoxLayout(danger_card)
        dl.setContentsMargins(14, 10, 14, 10)
        d_lbl = QLabel(t("panel.batch_remove_desc"))
        d_lbl.setStyleSheet("color: #e89da5; font-size: 12px;")
        ms_rm_btn = QPushButton(t("panel.batch_remove_btn"))
        ms_rm_btn.setObjectName("dangerGhostBtn")
        ms_rm_btn.clicked.connect(lambda: self.batch_remove_requested.emit(list(self._multi_ids)))
        dl.addWidget(d_lbl, 1)
        dl.addWidget(ms_rm_btn)
        layout.addWidget(danger_card)

    def clear(self) -> None:
        self._multi_ids = []

    def show_tracks(self, workspace: Workspace, track_ids: list[str]) -> None:
        self._multi_ids = list(track_ids)
        total_ms = 0
        no_cover = 0
        no_lyrics = 0
        missing_src = 0
        for tid in track_ids:
            try:
                m = workspace.load_track_meta(tid)
                lyr = workspace.load_lyrics(tid)
            except Exception:
                continue
            total_ms += m.source.duration_ms or 0
            if not m.cover_hash:
                no_cover += 1
            if not lyr.lines:
                no_lyrics += 1
            if m.source.missing:
                missing_src += 1

        self.multi_title.setText(t("panel.multi_title", count=len(track_ids)))
        self.ms_dur_val.setText(format_duration(total_ms) if total_ms > 0 else "--:--")
        self.ms_no_cover_val.setText(str(no_cover))
        self.ms_no_lyr_val.setText(str(no_lyrics))
        self.ms_missing_val.setText(str(missing_src))
        self.ms_missing_val.setStyleSheet("color: #f87171;" if missing_src > 0 else "color: #eef2fa;")
