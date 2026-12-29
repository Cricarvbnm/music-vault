"""Main PySide6 window for music-vault."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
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

from ..audio.exporter import build_all, build_track
from ..audio.lyrics import compile_lrc, merge_lrc_with_translation, parse_lrc, read_text_with_fallback
from ..core.cache_db import LocalCacheDB
from ..core.library import SUPPORTED_AUDIO_EXTS, MusicLibrary
from ..core.models import LyricLine, LyricsDocument, TrackMeta
from ..core.utils import get_local_cache_dir
from ..providers.base import LyricsCandidate, LyricsQuery, MetadataCandidate, MetadataQuery
from ..providers.engine import ProviderEngine
from .settings_dialog import SettingsDialog
from .workers import WorkerThread


def _app_state_path() -> Path:
    d = get_local_cache_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "app.json"


class ImportDirectoryDialog(QDialog):
    """Generic dialog for scanning and importing any music folder into a collection."""

    def __init__(self, collections: list[str], default_collection: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("导入文件夹")
        self.resize(520, 210)
        layout = QVBoxLayout(self)
        form = QFormLayout()

        path_row = QHBoxLayout()
        self.dir_edit = QLineEdit()
        self.dir_edit.setPlaceholderText("选择包含 .mp3 / .flac 文件的文件夹...")
        browse_btn = QPushButton("浏览...")
        browse_btn.clicked.connect(self._browse)
        path_row.addWidget(self.dir_edit, 1)
        path_row.addWidget(browse_btn)
        form.addRow("源文件夹:", path_row)

        self.col_combo = QComboBox()
        self.col_combo.addItems(collections)
        if default_collection in collections:
            self.col_combo.setCurrentText(default_collection)
        form.addRow("目标分组:", self.col_combo)

        self.mode_combo = QComboBox()
        self.mode_combo.addItem("复制到库内 (managed)", "managed")
        self.mode_combo.addItem("只读引用原路径 (external_ref)", "external_ref")
        form.addRow("导入模式:", self.mode_combo)

        self.recursive_chk = QCheckBox("递归扫描子文件夹")
        form.addRow("扫描选项:", self.recursive_chk)

        layout.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择音频文件夹")
        if chosen:
            self.dir_edit.setText(chosen)

    def _on_accept(self) -> None:
        p = Path(self.dir_edit.text().strip())
        if not self.dir_edit.text().strip() or not p.is_dir():
            QMessageBox.warning(self, "路径无效", "请选择一个存在的文件夹。")
            return
        self.accept()

    def values(self) -> tuple[Path, str, str, bool]:
        return (
            Path(self.dir_edit.text().strip()),
            self.col_combo.currentText(),
            str(self.mode_combo.currentData()),
            self.recursive_chk.isChecked(),
        )


class MainWindow(QMainWindow):
    def __init__(self, initial_library: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle("music-vault — 声明式音乐库与导出编译器")
        self.resize(1380, 860)
        self.setAcceptDrops(True)

        self.cache_db = LocalCacheDB()
        self.library: MusicLibrary | None = None
        self.engine: ProviderEngine | None = None
        self.current_track_id: str | None = None
        self.current_meta: TrackMeta | None = None
        self.meta_candidates: list[MetadataCandidate] = []
        self.meta_by_provider: dict[str, list[MetadataCandidate]] = {}
        self.lyrics_candidates: list[LyricsCandidate] = []
        self._workers: list[WorkerThread] = []

        self._build_ui()

        target = initial_library or self._load_last_library()
        if target and (target / "library.json").is_file():
            self.open_library(target)
        else:
            self.statusBar().showMessage("请打开或初始化一个音乐库目录（可拖入 .mp3/.flac 文件导入）")

    def _load_last_library(self) -> Path | None:
        p = _app_state_path()
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            val = data.get("last_library")
            return Path(val) if val else None
        except Exception:
            return None

    def _save_last_library(self, root: Path) -> None:
        _app_state_path().write_text(
            json.dumps({"last_library": str(root)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(10, 10, 10, 8)
        root_layout.setSpacing(8)

        # Top toolbar
        bar = QHBoxLayout()
        open_btn = QPushButton("打开 / 初始化库")
        open_btn.clicked.connect(self._on_open_or_init)
        import_btn = QPushButton("导入文件")
        import_btn.clicked.connect(self._on_import_files)
        import_dir_btn = QPushButton("导入文件夹")
        import_dir_btn.clicked.connect(self._on_import_directory)
        build_btn = QPushButton("构建导出")
        build_btn.setObjectName("primaryBtn")
        build_btn.clicked.connect(self._on_build_all)
        settings_btn = QPushButton("源规则与设置")
        settings_btn.clicked.connect(self._on_open_settings)

        bar.addWidget(open_btn)
        bar.addWidget(import_btn)
        bar.addWidget(import_dir_btn)
        bar.addWidget(build_btn)
        bar.addWidget(settings_btn)
        bar.addSpacing(12)

        self.col_filter = QComboBox()
        self.col_filter.addItems(["all"])
        self.col_filter.currentTextChanged.connect(self.refresh_track_list)
        self.chk_missing_lyrics = QCheckBox("缺歌词")
        self.chk_missing_lyrics.toggled.connect(self.refresh_track_list)
        self.chk_missing_cover = QCheckBox("缺封面")
        self.chk_missing_cover.toggled.connect(self.refresh_track_list)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索标题 / 作者 / 作曲 / 专辑...")
        self.search_edit.textChanged.connect(self.refresh_track_list)

        bar.addWidget(QLabel("分组:"))
        bar.addWidget(self.col_filter)
        bar.addWidget(self.chk_missing_lyrics)
        bar.addWidget(self.chk_missing_cover)
        bar.addWidget(self.search_edit, 1)
        root_layout.addLayout(bar)

        # Main splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)
        root_layout.addWidget(splitter, 1)

        # Left track table
        self.track_table = QTableWidget(0, 7)
        self.track_table.setHorizontalHeaderLabels(["标题", "作者", "作曲/P主", "专辑", "分组", "格式", "状态"])
        self.track_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.track_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.track_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.track_table.setAlternatingRowColors(True)
        hdr = self.track_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        self.track_table.itemSelectionChanged.connect(self._on_track_selected)
        splitter.addWidget(self.track_table)

        # Right inspector tabs
        self.tabs = QTabWidget()
        self._build_meta_tab()
        self._build_lyrics_tab()
        self._build_source_tab()
        splitter.addWidget(self.tabs)
        splitter.setSizes([640, 720])

        self.statusBar().showMessage("就绪")

    def _build_meta_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        top = QHBoxLayout()
        self.cover_label = QLabel("无封面")
        self.cover_label.setFixedSize(136, 136)
        self.cover_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover_label.setStyleSheet("border: 1px solid #323848; border-radius: 6px; background: #222631;")
        cover_col = QVBoxLayout()
        cover_col.addWidget(self.cover_label)
        pick_cov_btn = QPushButton("选择封面图片")
        pick_cov_btn.clicked.connect(self._on_pick_cover)
        cover_col.addWidget(pick_cov_btn)
        cover_col.addStretch(1)
        top.addLayout(cover_col)

        form = QFormLayout()
        self.edit_title = QLineEdit()
        self.edit_artists = QLineEdit()
        self.edit_artists.setPlaceholderText("多位作者用 ; 分隔")
        self.edit_composers = QLineEdit()
        self.edit_composers.setPlaceholderText("P主/作曲用 ; 分隔")
        self.edit_album = QLineEdit()
        self.edit_album_artists = QLineEdit()
        self.edit_year = QLineEdit()
        row_meta = QHBoxLayout()
        self.edit_collection = QComboBox()
        self.edit_status = QComboBox()
        self.edit_status.addItems(["raw", "auto", "verified"])
        self.edit_unindexed = QCheckBox("未上架(不强刮)")
        row_meta.addWidget(self.edit_collection)
        row_meta.addWidget(self.edit_status)
        row_meta.addWidget(self.edit_unindexed)

        form.addRow("标题:", self.edit_title)
        form.addRow("作者:", self.edit_artists)
        form.addRow("作曲/P主:", self.edit_composers)
        form.addRow("专辑:", self.edit_album)
        form.addRow("专辑艺术家:", self.edit_album_artists)
        form.addRow("年份:", self.edit_year)
        form.addRow("分组/状态:", row_meta)
        top.addLayout(form, 1)
        layout.addLayout(top)

        act_row = QHBoxLayout()
        lookup_btn = QPushButton("多源刮削候选")
        lookup_btn.clicked.connect(self._on_lookup_metadata)
        merge_btn = QPushButton("按规则智能合并")
        merge_btn.clicked.connect(self._on_smart_merge)
        apply_cand_btn = QPushButton("应用选中候选")
        apply_cand_btn.clicked.connect(self._on_apply_meta_candidate)
        save_btn = QPushButton("保存元数据")
        save_btn.setObjectName("primaryBtn")
        save_btn.clicked.connect(self._on_save_meta)
        act_row.addWidget(lookup_btn)
        act_row.addWidget(merge_btn)
        act_row.addWidget(apply_cand_btn)
        act_row.addStretch(1)
        act_row.addWidget(save_btn)
        layout.addLayout(act_row)

        self.meta_cand_table = QTableWidget(0, 6)
        self.meta_cand_table.setHorizontalHeaderLabels(["源", "标题", "作者", "作曲", "专辑", "年份"])
        self.meta_cand_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.meta_cand_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.meta_cand_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.meta_cand_table, 1)

        self.tabs.addTab(w, "元数据与多源匹配")

    def _build_lyrics_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        top = QHBoxLayout()
        fetch_btn = QPushButton("多源抓取歌词")
        fetch_btn.clicked.connect(self._on_fetch_lyrics)
        self.lyr_cand_combo = QComboBox()
        apply_lyr_btn = QPushButton("载入候选")
        apply_lyr_btn.clicked.connect(self._on_apply_lyrics_candidate)
        import_lrc_btn = QPushButton("导入本地 .lrc")
        import_lrc_btn.clicked.connect(self._on_import_local_lrc)
        save_lyr_btn = QPushButton("保存歌词")
        save_lyr_btn.setObjectName("primaryBtn")
        save_lyr_btn.clicked.connect(self._on_save_lyrics)

        top.addWidget(fetch_btn)
        top.addWidget(self.lyr_cand_combo, 1)
        top.addWidget(apply_lyr_btn)
        top.addWidget(import_lrc_btn)
        top.addWidget(save_lyr_btn)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.lyrics_table = QTableWidget(0, 3)
        self.lyrics_table.setHorizontalHeaderLabels(["时间 (ms)", "原文", "中文翻译"])
        self.lyrics_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.lyrics_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.lyrics_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.lyrics_table.cellChanged.connect(lambda *_: self._refresh_lyrics_preview())
        splitter.addWidget(self.lyrics_table)

        self.lyrics_preview = QPlainTextEdit()
        self.lyrics_preview.setReadOnly(True)
        self.lyrics_preview.setPlaceholderText("内嵌 SPL/LRC 预览...")
        splitter.addWidget(self.lyrics_preview)
        splitter.setSizes([380, 180])
        layout.addWidget(splitter, 1)

        self.tabs.addTab(w, "歌词与翻译")

    def _build_source_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        self.source_info_edit = QPlainTextEdit()
        self.source_info_edit.setReadOnly(True)
        layout.addWidget(self.source_info_edit, 1)

        row = QHBoxLayout()
        self.profile_combo = QComboBox()
        build_one_btn = QPushButton("构建当前曲目")
        build_one_btn.setObjectName("primaryBtn")
        build_one_btn.clicked.connect(self._on_build_current)
        row.addWidget(QLabel("导出配置:"))
        row.addWidget(self.profile_combo, 1)
        row.addWidget(build_one_btn)
        layout.addLayout(row)

        self.tabs.addTab(w, "原件与构建")

    # ---- Worker helper ----
    def _run_bg(self, fn: Any, on_ok: Any, busy_msg: str) -> None:
        self.statusBar().showMessage(busy_msg)
        worker = WorkerThread(fn)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)

        def _ok(res: Any) -> None:
            _cleanup()
            on_ok(res)

        def _err(msg: str) -> None:
            _cleanup()
            self.statusBar().showMessage("操作失败")
            QMessageBox.warning(self, "错误", msg)

        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    # ---- Library lifecycle ----
    def open_library(self, root: Path) -> None:
        self.library = MusicLibrary.init(root, cache_db=self.cache_db) if not (root / "library.json").is_file() else MusicLibrary(root, cache_db=self.cache_db)
        self.engine = ProviderEngine(self.library)
        self._save_last_library(self.library.root)
        self.setWindowTitle(f"music-vault — {self.library.root}")

        cfg = self.library.load_config()
        self.profile_combo.clear()
        self.profile_combo.addItems(list(cfg.profiles.keys()))
        self._refresh_collections_ui()

        self.cache_db.sync_library(self.library.root)
        self.refresh_track_list()
        self.statusBar().showMessage(f"已打开：{self.library.root}")

    def _default_collection(self) -> str:
        if self.library is None:
            return "default"
        cols = list(self.library.load_config().collections.keys())
        return cols[0] if cols else "default"

    def _refresh_collections_ui(self) -> None:
        if self.library is None:
            return
        cols = list(self.library.load_config().collections.keys()) or ["default"]
        prev_filter = self.col_filter.currentText()
        self.col_filter.blockSignals(True)
        self.col_filter.clear()
        self.col_filter.addItems(["all", *cols])
        self.col_filter.setCurrentText(prev_filter if prev_filter in ("all", *cols) else "all")
        self.col_filter.blockSignals(False)

        prev_edit = self.edit_collection.currentText()
        self.edit_collection.clear()
        self.edit_collection.addItems(cols)
        if prev_edit in cols:
            self.edit_collection.setCurrentText(prev_edit)

    def _on_open_or_init(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择或新建 music-vault 目录")
        if chosen:
            self.open_library(Path(chosen))

    def refresh_track_list(self) -> None:
        if self.library is None:
            return
        rows = self.cache_db.search(
            self.library.library_key,
            query=self.search_edit.text(),
            collection=self.col_filter.currentText(),
            missing_lyrics=self.chk_missing_lyrics.isChecked(),
            missing_cover=self.chk_missing_cover.isChecked(),
        )
        self.track_table.setRowCount(0)
        for r in rows:
            idx = self.track_table.rowCount()
            self.track_table.insertRow(idx)
            item0 = QTableWidgetItem(r["title"])
            item0.setData(Qt.ItemDataRole.UserRole, r["track_id"])
            self.track_table.setItem(idx, 0, item0)
            self.track_table.setItem(idx, 1, QTableWidgetItem("; ".join(r["artists"])))
            self.track_table.setItem(idx, 2, QTableWidgetItem("; ".join(r["composers"])))
            self.track_table.setItem(idx, 3, QTableWidgetItem(r["album"]))
            self.track_table.setItem(idx, 4, QTableWidgetItem(r["collection"]))
            self.track_table.setItem(idx, 5, QTableWidgetItem(r["source_format"]))
            flags = r["status"]
            if r["has_lyrics"]:
                flags += " · 词"
            if r["has_cover"]:
                flags += " · 图"
            self.track_table.setItem(idx, 6, QTableWidgetItem(flags))
        self.statusBar().showMessage(f"共显示 {len(rows)} 首曲目")

    def _on_track_selected(self) -> None:
        if self.library is None:
            return
        sel = self.track_table.selectedItems()
        if not sel:
            return
        tid = self.track_table.item(sel[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        if not tid:
            return
        self.current_track_id = tid
        meta = self.library.load_track_meta(tid)
        self.current_meta = meta
        self._populate_meta(meta)
        self._populate_lyrics(self.library.load_lyrics(tid))
        self._populate_source_info(meta)

    def _populate_meta(self, meta: TrackMeta) -> None:
        self.edit_title.setText(meta.title)
        self.edit_artists.setText("; ".join(meta.artists))
        self.edit_composers.setText("; ".join(meta.composers))
        self.edit_album.setText(meta.album)
        self.edit_album_artists.setText("; ".join(meta.album_artists))
        self.edit_year.setText(meta.year)
        if self.edit_collection.findText(meta.collection) < 0:
            self.edit_collection.addItem(meta.collection)
        self.edit_collection.setCurrentText(meta.collection)
        self.edit_status.setCurrentText(meta.status)
        self.edit_unindexed.setChecked(meta.unindexed)
        self._render_cover(meta.cover_hash)

    def _render_cover(self, cover_hash: str | None) -> None:
        if self.library is None or not cover_hash:
            self.cover_label.setPixmap(QPixmap())
            self.cover_label.setText("无封面")
            return
        data = self.library.load_cover_bytes(cover_hash)
        if not data:
            self.cover_label.setPixmap(QPixmap())
            self.cover_label.setText("封面缺失")
            return
        pix = QPixmap()
        pix.loadFromData(data)
        self.cover_label.setPixmap(pix.scaled(132, 132, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def _populate_lyrics(self, doc: LyricsDocument) -> None:
        self.lyrics_table.blockSignals(True)
        self.lyrics_table.setRowCount(0)
        for line in doc.lines:
            r = self.lyrics_table.rowCount()
            self.lyrics_table.insertRow(r)
            self.lyrics_table.setItem(r, 0, QTableWidgetItem(str(line.start_ms)))
            self.lyrics_table.setItem(r, 1, QTableWidgetItem(line.text))
            self.lyrics_table.setItem(r, 2, QTableWidgetItem(line.translations.get("zh", "")))
        self.lyrics_table.blockSignals(False)
        self._refresh_lyrics_preview()

    def _collect_lyrics_doc(self) -> LyricsDocument:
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
            zh = (tr_item.text() if tr_item else "").strip()
            trans = {"zh": zh} if zh else {}
            lines.append(LyricLine(start_ms=ts, text=txt, translations=trans))
        lines.sort(key=lambda x: x.start_ms)
        return LyricsDocument(lines=lines)

    def _refresh_lyrics_preview(self) -> None:
        doc = self._collect_lyrics_doc()
        self.lyrics_preview.setPlainText(compile_lrc(doc, template="bilingual_same_ts"))

    def _populate_source_info(self, meta: TrackMeta) -> None:
        if self.library is None:
            return
        state = self.library.load_build_state()
        pid = self.profile_combo.currentText() or "default"
        rec = state.records.get(state.key(pid, meta.track_id))
        info = [
            f"Track ID: {meta.track_id}",
            f"原件模式: {meta.source.mode}",
            f"原件路径: {meta.source.path}",
            f"格式/大小: {meta.source.format} / {meta.source.size_bytes:,} bytes",
            f"Fast SHA-256: {meta.source.fast_sha256}",
        ]
        if meta.loudness:
            info.extend(
                [
                    "",
                    f"测得响度: {meta.loudness.integrated_lufs:.2f} LUFS (真峰值 {meta.loudness.true_peak_dbfs:.2f} dBFS)",
                    f"ReplayGain 2.0: {meta.loudness.track_gain_db:+.2f} dB (基准 {meta.loudness.reference_lufs:.1f} LUFS)",
                ]
            )
        if rec:
            info.extend(["", f"最近构建 ({pid}): {self.library.root / rec.output_rel_path}", f"构建时间: {rec.built_at}"])
        self.source_info_edit.setPlainText("\n".join(info))

    # ---- Drag & Drop import ----
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        if self.library is None:
            return
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        audio_files = [p for p in paths if p.suffix.lower() in SUPPORTED_AUDIO_EXTS]
        if not audio_files:
            return
        col = self.col_filter.currentText()
        if col == "all":
            col = self._default_collection()
        self._import_paths(audio_files, collection=col)

    def _import_paths(self, files: list[Path], collection: str) -> None:
        if self.library is None:
            return

        def _work() -> int:
            assert self.library is not None
            count = 0
            for f in files:
                _, created = self.library.import_audio(f, collection=collection, mode="managed")
                if created:
                    count += 1
            return count

        def _done(count: int) -> None:
            self.refresh_track_list()
            self.statusBar().showMessage(f"已导入 {count} 首新曲目到 {collection}")

        self._run_bg(_work, _done, f"正在导入 {len(files)} 个文件...")

    def _on_import_files(self) -> None:
        if self.library is None:
            return
        files, _ = QFileDialog.getOpenFileNames(self, "选择音频文件", "", "Audio (*.mp3 *.flac)")
        if not files:
            return
        col = self.col_filter.currentText()
        if col == "all":
            col = self._default_collection()
        self._import_paths([Path(f) for f in files], collection=col)

    def _on_import_directory(self) -> None:
        if self.library is None:
            return
        cols = list(self.library.load_config().collections.keys()) or ["default"]
        default_col = self.col_filter.currentText()
        if default_col == "all":
            default_col = cols[0]
        dlg = ImportDirectoryDialog(cols, default_col, parent=self)
        if not dlg.exec():
            return
        folder, col, mode, recursive = dlg.values()

        def _work() -> dict[str, Any]:
            assert self.library is not None
            return self.library.import_directory(folder, collection=col, mode=mode, recursive=recursive)

        def _done(stats: dict[str, Any]) -> None:
            self.refresh_track_list()
            QMessageBox.information(
                self,
                "导入完成",
                f"目标分组: {col}\n新增曲目: {stats['imported']}\n跳过重复: {stats['skipped_duplicate']}\n导入歌词: {stats['lyrics_imported']}\n错误数: {len(stats['errors'])}",
            )

        self._run_bg(_work, _done, f"正在扫描并导入文件夹：{folder.name}...")

    # ---- Metadata editing & lookup ----
    def _on_save_meta(self) -> None:
        if self.library is None or self.current_meta is None:
            return
        reg = self.library.load_artists()
        meta = self.current_meta
        meta.title = self.edit_title.text().strip() or meta.title
        meta.artists = reg.normalize_list([x for x in self.edit_artists.text().split(";") if x.strip()])
        meta.composers = reg.normalize_list([x for x in self.edit_composers.text().split(";") if x.strip()])
        meta.album = self.edit_album.text().strip()
        meta.album_artists = reg.normalize_list([x for x in self.edit_album_artists.text().split(";") if x.strip()])
        meta.year = self.edit_year.text().strip()[:4]
        meta.collection = self.edit_collection.currentText()
        meta.status = self.edit_status.currentText()  # type: ignore[assignment]
        meta.unindexed = self.edit_unindexed.isChecked()
        self.library.save_track_meta(meta)
        self.refresh_track_list()
        self._populate_source_info(meta)
        self.statusBar().showMessage(f"已保存：{meta.title}")

    def _on_pick_cover(self) -> None:
        if self.library is None or self.current_meta is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择封面图片", "", "Images (*.jpg *.jpeg *.png *.webp)")
        if not path:
            return
        cover_hash = self.library.store_cover(Path(path).read_bytes())
        self.current_meta.cover_hash = cover_hash
        self.library.save_track_meta(self.current_meta)
        self._render_cover(cover_hash)
        self.refresh_track_list()
        self.statusBar().showMessage("已更新封面")

    def _on_lookup_metadata(self) -> None:
        if self.library is None or self.engine is None or self.current_meta is None:
            return
        meta = self.current_meta
        q = MetadataQuery(
            title=self.edit_title.text().strip() or meta.title,
            artists=[x.strip() for x in self.edit_artists.text().split(";") if x.strip()],
            album=self.edit_album.text().strip(),
            duration_ms=meta.source.duration_ms,
            filename=Path(meta.source.path).name,
        )

        def _work() -> dict[str, Any]:
            assert self.engine is not None
            return self.engine.search_metadata(q, collection=meta.collection)

        def _done(res: dict[str, Any]) -> None:
            self.meta_candidates = res["candidates"]
            self.meta_by_provider = res["by_provider"]
            self.meta_cand_table.setRowCount(0)
            for c in self.meta_candidates:
                r = self.meta_cand_table.rowCount()
                self.meta_cand_table.insertRow(r)
                self.meta_cand_table.setItem(r, 0, QTableWidgetItem(c.provider))
                self.meta_cand_table.setItem(r, 1, QTableWidgetItem(c.title))
                self.meta_cand_table.setItem(r, 2, QTableWidgetItem("; ".join(c.artists)))
                self.meta_cand_table.setItem(r, 3, QTableWidgetItem("; ".join(c.composers)))
                self.meta_cand_table.setItem(r, 4, QTableWidgetItem(c.album))
                self.meta_cand_table.setItem(r, 5, QTableWidgetItem(c.year))
            err_msg = f"（部分源异常：{', '.join(res['errors'].keys())}）" if res["errors"] else ""
            self.statusBar().showMessage(f"找到 {len(self.meta_candidates)} 条元数据候选{err_msg}")

        self._run_bg(_work, _done, "正在并发查询多源元数据...")

    def _on_apply_meta_candidate(self) -> None:
        row = self.meta_cand_table.currentRow()
        if row < 0 or row >= len(self.meta_candidates) or self.current_meta is None:
            return
        cand = self.meta_candidates[row]
        if cand.title:
            self.edit_title.setText(cand.title)
        if cand.artists:
            self.edit_artists.setText("; ".join(cand.artists))
        if cand.composers:
            self.edit_composers.setText("; ".join(cand.composers))
        if cand.album:
            self.edit_album.setText(cand.album)
        if cand.album_artists:
            self.edit_album_artists.setText("; ".join(cand.album_artists))
        if cand.year:
            self.edit_year.setText(cand.year)
        self.edit_status.setCurrentText("auto")
        if cand.cover_url:
            self._download_cover_bg(cand.cover_url)

    def _on_smart_merge(self) -> None:
        if self.library is None or self.engine is None or not self.meta_by_provider:
            return
        merged = self.engine.smart_merge(
            self.meta_by_provider,
            self.library.load_config().source_rules,
            self.library.load_artists(),
        )
        if merged["title"]:
            self.edit_title.setText(merged["title"])
        if merged["artists"]:
            self.edit_artists.setText("; ".join(merged["artists"]))
        if merged["composers"]:
            self.edit_composers.setText("; ".join(merged["composers"]))
        if merged["album"]:
            self.edit_album.setText(merged["album"])
        if merged["album_artists"]:
            self.edit_album_artists.setText("; ".join(merged["album_artists"]))
        if merged["year"]:
            self.edit_year.setText(merged["year"])
        self.edit_status.setCurrentText("auto")
        if merged.get("cover_url"):
            self._download_cover_bg(merged["cover_url"])
        self.statusBar().showMessage("已按源规则字段优先级完成智能合并（请核对后点击保存）")

    def _download_cover_bg(self, url: str) -> None:
        if self.library is None or self.current_meta is None:
            return
        target_meta = self.current_meta

        def _work() -> str:
            assert self.library is not None
            data = ProviderEngine.download_cover(url)
            return self.library.store_cover(data)

        def _done(chash: str) -> None:
            target_meta.cover_hash = chash
            self._render_cover(chash)
            self.statusBar().showMessage("已下载并缓存封面（点击保存元数据生效）")

        self._run_bg(_work, _done, "正在下载封面...")

    # ---- Lyrics ----
    def _on_fetch_lyrics(self) -> None:
        if self.library is None or self.engine is None or self.current_meta is None:
            return
        meta = self.current_meta
        q = LyricsQuery(
            title=self.edit_title.text().strip() or meta.title,
            artists=[x.strip() for x in self.edit_artists.text().split(";") if x.strip()],
            album=self.edit_album.text().strip(),
            duration_ms=meta.source.duration_ms,
        )

        def _work() -> dict[str, Any]:
            assert self.engine is not None
            return self.engine.search_lyrics(q, collection=meta.collection)

        def _done(res: dict[str, Any]) -> None:
            self.lyrics_candidates = res["candidates"]
            self.lyr_cand_combo.clear()
            for c in self.lyrics_candidates:
                tr = " [含译]" if c.has_translation else ""
                self.lyr_cand_combo.addItem(f"[{c.provider}]{tr} {c.title} - {c.artist}")
            self.statusBar().showMessage(f"找到 {len(self.lyrics_candidates)} 条歌词候选")

        self._run_bg(_work, _done, "正在抓取多源歌词...")

    def _on_apply_lyrics_candidate(self) -> None:
        idx = self.lyr_cand_combo.currentIndex()
        if idx < 0 or idx >= len(self.lyrics_candidates):
            return
        cand = self.lyrics_candidates[idx]
        if cand.synced_lrc:
            doc = merge_lrc_with_translation(cand.synced_lrc, cand.translation_lrc, source=f"{cand.provider}:{cand.provider_id}")
        else:
            doc = LyricsDocument(
                source=f"{cand.provider}:{cand.provider_id}",
                lines=[LyricLine(start_ms=i * 1000, text=ln.strip()) for i, ln in enumerate(cand.plain_lyrics.splitlines()) if ln.strip()],
            )
        self._populate_lyrics(doc)

    def _on_import_local_lrc(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 .lrc 歌词文件", "", "Lyrics (*.lrc *.txt)")
        if not path:
            return
        text = read_text_with_fallback(Path(path))
        doc = parse_lrc(text, source=f"lrc:{Path(path).name}")
        self._populate_lyrics(doc)

    def _on_save_lyrics(self) -> None:
        if self.library is None or self.current_track_id is None:
            return
        doc = self._collect_lyrics_doc()
        self.library.save_lyrics(self.current_track_id, doc)
        self.refresh_track_list()
        self.statusBar().showMessage(f"已保存 {len(doc.lines)} 行歌词")

    # ---- Build & Settings ----
    def _on_build_current(self) -> None:
        if self.library is None or self.current_track_id is None:
            return
        pid = self.profile_combo.currentText() or "default"
        tid = self.current_track_id

        def _work() -> dict[str, Any]:
            assert self.library is not None
            return build_track(self.library, tid, profile_id=pid)

        def _done(res: dict[str, Any]) -> None:
            if self.current_meta:
                self.current_meta = self.library.load_track_meta(tid)  # type: ignore[union-attr]
                self._populate_source_info(self.current_meta)
            self.statusBar().showMessage(f"构建完成 ({res['status']}): {res['output']}")

        self._run_bg(_work, _done, "正在构建导出当前曲目...")

    def _on_build_all(self) -> None:
        if self.library is None:
            return
        pid = self.profile_combo.currentText() or "default"
        col = self.col_filter.currentText()

        def _work() -> dict[str, Any]:
            assert self.library is not None
            return build_all(self.library, profile_id=pid, collection=None if col == "all" else col)

        def _done(s: dict[str, Any]) -> None:
            QMessageBox.information(
                self,
                "构建完成",
                f"Profile: {s['profile_id']}\n新构建: {s['built']}\n仅重打标签: {s['retagged']}\n跳过未变: {s['skipped']}\n错误: {len(s['errors'])}",
            )
            self.statusBar().showMessage("批量构建完成")

        self._run_bg(_work, _done, "正在增量构建导出...")

    def _on_open_settings(self) -> None:
        if self.library is None:
            return
        dlg = SettingsDialog(self.library, parent=self)
        if dlg.exec():
            if self.engine is not None:
                self.engine.reload()
            cfg = self.library.load_config()
            cur = self.profile_combo.currentText()
            self.profile_combo.clear()
            self.profile_combo.addItems(list(cfg.profiles.keys()))
            if cur in cfg.profiles:
                self.profile_combo.setCurrentText(cur)
            self._refresh_collections_ui()
            self.statusBar().showMessage("已更新源规则、导出配置、分组与作者词典")
