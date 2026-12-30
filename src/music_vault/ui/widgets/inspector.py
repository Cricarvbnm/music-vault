"""Right-pane TrackInspector with sticky footer, multi-select summary, and modern tabbed editors."""

from __future__ import annotations

import re
from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...audio.lyrics import compile_lyrics, parse_lrc, read_text_with_fallback
from ...domain.models import (
    LyricLine,
    LyricsDocument,
    LyricsFormat,
    LyricsLayout,
    LyricsRubyMode,
    LyricWord,
    TrackMeta,
)
from ...domain.utils import (
    DEFAULT_RUBY_TEMPLATE,
    RUBY_TEMPLATE_PRESETS,
    format_duration,
    has_ruby_markup,
    split_multi_value,
    strip_ruby,
    validate_ruby_template,
)
from ...storage.workspace import Workspace
from ..icons import make_icon, make_pixmap
from .cover_card import CoverCard

_LYRIC_TS_RE = re.compile(r"^\[?(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]?$")


def format_lyric_ts(ms: int) -> str:
    """Format milliseconds into readable mm:ss.xx timestamp."""
    ms = max(0, int(ms))
    minutes, rem = divmod(ms, 60_000)
    seconds, millis = divmod(rem, 1_000)
    centis = millis // 10
    return f"{minutes:02d}:{seconds:02d}.{centis:02d}"


def parse_lyric_ts(raw: str) -> int:
    """Parse mm:ss.xx / mm:ss.xxx / plain integer ms into non-negative milliseconds."""
    s = (raw or "").strip()
    if not s:
        return 0
    m = _LYRIC_TS_RE.match(s)
    if m:
        minutes = int(m.group(1))
        seconds = int(m.group(2))
        frac = m.group(3) or "0"
        if len(frac) == 1:
            millis = int(frac) * 100
        elif len(frac) == 2:
            millis = int(frac) * 10
        else:
            millis = int(frac[:3])
        return max(0, (minutes * 60 + seconds) * 1000 + millis)
    try:
        return max(0, int(float(s)))
    except ValueError:
        return 0


class TrackInspector(QWidget):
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
        self._lyrics: LyricsDocument | None = None
        self._pending_cover_bytes: bytes | None = None
        self._cover_cleared: bool = False
        self._loading: bool = False
        self._dirty: bool = False
        self._active_trans_lang: str = "zh"
        self._multi_ids: list[str] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        # Page 0: Empty placeholder
        ph = QWidget()
        ph_l = QVBoxLayout(ph)
        ph_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_l.setSpacing(10)
        ph_icon = QLabel()
        ph_icon.setFixedSize(54, 54)
        ph_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_icon.setStyleSheet("background-color: #212736; border: 1px solid #2d3548; border-radius: 14px;")
        ph_icon.setPixmap(make_pixmap("music_note", color="#687490", size=24))
        ph_title = QLabel("未选择曲目")
        ph_title.setStyleSheet("font-size: 14px; font-weight: 600; color: #c7d0e3;")
        ph_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_lbl = QLabel("在列表中点击任意曲目\n查看或编辑元数据、歌词与文件信息")
        ph_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_lbl.setObjectName("mutedText")
        ph_l.addWidget(ph_icon, alignment=Qt.AlignmentFlag.AlignHCenter)
        ph_l.addWidget(ph_title)
        ph_l.addWidget(ph_lbl)
        self.stack.addWidget(ph)

        # Page 1: Single-track editor (Header + Tabs + Sticky Footer)
        editor = QWidget()
        el = QVBoxLayout(editor)
        el.setContentsMargins(0, 0, 0, 0)
        el.setSpacing(0)

        # Top Header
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
        self.scrape_btn = QPushButton(" 在线刮削")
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
        el.addWidget(self.hdr_wrap)

        # Tabs
        self.tabs = QTabWidget()
        self._build_metadata_tab()
        self._build_lyrics_tab()
        self._build_file_tab()
        el.addWidget(self.tabs, 1)

        # Sticky bottom action bar
        footer = QWidget()
        footer.setObjectName("inspectorFooter")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(14, 10, 14, 10)
        fl.setSpacing(8)
        self.dirty_label = QLabel("已同步保存")
        self.dirty_label.setObjectName("savedBadge")
        self.revert_btn = QPushButton("还原")
        self.revert_btn.setIcon(make_icon("rotate_ccw", "#cbd5e1", 13))
        self.revert_btn.setEnabled(False)
        self.revert_btn.clicked.connect(self.revert)
        self.save_btn = QPushButton("保存修改")
        self.save_btn.setObjectName("primaryBtn")
        self.save_btn.setIcon(make_icon("save", "#ffffff", 13))
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self.save)
        fl.addWidget(self.dirty_label)
        fl.addStretch(1)
        fl.addWidget(self.revert_btn)
        fl.addWidget(self.save_btn)
        el.addWidget(footer)
        self.stack.addWidget(editor)

        # Page 2: Multi-select summary panel
        self._build_multi_select_page()

    # ---- Metadata Tab ----
    def _build_metadata_tab(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(14, 14, 14, 14)
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        self.edit_title = QLineEdit()
        self.edit_artists = QLineEdit()
        self.edit_artists.setPlaceholderText("多位艺术家用 ; 分隔")
        self.edit_composers = QLineEdit()
        self.edit_composers.setPlaceholderText("多位作曲用 ; 分隔")
        self.edit_album = QLineEdit()
        self.edit_album_artists = QLineEdit()
        self.edit_album_artists.setPlaceholderText("多位专辑艺术家用 ; 分隔")

        track_row = QHBoxLayout()
        track_row.setSpacing(6)
        self.edit_track_num = self._opt_spin(999)
        self.edit_track_tot = self._opt_spin(999)
        track_row.addWidget(self.edit_track_num, 1)
        slash1 = QLabel("/")
        slash1.setObjectName("mutedText")
        track_row.addWidget(slash1)
        track_row.addWidget(self.edit_track_tot, 1)

        disc_row = QHBoxLayout()
        disc_row.setSpacing(6)
        self.edit_disc_num = self._opt_spin(99)
        self.edit_disc_tot = self._opt_spin(99)
        disc_row.addWidget(self.edit_disc_num, 1)
        slash2 = QLabel("/")
        slash2.setObjectName("mutedText")
        disc_row.addWidget(slash2)
        disc_row.addWidget(self.edit_disc_tot, 1)

        self.edit_year = QLineEdit()
        self.edit_year.setPlaceholderText("例如 2025")
        self.edit_year.setMaximumWidth(120)
        self.edit_genres = QLineEdit()
        self.edit_genres.setPlaceholderText("多个流派用 ; 分隔")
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
            widget.textChanged.connect(self._mark_dirty)
        for sp in (self.edit_track_num, self.edit_track_tot, self.edit_disc_num, self.edit_disc_tot):
            sp.valueChanged.connect(self._mark_dirty)
        self.edit_comment.textChanged.connect(self._mark_dirty)

        form.addRow("标题", self.edit_title)
        form.addRow("艺术家", self.edit_artists)
        form.addRow("作曲", self.edit_composers)
        form.addRow("专辑", self.edit_album)
        form.addRow("专辑艺术家", self.edit_album_artists)
        form.addRow("曲目号", track_row)
        form.addRow("碟号", disc_row)
        form.addRow("年份", self.edit_year)
        form.addRow("流派", self.edit_genres)
        form.addRow("备注", self.edit_comment)

        scroll.setWidget(w)
        self.tabs.addTab(scroll, "元数据")

    @staticmethod
    def _opt_spin(max_val: int) -> QSpinBox:
        sp = QSpinBox()
        sp.setRange(0, max_val)
        sp.setSpecialValueText("—")
        sp.setMinimumWidth(68)
        return sp

    # ---- Lyrics Tab (zero-overflow compact toolbar) ----
    def _build_lyrics_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(5)

        import_btn = QPushButton(" 导入")
        import_btn.setIcon(make_icon("file_import", "#cbd5e1", 13))
        import_btn.setToolTip("导入 .lrc 或纯文本歌词文件")
        import_btn.clicked.connect(self._on_import_lyrics_file)

        search_lyr_btn = QPushButton(" 搜词")
        search_lyr_btn.setIcon(make_icon("sparkles", "#93c5fd", 13))
        search_lyr_btn.setToolTip("在线搜索歌词与翻译")
        search_lyr_btn.clicked.connect(self._on_scrape_lyrics)

        more_btn = QToolButton()
        more_btn.setIcon(make_icon("more_horizontal", "#cbd5e1", 14))
        more_btn.setToolTip("更多歌词工具")
        more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more_btn.setFixedSize(28, 28)
        more_menu = QMenu(more_btn)
        act_paste = more_menu.addAction(make_icon("copy", "#cbd5e1", 13), "粘贴 LRC 文本...")
        act_paste.triggered.connect(self._on_paste_lrc)
        act_shift = more_menu.addAction(make_icon("clock", "#cbd5e1", 13), "时间轴整体偏移...")
        act_shift.triggered.connect(self._on_shift_timestamps)
        more_menu.addSeparator()
        act_clear = more_menu.addAction(make_icon("trash", "#f87171", 13), "清空全部歌词")
        act_clear.triggered.connect(self._on_clear_lyrics)
        more_btn.setMenu(more_menu)

        self.ruby_col_btn = QPushButton("注音")
        self.ruby_col_btn.setCheckable(True)
        self.ruby_col_btn.setChecked(False)
        self.ruby_col_btn.setToolTip("显示/隐藏注音列（{漢字|かな}），空行自动预填原文")
        self.ruby_col_btn.toggled.connect(self._on_ruby_col_toggled)

        add_btn = QPushButton()
        add_btn.setObjectName("iconBtn")
        add_btn.setIcon(make_icon("plus", "#cbd5e1", 14))
        add_btn.setToolTip("添加歌词行")
        add_btn.setFixedSize(26, 26)
        add_btn.clicked.connect(self._add_lyric_row)

        del_btn = QPushButton()
        del_btn.setObjectName("iconBtn")
        del_btn.setIcon(make_icon("trash", "#e88995", 14))
        del_btn.setToolTip("删除选中行")
        del_btn.setFixedSize(26, 26)
        del_btn.clicked.connect(self._delete_lyric_row)

        self.lyrics_more_btn = more_btn

        bar.addWidget(import_btn)
        bar.addWidget(search_lyr_btn)
        bar.addWidget(self.ruby_col_btn)
        bar.addWidget(more_btn)
        bar.addStretch(1)
        bar.addWidget(add_btn)
        bar.addWidget(del_btn)
        layout.addLayout(bar)

        lang_bar = QHBoxLayout()
        lang_bar.setSpacing(6)
        doc_lang_lbl = QLabel("原文语言")
        doc_lang_lbl.setObjectName("mutedText")
        self.doc_lang_combo = QComboBox()
        self.doc_lang_combo.setEditable(True)
        self.doc_lang_combo.addItems(["", "ja", "zh", "en", "ko"])
        self.doc_lang_combo.setCurrentText("")
        self.doc_lang_combo.setFixedWidth(72)
        self.doc_lang_combo.setToolTip(
            "歌词原文 ISO 639 语言代码（如 ja / zh / en），用于 MP3 USLT 与 TTML xml:lang"
        )
        self.doc_lang_combo.currentTextChanged.connect(self._on_doc_lang_changed)

        lang_lbl = QLabel("译文语言")
        lang_lbl.setObjectName("mutedText")
        self.trans_lang_combo = QComboBox()
        self.trans_lang_combo.setEditable(True)
        self.trans_lang_combo.addItems(["zh", "en", "ja", "ko", "trans"])
        self.trans_lang_combo.setCurrentText("zh")
        self.trans_lang_combo.setFixedWidth(72)
        self.trans_lang_combo.currentTextChanged.connect(self._on_trans_lang_changed)

        lang_bar.addWidget(doc_lang_lbl)
        lang_bar.addWidget(self.doc_lang_combo)
        lang_bar.addSpacing(8)
        lang_bar.addWidget(lang_lbl)
        lang_bar.addWidget(self.trans_lang_combo)
        lang_bar.addStretch(1)
        layout.addLayout(lang_bar)

        self.ruby_warn_lbl = QLabel("")
        self.ruby_warn_lbl.setObjectName("warnText")
        self.ruby_warn_lbl.setWordWrap(True)
        self.ruby_warn_lbl.setVisible(False)
        layout.addWidget(self.ruby_warn_lbl)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.lyrics_table = QTableWidget(0, 4)
        self.lyrics_table.setHorizontalHeaderLabels(["时间", "原文", "译文", "注音"])
        hdr = self.lyrics_table.horizontalHeader()
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.lyrics_table.setColumnWidth(0, 86)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.lyrics_table.setColumnHidden(3, True)
        self.lyrics_table.verticalHeader().setVisible(False)
        self.lyrics_table.verticalHeader().setDefaultSectionSize(32)
        self.lyrics_table.setAlternatingRowColors(True)
        self.lyrics_table.cellChanged.connect(self._on_lyrics_cell_changed)
        splitter.addWidget(self.lyrics_table)

        preview_wrap = QWidget()
        pl = QVBoxLayout(preview_wrap)
        pl.setContentsMargins(0, 6, 0, 0)
        pl.setSpacing(6)
        ph = QHBoxLayout()
        ph.setSpacing(6)
        p_lbl = QLabel("歌词预览")
        p_lbl.setObjectName("cardTitle")
        self.preview_fmt_combo = QComboBox()
        self.preview_fmt_combo.addItem("LRC", "lrc")
        self.preview_fmt_combo.addItem("ELRC", "elrc")
        self.preview_fmt_combo.addItem("TTML", "ttml")
        self.preview_fmt_combo.setFixedWidth(70)
        self.preview_fmt_combo.currentIndexChanged.connect(lambda _i: self._refresh_lyrics_preview())
        self.preview_trans_chk = QCheckBox("译文")
        self.preview_trans_chk.setChecked(True)
        self.preview_trans_chk.toggled.connect(lambda _v: self._refresh_lyrics_preview())
        self.preview_layout_combo = QComboBox()
        self.preview_layout_combo.addItem("同轴分行", "same_ts")
        self.preview_layout_combo.addItem("单行拼接", "inline")
        self.preview_layout_combo.setMinimumWidth(84)
        self.preview_layout_combo.currentIndexChanged.connect(lambda _i: self._refresh_lyrics_preview())
        self.preview_ruby_combo = QComboBox()
        self.preview_ruby_combo.addItem("无注音", "none")
        self.preview_ruby_combo.addItem("行内", "inline")
        self.preview_ruby_combo.addItem("独立假名行", "separate_line")
        self.preview_ruby_combo.addItem("仅假名", "reading_only")
        self.preview_ruby_combo.setMinimumWidth(90)
        self.preview_ruby_combo.currentIndexChanged.connect(lambda _i: self._refresh_lyrics_preview())
        self.preview_ruby_tpl_combo = QComboBox()
        self.preview_ruby_tpl_combo.setEditable(True)
        for _label, tpl_val in RUBY_TEMPLATE_PRESETS:
            self.preview_ruby_tpl_combo.addItem(tpl_val, tpl_val)
        self.preview_ruby_tpl_combo.setCurrentText(DEFAULT_RUBY_TEMPLATE)
        self.preview_ruby_tpl_combo.setMinimumWidth(120)
        self.preview_ruby_tpl_combo.setToolTip("行内注音模板，支持 {base} 与 {reading}")
        self.preview_ruby_tpl_combo.currentTextChanged.connect(lambda _t: self._refresh_lyrics_preview())
        ph.addWidget(p_lbl)
        ph.addWidget(self.preview_fmt_combo)
        ph.addStretch(1)
        ph.addWidget(self.preview_trans_chk)
        ph.addWidget(self.preview_layout_combo)
        ph.addWidget(self.preview_ruby_combo)
        ph.addWidget(self.preview_ruby_tpl_combo)
        pl.addLayout(ph)

        self.lyrics_preview = QPlainTextEdit()
        self.lyrics_preview.setObjectName("monoEdit")
        self.lyrics_preview.setReadOnly(True)
        self.lyrics_preview.setPlaceholderText("同步歌词导出预览（LRC / ELRC / TTML）...")
        pl.addWidget(self.lyrics_preview, 1)
        splitter.addWidget(preview_wrap)
        splitter.setSizes([280, 185])
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        self.tabs.addTab(w, "歌词与翻译")

    # ---- File & Export Tab (structured cards) ----
    def _build_file_tab(self) -> None:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        w = QWidget()
        w.setMinimumWidth(0)
        layout = QVBoxLayout(w)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        # Card 1: File info
        info_card = QWidget()
        info_card.setObjectName("panelCard")
        il = QVBoxLayout(info_card)
        il.setContentsMargins(14, 12, 14, 12)
        il.setSpacing(8)

        info_hdr = QHBoxLayout()
        info_title = QLabel("文件信息")
        info_title.setObjectName("cardTitle")
        self.file_status_pill = QLabel("正常（只读）")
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

        self.fi_source = _kv(0, "本地目录")
        self.fi_relpath = _kv(1, "相对路径", mono=True)
        self.fi_fullpath = _kv(2, "完整路径", mono=True)
        self.fi_size = _kv(3, "文件大小", mono=True)
        self.fi_track_id = _kv(4, "Track ID", mono=True)
        self.fi_hash = _kv(5, "指纹", mono=True)
        il.addLayout(grid)

        path_acts = QHBoxLayout()
        path_acts.setSpacing(6)
        self.open_folder_btn = QPushButton(" 打开所在文件夹")
        self.open_folder_btn.setIcon(make_icon("folder_open", "#cbd5e1", 13))
        self.open_folder_btn.clicked.connect(self._on_open_folder)
        self.copy_path_btn = QPushButton(" 复制路径")
        self.copy_path_btn.setIcon(make_icon("copy", "#cbd5e1", 13))
        self.copy_path_btn.clicked.connect(self._on_copy_path)
        path_acts.addWidget(self.open_folder_btn)
        path_acts.addWidget(self.copy_path_btn)
        path_acts.addStretch(1)
        il.addLayout(path_acts)
        layout.addWidget(info_card)

        # Card 2: Loudness
        loud_card = QWidget()
        loud_card.setObjectName("panelCard")
        ll = QVBoxLayout(loud_card)
        ll.setContentsMargins(14, 12, 14, 12)
        ll.setSpacing(8)
        lt = QLabel("响度信息")
        lt.setObjectName("cardTitle")
        ll.addWidget(lt)

        self.loud_metrics_row = QHBoxLayout()
        self.loud_metrics_row.setSpacing(8)
        self.lm_lufs_val, lufs_box = self._metric_chip("综合响度 (LUFS)")
        self.lm_tp_val, tp_box = self._metric_chip("真峰值 (dBTP)")
        self.lm_rg_val, rg_box = self._metric_chip("ReplayGain 2.0")
        self.loud_metrics_row.addWidget(lufs_box, 1)
        self.loud_metrics_row.addWidget(tp_box, 1)
        self.loud_metrics_row.addWidget(rg_box, 1)
        ll.addLayout(self.loud_metrics_row)
        self.loud_hint = QLabel("尚未测量响度，导出时将按所选配置自动计算。")
        self.loud_hint.setObjectName("mutedText")
        ll.addWidget(self.loud_hint)
        layout.addWidget(loud_card)

        # Card 3: Single-track export
        exp_card = QWidget()
        exp_card.setObjectName("panelCard")
        el = QVBoxLayout(exp_card)
        el.setContentsMargins(14, 12, 14, 12)
        el.setSpacing(8)
        et = QLabel("单曲导出")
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
        exp_btn = QPushButton(" 导出此曲目")
        exp_btn.setObjectName("primaryBtn")
        exp_btn.setIcon(make_icon("download", "#ffffff", 13))
        exp_btn.clicked.connect(self._on_export_single)
        exp_row.addWidget(self.profile_combo, 1)
        exp_row.addWidget(exp_btn)
        el.addLayout(exp_row)
        layout.addWidget(exp_card)

        layout.addStretch(1)

        # Danger Zone (visually separated at bottom)
        danger_card = QWidget()
        danger_card.setObjectName("dangerCard")
        dl = QHBoxLayout(danger_card)
        dl.setContentsMargins(14, 10, 14, 10)
        dl.setSpacing(10)
        d_txt = QVBoxLayout()
        d_txt.setSpacing(2)
        d_t = QLabel("从工作库移除")
        d_t.setStyleSheet("color: #f8a5ae; font-weight: 600; font-size: 12px;")
        d_s = QLabel("仅删除元数据与歌词记录，不会删除原音频文件")
        d_s.setStyleSheet("color: #a8838a; font-size: 11px;")
        d_txt.addWidget(d_t)
        d_txt.addWidget(d_s)
        rm_btn = QPushButton("移除记录")
        rm_btn.setObjectName("dangerGhostBtn")
        rm_btn.clicked.connect(self._on_remove_record)
        dl.addLayout(d_txt, 1)
        dl.addWidget(rm_btn)
        layout.addWidget(danger_card)

        scroll.setWidget(w)
        self.tabs.addTab(scroll, "文件与导出")

    @staticmethod
    def _metric_chip(label: str) -> tuple[QLabel, QFrame]:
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

    # ---- Multi-select Summary Page (Page 2) ----
    def _build_multi_select_page(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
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
        self.multi_title = QLabel("已选中 0 首曲目")
        self.multi_title.setStyleSheet("font-size: 16px; font-weight: 700; color: #f4f7fc;")
        self.multi_sub = QLabel("可执行批量刮削、导出或从工作库移除操作")
        self.multi_sub.setObjectName("mutedText")
        title_col.addWidget(self.multi_title)
        title_col.addWidget(self.multi_sub)
        hdr.addWidget(icon_box)
        hdr.addLayout(title_col, 1)
        layout.addLayout(hdr)

        stats_grid = QGridLayout()
        stats_grid.setSpacing(8)
        self.ms_dur_val, c1 = self._metric_chip("总时长")
        self.ms_no_cover_val, c2 = self._metric_chip("缺少封面")
        self.ms_no_lyr_val, c3 = self._metric_chip("缺少歌词")
        self.ms_missing_val, c4 = self._metric_chip("原件缺失")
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
        at = QLabel("批量操作")
        at.setObjectName("cardTitle")
        al.addWidget(at)

        self.ms_scrape_btn = QPushButton(" 批量刮削选中曲目（安全补齐）")
        self.ms_scrape_btn.setObjectName("primaryBtn")
        self.ms_scrape_btn.setIcon(make_icon("sparkles", "#ffffff", 14))
        self.ms_scrape_btn.setFixedHeight(34)
        self.ms_scrape_btn.clicked.connect(lambda: self.batch_scrape_requested.emit(list(self._multi_ids)))

        self.ms_export_btn = QPushButton(" 导出选中曲目...")
        self.ms_export_btn.setIcon(make_icon("download", "#cbd5e1", 14))
        self.ms_export_btn.setFixedHeight(34)
        self.ms_export_btn.clicked.connect(lambda: self.batch_export_requested.emit(list(self._multi_ids)))

        self.ms_clear_btn = QPushButton(" 取消选择")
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
        d_lbl = QLabel("批量从工作库移除（不删除原文件）")
        d_lbl.setStyleSheet("color: #e89da5; font-size: 12px;")
        ms_rm_btn = QPushButton("批量移除")
        ms_rm_btn.setObjectName("dangerGhostBtn")
        ms_rm_btn.clicked.connect(lambda: self.batch_remove_requested.emit(list(self._multi_ids)))
        dl.addWidget(d_lbl, 1)
        dl.addWidget(ms_rm_btn)
        layout.addWidget(danger_card)

        self.stack.addWidget(page)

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
        self._multi_ids = []
        self._pending_cover_bytes = None
        self._cover_cleared = False
        self._set_dirty(False)
        self.stack.setCurrentIndex(0)

    def show_multi_selection(self, workspace: Workspace, track_ids: list[str]) -> None:
        """Switch inspector to the multi-select summary panel."""
        self._workspace = workspace
        self._multi_ids = list(track_ids)
        self._meta = None
        self._lyrics = None
        self._set_dirty(False)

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

        self.multi_title.setText(f"已选中 {len(track_ids)} 首曲目")
        self.ms_dur_val.setText(format_duration(total_ms) if total_ms > 0 else "--:--")
        self.ms_no_cover_val.setText(str(no_cover))
        self.ms_no_lyrics_val_safe(no_lyrics)
        self.ms_missing_val.setText(str(missing_src))
        self.ms_missing_val.setStyleSheet("color: #f87171;" if missing_src > 0 else "color: #eef2fa;")
        self.stack.setCurrentIndex(2)

    def ms_no_lyrics_val_safe(self, count: int) -> None:
        self.ms_no_lyr_val.setText(str(count))

    def confirm_discard_if_dirty(self) -> bool:
        """Return True if it is safe to leave the current track."""
        if not self._dirty:
            return True
        ans = QMessageBox.question(
            self,
            "未保存的修改",
            "当前曲目有未保存的修改，是否保存或放弃？",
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
        self._multi_ids = []
        self._meta = workspace.load_track_meta(track_id)
        self._lyrics = workspace.load_lyrics(track_id)
        self._pending_cover_bytes = None
        self._cover_cleared = False
        self._populate_all()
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

        try:
            doc = self._collect_lyrics_doc(lang=self._active_trans_lang, strict=True)
        except ValueError as exc:
            self.ruby_col_btn.setChecked(True)
            QMessageBox.warning(self, "歌词注音校验失败", str(exc))
            return False

        self._workspace.save_track_meta(meta)
        self._workspace.save_lyrics(meta.track_id, doc)
        self._lyrics = doc
        self._pending_cover_bytes = None
        self._cover_cleared = False
        self._update_header(meta)
        self._populate_file_info(meta)
        self._set_dirty(False)
        self.track_saved.emit(meta.track_id)
        return True

    # ---- Internals ----
    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        if dirty:
            self.dirty_label.setText("● 有未保存修改")
            self.dirty_label.setObjectName("dirtyBadge")
        else:
            self.dirty_label.setText("已同步保存")
            self.dirty_label.setObjectName("savedBadge")
        self.dirty_label.style().unpolish(self.dirty_label)
        self.dirty_label.style().polish(self.dirty_label)
        self.revert_btn.setEnabled(dirty)
        self.save_btn.setEnabled(dirty)

    def _mark_dirty(self, *_args: object) -> None:
        if not self._loading:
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
        self.hdr_artist.setText(" / ".join(meta.artists) if meta.artists else "未知艺术家")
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
            pills.append(("原件缺失", "statusErrPill"))
        for idx, (txt, obj_name) in enumerate(pills):
            lbl = QLabel(txt)
            lbl.setObjectName(obj_name)
            self.tech_pills_row.insertWidget(idx, lbl)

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

            existing_langs: list[str] = []
            for ln in self._lyrics.lines:
                for k in ln.translations.keys():
                    if k not in existing_langs:
                        existing_langs.append(k)
            if existing_langs:
                lang = existing_langs[0]
                if self.trans_lang_combo.findText(lang) < 0:
                    self.trans_lang_combo.addItem(lang)
                self.trans_lang_combo.setCurrentText(lang)
                self._active_trans_lang = lang
            else:
                self._active_trans_lang = self.trans_lang_combo.currentText().strip() or "zh"

            doc_lang = self._lyrics.lang.strip()
            if doc_lang and self.doc_lang_combo.findText(doc_lang) < 0:
                self.doc_lang_combo.addItem(doc_lang)
            self.doc_lang_combo.setCurrentText(doc_lang)

            has_ruby = any(bool(ln.ruby) for ln in self._lyrics.lines)
            self.ruby_col_btn.setChecked(has_ruby)
            self.lyrics_table.setColumnHidden(3, not has_ruby)
            ruby_idx = self.preview_ruby_combo.findData("inline" if has_ruby else "none")
            if ruby_idx >= 0:
                self.preview_ruby_combo.setCurrentIndex(ruby_idx)

            self._populate_lyrics_table(self._lyrics)
            if has_ruby:
                self._prefill_empty_ruby_cells()
            self._populate_file_info(meta)
        finally:
            self._loading = False
        self._set_dirty(False)

    def _populate_lyrics_table(self, doc: LyricsDocument) -> None:
        lang = self._active_trans_lang or "zh"
        mono = QFont("Cascadia Code", 10)
        mono.setStyleHint(QFont.StyleHint.Monospace)
        self.lyrics_table.blockSignals(True)
        self.lyrics_table.setRowCount(0)
        for line in doc.lines:
            r = self.lyrics_table.rowCount()
            self.lyrics_table.insertRow(r)
            ts_item = QTableWidgetItem(format_lyric_ts(line.start_ms))
            ts_item.setFont(mono)
            ts_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            ts_item.setData(
                Qt.ItemDataRole.UserRole,
                {
                    "end_ms": line.end_ms,
                    "translations": dict(line.translations),
                    "words": [w.model_dump() for w in line.words],
                },
            )
            txt_item = QTableWidgetItem(line.text)
            txt_item.setData(Qt.ItemDataRole.UserRole, line.text)
            self.lyrics_table.setItem(r, 0, ts_item)
            self.lyrics_table.setItem(r, 1, txt_item)
            self.lyrics_table.setItem(r, 2, QTableWidgetItem(line.translations.get(lang, "")))
            ruby_val = line.ruby or (line.text if self.ruby_col_btn.isChecked() else "")
            self.lyrics_table.setItem(r, 3, QTableWidgetItem(ruby_val))
        self.lyrics_table.blockSignals(False)
        self._refresh_lyrics_preview()

    def _prefill_empty_ruby_cells(self) -> None:
        """Prefill blank ruby cells with the row's base text without marking dirty."""
        self.lyrics_table.blockSignals(True)
        try:
            for r in range(self.lyrics_table.rowCount()):
                txt_item = self.lyrics_table.item(r, 1)
                txt = (txt_item.text() if txt_item else "").strip()
                if not txt:
                    continue
                ruby_item = self.lyrics_table.item(r, 3)
                if ruby_item is None:
                    self.lyrics_table.setItem(r, 3, QTableWidgetItem(txt))
                elif not ruby_item.text().strip():
                    ruby_item.setText(txt)
        finally:
            self.lyrics_table.blockSignals(False)

    def _collect_lyrics_doc(self, lang: str | None = None, *, strict: bool = True) -> LyricsDocument:
        use_lang = (lang or self._active_trans_lang or "zh").strip() or "trans"
        prev_origin = self._lyrics.origin if self._lyrics else ""
        doc_lang = self.doc_lang_combo.currentText().strip()
        lines: list[LyricLine] = []
        mismatches: list[str] = []
        for r in range(self.lyrics_table.rowCount()):
            ts_item = self.lyrics_table.item(r, 0)
            txt_item = self.lyrics_table.item(r, 1)
            tr_item = self.lyrics_table.item(r, 2)
            ruby_item = self.lyrics_table.item(r, 3)
            txt = (txt_item.text() if txt_item else "").strip()
            if not txt:
                continue
            ts = parse_lyric_ts(ts_item.text() if ts_item else "0")
            meta_payload = ts_item.data(Qt.ItemDataRole.UserRole) if ts_item else None
            end_ms: int | None = None
            existing_trans: dict[str, str] = {}
            existing_words: list[LyricWord] = []
            if isinstance(meta_payload, dict):
                raw_end = meta_payload.get("end_ms")
                if isinstance(raw_end, int):
                    end_ms = raw_end
                raw_tr = meta_payload.get("translations")
                if isinstance(raw_tr, dict):
                    existing_trans = {str(k): str(v) for k, v in raw_tr.items()}
                raw_words = meta_payload.get("words")
                if isinstance(raw_words, list) and raw_words:
                    try:
                        cand_words = [LyricWord.model_validate(w) for w in raw_words]
                        if "".join(w.text for w in cand_words) == txt:
                            existing_words = cand_words
                    except ValueError:
                        existing_words = []
            tr = (tr_item.text() if tr_item else "").strip()
            if tr:
                existing_trans[use_lang] = tr
            else:
                existing_trans.pop(use_lang, None)

            ruby_raw = (ruby_item.text() if ruby_item else "").strip()
            if not ruby_raw or (ruby_raw == txt and not has_ruby_markup(ruby_raw)):
                ruby_val: str | None = None
            else:
                ruby_val = ruby_raw
            if ruby_val is not None and strip_ruby(ruby_val) != txt:
                mismatches.append(f"第 {r + 1} 行注音底文「{strip_ruby(ruby_val)}」与原文「{txt}」不一致")
                if strict:
                    raise ValueError("\n".join(mismatches))
                lines.append(
                    LyricLine.model_construct(
                        start_ms=ts,
                        end_ms=end_ms,
                        text=txt,
                        ruby=ruby_val,
                        words=existing_words,
                        translations=existing_trans,
                    )
                )
            else:
                lines.append(
                    LyricLine(
                        start_ms=ts,
                        end_ms=end_ms,
                        text=txt,
                        ruby=ruby_val,
                        words=existing_words,
                        translations=existing_trans,
                    )
                )
        lines.sort(key=lambda x: x.start_ms)
        if not strict:
            if mismatches:
                self.ruby_warn_lbl.setText(
                    mismatches[0] + (f"（共 {len(mismatches)} 行）" if len(mismatches) > 1 else "")
                )
                self.ruby_warn_lbl.setVisible(True)
            else:
                self.ruby_warn_lbl.setText("")
                self.ruby_warn_lbl.setVisible(False)
            return LyricsDocument.model_construct(
                schema_version=2,
                lang=doc_lang,
                origin=prev_origin,
                lines=lines,
            )
        return LyricsDocument(lang=doc_lang, origin=prev_origin, lines=lines)

    def _refresh_lyrics_preview(self) -> None:
        lang = self._active_trans_lang or "zh"
        fmt_mode = str(self.preview_fmt_combo.currentData() or "lrc")
        is_ttml = fmt_mode == "ttml"
        include_trans = self.preview_trans_chk.isChecked()
        layout_mode = str(self.preview_layout_combo.currentData() or "same_ts")
        ruby_mode = str(self.preview_ruby_combo.currentData() or "none")
        ruby_tpl = self.preview_ruby_tpl_combo.currentText().strip() or DEFAULT_RUBY_TEMPLATE
        is_inline_ruby = ruby_mode == "inline"
        self.preview_ruby_tpl_combo.setEnabled(is_inline_ruby and not is_ttml)
        self.preview_ruby_tpl_combo.setVisible(is_inline_ruby and not is_ttml)
        self.preview_layout_combo.setEnabled(
            (not is_ttml) and (include_trans or ruby_mode == "separate_line")
        )

        doc = self._collect_lyrics_doc(lang=lang, strict=False)
        if is_inline_ruby and not is_ttml:
            try:
                validate_ruby_template(ruby_tpl)
            except ValueError as exc:
                self.ruby_warn_lbl.setText(f"注音模板无效：{exc}")
                self.ruby_warn_lbl.setVisible(True)
                self.lyrics_preview.setPlainText("")
                return
        duration_ms = self._meta.source.duration_ms if self._meta else None
        self.lyrics_preview.setPlainText(
            compile_lyrics(
                doc,
                fmt=cast(LyricsFormat, fmt_mode),
                trans_lang=lang,
                layout=cast(LyricsLayout, layout_mode),
                include_translation=include_trans,
                ruby_mode=cast(LyricsRubyMode, ruby_mode),
                ruby_template=ruby_tpl,
                duration_ms=duration_ms,
            )
        )

    def _populate_file_info(self, meta: TrackMeta) -> None:
        assert self._workspace is not None
        src = self._workspace.get_source(meta.source.source_id)
        full = self._workspace.resolve_source_file(meta)
        self.fi_source.setText(src.name if src else meta.source.source_id)
        rel_disp = meta.source.rel_path.replace("\\", "\\\u200b").replace("/", "/\u200b")
        full_raw = str(full) if full else "目录已移除"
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
            self.file_status_pill.setText("原件缺失（记录已保留）")
            self.file_status_pill.setObjectName("statusErrPill")
        else:
            self.file_status_pill.setText("正常（只读）")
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

    def _on_ruby_col_toggled(self, checked: bool) -> None:
        self.lyrics_table.setColumnHidden(3, not checked)
        if checked:
            self._prefill_empty_ruby_cells()

    def _on_doc_lang_changed(self, _new_lang: str) -> None:
        if self._loading:
            return
        self._refresh_lyrics_preview()
        self._mark_dirty()

    def _on_trans_lang_changed(self, new_lang: str) -> None:
        if self._loading or self._lyrics is None:
            self._active_trans_lang = new_lang.strip() or "zh"
            return
        # Flush unsaved edits into self._lyrics BEFORE switching language view
        self._lyrics = self._collect_lyrics_doc(lang=self._active_trans_lang, strict=False)
        self._active_trans_lang = new_lang.strip() or "zh"
        self._populate_lyrics_table(self._lyrics)

    def _on_lyrics_cell_changed(self, row: int, col: int) -> None:
        if self._loading:
            return
        if col == 1:
            txt_item = self.lyrics_table.item(row, 1)
            ruby_item = self.lyrics_table.item(row, 3)
            new_txt = (txt_item.text() if txt_item else "").strip()
            old_txt = str(txt_item.data(Qt.ItemDataRole.UserRole) or "") if txt_item else ""
            if txt_item is not None:
                self.lyrics_table.blockSignals(True)
                txt_item.setData(Qt.ItemDataRole.UserRole, new_txt)
                if self.ruby_col_btn.isChecked() and new_txt:
                    cur_ruby = (ruby_item.text() if ruby_item else "").strip()
                    if not cur_ruby or (cur_ruby == old_txt and not has_ruby_markup(cur_ruby)):
                        if ruby_item is None:
                            self.lyrics_table.setItem(row, 3, QTableWidgetItem(new_txt))
                        else:
                            ruby_item.setText(new_txt)
                self.lyrics_table.blockSignals(False)
        self._refresh_lyrics_preview()
        self._mark_dirty()

    def _on_import_lyrics_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入歌词文件", "", "Lyrics (*.lrc *.txt)")
        if not path:
            return
        lang = self._active_trans_lang or "zh"
        doc = parse_lrc(
            read_text_with_fallback(Path(path)),
            origin=f"lrc:{Path(path).name}",
            default_trans_lang=lang,
        )
        self._lyrics = doc
        self._populate_lyrics_table(doc)
        self._mark_dirty()

    def _on_paste_lrc(self) -> None:
        text, ok = QInputDialog.getMultiLineText(self, "粘贴 LRC 文本", "支持标准 [mm:ss.xx] 或纯文本歌词：")
        if not ok or not text.strip():
            return
        lang = self._active_trans_lang or "zh"
        doc = parse_lrc(text, origin="paste", default_trans_lang=lang)
        self._lyrics = doc
        self._populate_lyrics_table(doc)
        self._mark_dirty()

    def _on_shift_timestamps(self) -> None:
        offset_ms, ok = QInputDialog.getInt(
            self,
            "时间轴整体偏移",
            "偏移毫秒数（正数延后，负数提前）：",
            0,
            -600_000,
            600_000,
            100,
        )
        if not ok or offset_ms == 0:
            return
        doc = self._collect_lyrics_doc(lang=self._active_trans_lang, strict=False)
        for ln in doc.lines:
            ln.start_ms = max(0, ln.start_ms + offset_ms)
        self._lyrics = doc
        self._populate_lyrics_table(doc)
        self._mark_dirty()

    def _on_clear_lyrics(self) -> None:
        if self.lyrics_table.rowCount() == 0:
            return
        ans = QMessageBox.question(
            self,
            "清空歌词",
            "确定清空当前曲目的全部歌词行吗？（点击「保存修改」后生效）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._lyrics = LyricsDocument(origin="cleared", lines=[])
        self._populate_lyrics_table(self._lyrics)
        self._mark_dirty()

    def _add_lyric_row(self) -> None:
        mono = QFont("Cascadia Code", 10)
        mono.setStyleHint(QFont.StyleHint.Monospace)
        r = self.lyrics_table.rowCount()
        self.lyrics_table.insertRow(r)
        ts_item = QTableWidgetItem("00:00.00")
        ts_item.setFont(mono)
        ts_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        ts_item.setData(Qt.ItemDataRole.UserRole, {"end_ms": None, "translations": {}, "words": []})
        txt_item = QTableWidgetItem("")
        txt_item.setData(Qt.ItemDataRole.UserRole, "")
        self.lyrics_table.setItem(r, 0, ts_item)
        self.lyrics_table.setItem(r, 1, txt_item)
        self.lyrics_table.setItem(r, 2, QTableWidgetItem(""))
        self.lyrics_table.setItem(r, 3, QTableWidgetItem(""))
        self.lyrics_table.setCurrentCell(r, 1)
        self._mark_dirty()

    def _delete_lyric_row(self) -> None:
        row = self.lyrics_table.currentRow()
        if row >= 0:
            self.lyrics_table.removeRow(row)
            self._refresh_lyrics_preview()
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
