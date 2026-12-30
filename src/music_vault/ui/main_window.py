"""Modern 3-pane MainWindow for music-vault with unified dark design system."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QSize, Qt, QUrl
from PySide6.QtGui import QCloseEvent, QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..audio.exporter import export_tracks
from ..domain.models import ScanResult
from ..sources.registry import SourceRegistry
from ..storage.cache_db import LocalCacheDB
from ..storage.paths import AppSettings, load_app_settings, save_app_settings
from ..storage.scanner import scan_all_sources, scan_source
from ..storage.workspace import Workspace
from .diagnostics import record_errors
from .dialogs.batch_scrape_dialog import BatchScrapeDialog
from .dialogs.export_dialog import ExportProfilesDialog, ExportRunDialog
from .dialogs.scrape_dialog import ScrapeDialog
from .dialogs.settings_dialog import SettingsDialog
from .dialogs.source_dialog import SourceDialog
from .dialogs.source_manager_dialog import SourceManagerDialog
from .icons import asset_path, make_icon, make_pixmap
from .widgets.inspector import TrackInspector
from .widgets.track_list import TrackListPanel
from .workers import WorkerThread


class MainWindow(QMainWindow):
    def __init__(self, initial_workspace: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Music Vault")
        self.resize(1420, 860)

        self.app_settings: AppSettings = load_app_settings()
        self.cache_db = LocalCacheDB()
        self.source_registry = SourceRegistry()
        ws_dir = initial_workspace or self.app_settings.effective_workspace_dir()
        self.workspace = Workspace(ws_dir, cache_db=self.cache_db)

        self._active_view: str = "all"
        self._active_source_id: str | None = None
        self._workers: list[WorkerThread] = []
        self._scanning: bool = False
        self._source_scan_btns: list[QPushButton] = []

        self._build_ui()
        self._setup_shortcuts()
        self._sync_and_refresh()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(self.splitter)

        # ---- Left Sidebar ----
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setMinimumWidth(210)
        sidebar.setMaximumWidth(270)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(12, 16, 12, 12)
        sl.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(8)
        logo_lbl = QLabel()
        logo_lbl.setFixedSize(26, 26)
        logo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_lbl.setPixmap(QIcon(asset_path("vault.svg")).pixmap(26, 26))
        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        title_lbl = QLabel("Music Vault")
        title_lbl.setObjectName("appTitle")
        self.ws_subtitle = QLabel("")
        self.ws_subtitle.setObjectName("mutedText")
        self.ws_subtitle.setStyleSheet("font-size: 11px; color: #6e7a94;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(self.ws_subtitle)
        brand_row.addWidget(logo_lbl)
        brand_row.addLayout(title_col, 1)
        sl.addLayout(brand_row)
        sl.addSpacing(10)

        v_hdr = QLabel("曲库视图")
        v_hdr.setObjectName("sectionHeader")
        sl.addWidget(v_hdr)

        self.view_list = QListWidget()
        self.view_list.setObjectName("navList")
        self.view_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view_list.currentRowChanged.connect(self._on_view_nav_changed)
        sl.addWidget(self.view_list)
        sl.addSpacing(8)

        s_hdr_row = QHBoxLayout()
        s_hdr_row.setSpacing(2)
        s_hdr = QLabel("本地目录")
        s_hdr.setObjectName("sectionHeader")
        self.scan_all_btn = QPushButton()
        self.scan_all_btn.setObjectName("iconBtn")
        self.scan_all_btn.setIcon(make_icon("refresh", "#9aa5be", 14))
        self.scan_all_btn.setToolTip("扫描全部本地目录")
        self.scan_all_btn.setFixedSize(24, 24)
        self.scan_all_btn.clicked.connect(self._on_scan_all)
        add_src_btn = QPushButton()
        add_src_btn.setObjectName("iconBtn")
        add_src_btn.setIcon(make_icon("plus", "#9aa5be", 14))
        add_src_btn.setToolTip("添加本地音乐目录")
        add_src_btn.setFixedSize(24, 24)
        add_src_btn.clicked.connect(self._on_add_source)
        s_hdr_row.addWidget(s_hdr)
        s_hdr_row.addStretch(1)
        s_hdr_row.addWidget(self.scan_all_btn)
        s_hdr_row.addWidget(add_src_btn)
        sl.addLayout(s_hdr_row)

        self.source_empty_lbl = QLabel("尚未添加目录，点击 + 添加")
        self.source_empty_lbl.setStyleSheet("color: #64708a; font-size: 12px; padding: 8px 6px;")
        sl.addWidget(self.source_empty_lbl)

        self.source_list = QListWidget()
        self.source_list.setObjectName("navList")
        self.source_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.source_list.customContextMenuRequested.connect(self._on_source_context_menu)
        self.source_list.currentRowChanged.connect(self._on_source_nav_changed)
        sl.addWidget(self.source_list, 1)

        div = QWidget()
        div.setObjectName("sidebarDivider")
        div.setFixedHeight(1)
        sl.addWidget(div)
        sl.addSpacing(4)

        t_hdr = QLabel("工具与配置")
        t_hdr.setObjectName("sectionHeader")
        sl.addWidget(t_hdr)

        src_mgr_btn = QPushButton("  在线刮削源")
        src_mgr_btn.setObjectName("ghostBtn")
        src_mgr_btn.setIcon(make_icon("globe", "#9aa5be", 15))
        src_mgr_btn.clicked.connect(self._on_open_source_manager)

        exp_cfg_btn = QPushButton("  导出配置")
        exp_cfg_btn.setObjectName("ghostBtn")
        exp_cfg_btn.setIcon(make_icon("sliders", "#9aa5be", 15))
        exp_cfg_btn.clicked.connect(self._on_open_export_profiles)

        settings_btn = QPushButton("  设置")
        settings_btn.setObjectName("ghostBtn")
        settings_btn.setIcon(make_icon("settings", "#9aa5be", 15))
        settings_btn.clicked.connect(self._on_open_settings)

        sl.addWidget(src_mgr_btn)
        sl.addWidget(exp_cfg_btn)
        sl.addWidget(settings_btn)
        self.splitter.addWidget(sidebar)

        # ---- Center Pane ----
        center = QWidget()
        center.setObjectName("centerPane")
        center.setMinimumWidth(420)
        cl = QVBoxLayout(center)
        cl.setContentsMargins(16, 14, 16, 12)
        cl.setSpacing(10)

        top_bar = QHBoxLayout()
        top_bar.setSpacing(8)
        self.view_heading = QLabel("全部曲目")
        self.view_heading.setObjectName("pageTitle")
        self.view_count_pill = QLabel("0 首")
        self.view_count_pill.setObjectName("countPill")
        top_bar.addWidget(self.view_heading)
        top_bar.addWidget(self.view_count_pill)
        top_bar.addStretch(1)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索标题 / 艺术家 / 专辑...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.addAction(
            make_icon("search", "#7a86a0", 14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self.search_edit.setMinimumWidth(220)
        self.search_edit.setMaximumWidth(320)
        self.search_edit.textChanged.connect(self._refresh_track_list)
        top_bar.addWidget(self.search_edit)

        self.batch_scrape_btn = QPushButton(" 批量刮削")
        self.batch_scrape_btn.setIcon(make_icon("sparkles", "#93c5fd", 14))
        self.batch_scrape_btn.clicked.connect(self._on_batch_scrape_click)
        top_bar.addWidget(self.batch_scrape_btn)

        self.export_btn = QPushButton(" 导出")
        self.export_btn.setObjectName("primaryBtn")
        self.export_btn.setIcon(make_icon("download", "#ffffff", 14))
        self.export_btn.clicked.connect(self._on_export_click)
        top_bar.addWidget(self.export_btn)
        cl.addLayout(top_bar)

        self.track_list = TrackListPanel()
        self.track_list.track_selected.connect(self._on_track_selected)
        self.track_list.selection_changed.connect(self._on_selection_changed)
        self.track_list.add_source_requested.connect(self._on_add_source)
        self.track_list.scrape_metadata_requested.connect(
            lambda tid: self._on_open_scrape_dialog(tid, "metadata")
        )
        self.track_list.scrape_lyrics_requested.connect(
            lambda tid: self._on_open_scrape_dialog(tid, "lyrics")
        )
        self.track_list.batch_scrape_requested.connect(self._open_batch_scrape_for_ids)
        self.track_list.export_requested.connect(self._open_export_for_ids)
        self.track_list.open_folder_requested.connect(self._on_open_track_folder)
        self.track_list.remove_tracks_requested.connect(self._on_remove_tracks)
        cl.addWidget(self.track_list, 1)
        self.splitter.addWidget(center)

        # ---- Right Inspector ----
        self.inspector = TrackInspector()
        self.inspector.setMinimumWidth(360)
        self.inspector.track_saved.connect(self._on_track_saved)
        self.inspector.track_removed.connect(self._on_track_removed)
        self.inspector.export_single_requested.connect(self._on_export_single)
        self.inspector.scrape_metadata_requested.connect(
            lambda tid: self._on_open_scrape_dialog(tid, "metadata")
        )
        self.inspector.scrape_lyrics_requested.connect(lambda tid: self._on_open_scrape_dialog(tid, "lyrics"))
        self.inspector.batch_scrape_requested.connect(self._open_batch_scrape_for_ids)
        self.inspector.batch_export_requested.connect(self._open_export_for_ids)
        self.inspector.batch_remove_requested.connect(self._on_remove_tracks)
        self.inspector.clear_selection_requested.connect(self._on_clear_selection)
        self.splitter.addWidget(self.inspector)

        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 3)
        self.splitter.setStretchFactor(2, 2)
        self.splitter.setSizes([228, 732, 460])

        # Status bar with progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(180)
        self.progress_bar.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress_bar)
        self.statusBar().showMessage("就绪")

    def _setup_shortcuts(self) -> None:
        sc_find = QShortcut(QKeySequence("Ctrl+F"), self)
        sc_find.activated.connect(self._focus_search)
        sc_save = QShortcut(QKeySequence("Ctrl+S"), self)
        sc_save.activated.connect(self._shortcut_save)

    def _focus_search(self) -> None:
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def _shortcut_save(self) -> None:
        if self.inspector.is_dirty:
            self.inspector.save()

    # ---- Background worker ----
    def _run_bg(
        self,
        fn: Any,
        on_ok: Any,
        busy_msg: str,
        pass_progress: bool = False,
        on_finally: Any = None,
    ) -> None:
        self.statusBar().showMessage(busy_msg)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        worker = WorkerThread(fn, pass_progress=pass_progress)
        self._workers.append(worker)

        def _cleanup() -> None:
            if worker in self._workers:
                self._workers.remove(worker)
            if not self._workers:
                self.progress_bar.setVisible(False)
            if on_finally is not None:
                on_finally()

        def _prog(cur: int, tot: int, msg: str) -> None:
            if tot > 0:
                self.progress_bar.setRange(0, tot)
                self.progress_bar.setValue(cur)
            self.statusBar().showMessage(f"{busy_msg} ({cur}/{tot}) {msg}")

        def _ok(res: Any) -> None:
            _cleanup()
            on_ok(res)

        def _err(msg: str) -> None:
            _cleanup()
            self.statusBar().showMessage("操作失败")
            QMessageBox.warning(self, "错误", msg)

        worker.progress.connect(_prog)
        worker.finished_ok.connect(_ok)
        worker.failed.connect(_err)
        worker.start()

    # ---- Refresh helpers ----
    def _sync_and_refresh(self) -> None:
        self.cache_db.sync_workspace(self.workspace)
        cfg = self.workspace.load_config()
        ws_name = (cfg.name or "").strip()
        if not ws_name or ws_name.casefold() == "music vault":
            self.ws_subtitle.setVisible(False)
        else:
            self.ws_subtitle.setText(ws_name)
            self.ws_subtitle.setVisible(True)
        self.inspector.set_profiles([(p.id, p.name) for p in cfg.export_profiles])
        self._refresh_sidebar()
        self._refresh_track_list()

    def _refresh_sidebar(self) -> None:
        counts = self.cache_db.get_counts(self.workspace.workspace_key)
        cfg = self.workspace.load_config()

        self.view_list.blockSignals(True)
        self.view_list.clear()
        view_defs = [
            ("all", "全部曲目", "library", counts["all"], False),
            ("missing_cover", "缺少封面", "image_off", counts["missing_cover"], False),
            ("missing_lyrics", "缺少歌词", "file_text_off", counts["missing_lyrics"], False),
            (
                "missing_source",
                "原件缺失",
                "alert_triangle",
                counts["missing_source"],
                counts["missing_source"] > 0,
            ),
        ]
        sel_v = 0
        row_h = 36
        for idx, (vid, label, icon_name, cnt, alert) in enumerate(view_defs):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, vid)
            item.setSizeHint(QSize(0, row_h))
            self.view_list.addItem(item)

            row_w = QWidget()
            row_w.setObjectName("navRowWidget")
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(8, 0, 6, 0)
            rl.setSpacing(8)
            ic_lbl = QLabel()
            ic_lbl.setFixedSize(16, 16)
            ic_lbl.setPixmap(make_pixmap(icon_name, "#f87171" if alert else "#9aa5be", 15))
            txt_lbl = QLabel(label)
            txt_lbl.setStyleSheet("color: #dce2f0; font-size: 13px;")
            cnt_lbl = QLabel(str(cnt))
            cnt_lbl.setObjectName("countPillAlert" if alert else "countPill")
            rl.addWidget(ic_lbl)
            rl.addWidget(txt_lbl, 1)
            rl.addWidget(cnt_lbl)
            self.view_list.setItemWidget(item, row_w)

            if self._active_source_id is None and self._active_view == vid:
                sel_v = idx
        self.view_list.setFixedHeight(row_h * len(view_defs) + 8)
        if self._active_source_id is None:
            self.view_list.setCurrentRow(sel_v)
        self.view_list.blockSignals(False)

        self.source_empty_lbl.setVisible(not cfg.sources)
        self.source_list.blockSignals(True)
        self.source_list.clear()
        self._source_scan_btns = []
        sel_s = -1
        for idx, src in enumerate(cfg.sources):
            cnt = counts["by_source"].get(src.id, 0)
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, src.id)
            item.setSizeHint(QSize(0, 36))
            item.setToolTip(src.path)
            self.source_list.addItem(item)

            row_w = QWidget()
            row_w.setObjectName("sourceRowWidget")
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(8, 0, 4, 0)
            rl.setSpacing(5)

            f_ic = QLabel()
            f_ic.setFixedSize(16, 16)
            f_ic.setPixmap(make_pixmap("folder", "#8f9db8", 14))

            name_lbl = QLabel(src.name)
            name_lbl.setToolTip(src.path)
            name_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

            cnt_lbl = QLabel(str(cnt))
            cnt_lbl.setObjectName("countPill")

            scan_btn = QPushButton()
            scan_btn.setObjectName("rowIconBtn")
            scan_btn.setIcon(make_icon("refresh", "#8c97b0", 13))
            scan_btn.setFixedSize(22, 22)
            scan_btn.setToolTip("扫描此目录")
            scan_btn.setEnabled(not self._scanning)
            scan_btn.clicked.connect(lambda _checked=False, sid=src.id: self._run_scan_source(sid))
            self._source_scan_btns.append(scan_btn)

            more_btn = QPushButton()
            more_btn.setObjectName("rowIconBtn")
            more_btn.setIcon(make_icon("more_horizontal", "#8c97b0", 14))
            more_btn.setFixedSize(22, 22)
            more_btn.setToolTip("更多操作")
            more_btn.clicked.connect(
                lambda _checked=False, sid=src.id, btn=more_btn: self._show_source_menu(
                    sid, btn.mapToGlobal(btn.rect().bottomLeft())
                )
            )

            rl.addWidget(f_ic)
            rl.addWidget(name_lbl, 1)
            rl.addWidget(cnt_lbl)
            rl.addWidget(scan_btn)
            rl.addWidget(more_btn)
            self.source_list.setItemWidget(item, row_w)

            if self._active_source_id == src.id:
                sel_s = idx
        if sel_s >= 0:
            self.source_list.setCurrentRow(sel_s)
        self.source_list.blockSignals(False)

    def _refresh_track_list(self) -> None:
        cfg = self.workspace.load_config()
        rows = self.cache_db.query_tracks(
            self.workspace.workspace_key,
            view=self._active_view if self._active_source_id is None else "all",
            source_id=self._active_source_id,
            search=self.search_edit.text(),
        )
        self.track_list.set_tracks(
            self.workspace,
            rows,
            has_sources=bool(cfg.sources),
            preserve_track_id=self.inspector.current_track_id(),
        )
        self._update_heading()
        self.view_count_pill.setText(f"{len(rows)} 首")
        self._on_selection_changed(self.track_list.selected_track_ids())

    def _update_heading(self) -> None:
        if self._active_source_id:
            src = self.workspace.get_source(self._active_source_id)
            self.view_heading.setText(src.name if src else "本地目录")
            return
        labels = {
            "all": "全部曲目",
            "missing_cover": "缺少封面",
            "missing_lyrics": "缺少歌词",
            "missing_source": "原件缺失",
        }
        self.view_heading.setText(labels.get(self._active_view, "全部曲目"))

    # ---- Navigation & selection ----
    def _on_view_nav_changed(self, row: int) -> None:
        if row < 0:
            return
        item = self.view_list.item(row)
        if not item:
            return
        self._active_source_id = None
        self._active_view = str(item.data(Qt.ItemDataRole.UserRole))
        self.source_list.blockSignals(True)
        self.source_list.clearSelection()
        self.source_list.setCurrentRow(-1)
        self.source_list.blockSignals(False)
        self._refresh_track_list()

    def _on_source_nav_changed(self, row: int) -> None:
        if row < 0:
            return
        item = self.source_list.item(row)
        if not item:
            return
        self._active_source_id = str(item.data(Qt.ItemDataRole.UserRole))
        self.view_list.blockSignals(True)
        self.view_list.clearSelection()
        self.view_list.setCurrentRow(-1)
        self.view_list.blockSignals(False)
        self._refresh_track_list()

    def _on_selection_changed(self, ids: list[str]) -> None:
        vis = len(self.track_list.visible_track_ids())
        has_any = vis > 0
        self.batch_scrape_btn.setEnabled(has_any)
        self.export_btn.setEnabled(has_any)

        if len(ids) > 1:
            self.batch_scrape_btn.setText(f" 批量刮削 ({len(ids)})")
            self.export_btn.setText(f" 导出选中 ({len(ids)})")
            if (
                self.inspector.current_track_id() is not None
                and not self.inspector.confirm_discard_if_dirty()
            ):
                self.track_list.select_track_id(self.inspector.current_track_id())
                return
            self.inspector.show_multi_selection(self.workspace, ids)
        elif len(ids) == 1:
            self.batch_scrape_btn.setText(" 批量刮削")
            self.export_btn.setText(" 导出选中 (1)")
        else:
            self.batch_scrape_btn.setText(" 批量刮削")
            self.export_btn.setText(f" 导出列表 ({vis})" if vis else " 导出")

    def _on_clear_selection(self) -> None:
        self.track_list.table.clearSelection()
        self.inspector.clear()
        self._on_selection_changed([])

    def _on_track_selected(self, track_id: str) -> None:
        if track_id == self.inspector.current_track_id() and self.inspector.stack.currentIndex() == 1:
            return
        if not self.inspector.confirm_discard_if_dirty():
            self.track_list.select_track_id(self.inspector.current_track_id())
            return
        self.inspector.load_track(self.workspace, track_id)

    def _on_track_saved(self, track_id: str) -> None:
        meta = self.workspace.load_track_meta(track_id)
        self.track_list.invalidate_cover(meta.cover_hash)
        self._refresh_sidebar()
        self._refresh_track_list()
        self.statusBar().showMessage(f"已保存：{meta.title}")

    def _on_track_removed(self, _track_id: str) -> None:
        self._refresh_sidebar()
        self._refresh_track_list()
        self.statusBar().showMessage("已从工作库移除记录（原文件未受影响）")

    def _on_open_track_folder(self, track_id: str) -> None:
        try:
            meta = self.workspace.load_track_meta(track_id)
            full = self.workspace.resolve_source_file(meta)
        except Exception:
            return
        if full is not None and full.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(full.parent)))

    def _on_remove_tracks(self, track_ids: list[str]) -> None:
        if not track_ids:
            return
        count = len(track_ids)
        ans = QMessageBox.question(
            self,
            "移除工作库记录",
            f"确定移除选中的 {count} 首曲目记录吗？\n\n源目录中的原始音频文件不会被删除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        cur = self.inspector.current_track_id()
        for tid in track_ids:
            self.workspace.delete_track_record(tid)
        if cur in track_ids or count > 1:
            self.inspector.clear()
        self._refresh_sidebar()
        self._refresh_track_list()
        self.statusBar().showMessage(f"已从工作库移除 {count} 条记录（原文件未受影响）")

    # ---- Source actions ----
    def _on_add_source(self) -> None:
        dlg = SourceDialog(parent=self)
        if not dlg.exec():
            return
        name, path, recursive = dlg.values()
        src = self.workspace.add_source(name=name, path=path, recursive=recursive)
        self._active_source_id = src.id
        self._refresh_sidebar()
        self._run_scan_source(src.id)

    def _on_source_context_menu(self, pos: QPoint) -> None:
        item = self.source_list.itemAt(pos)
        if not item:
            return
        sid = str(item.data(Qt.ItemDataRole.UserRole) or "")
        if sid:
            self._show_source_menu(sid, self.source_list.mapToGlobal(pos))

    def _show_source_menu(self, source_id: str, global_pos: QPoint) -> None:
        src = self.workspace.get_source(source_id)
        if not src:
            return
        menu = QMenu(self)
        act_scan = menu.addAction(make_icon("refresh", "#cbd5e1", 14), "扫描此目录")
        act_edit = menu.addAction(make_icon("settings", "#cbd5e1", 14), "编辑目录设置...")
        act_open = menu.addAction(make_icon("folder_open", "#cbd5e1", 14), "打开所在文件夹")
        menu.addSeparator()
        act_remove = menu.addAction(make_icon("trash", "#f87171", 14), "移除本地目录")

        chosen = menu.exec(global_pos)
        if chosen is act_scan:
            self._run_scan_source(source_id)
        elif chosen is act_edit:
            self._on_edit_source(source_id)
        elif chosen is act_open:
            QDesktopServices.openUrl(QUrl.fromLocalFile(src.path))
        elif chosen is act_remove:
            self._on_remove_source_by_id(source_id)

    def _on_edit_source(self, source_id: str) -> None:
        src = self.workspace.get_source(source_id)
        if not src:
            return
        old_path = src.path
        old_recursive = src.recursive
        dlg = SourceDialog(parent=self, name=src.name, path=src.path, recursive=src.recursive)
        if not dlg.exec():
            return
        name, path, recursive = dlg.values()
        src.name = name
        src.path = str(path.resolve())
        src.recursive = recursive
        self.workspace.update_source(src)
        self._refresh_sidebar()
        self._update_heading()
        if src.path != old_path or src.recursive != old_recursive:
            self._run_scan_source(src.id)

    def _on_remove_source_by_id(self, source_id: str) -> None:
        src = self.workspace.get_source(source_id)
        if not src:
            return
        ans = QMessageBox.question(
            self,
            "移除本地目录",
            f"确定移除本地目录「{src.name}」吗？\n\n原文件夹和已有元数据/歌词记录不会被删除。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.workspace.remove_source(src.id)
        if self._active_source_id == src.id:
            self._active_source_id = None
            self._active_view = "all"
        self._refresh_sidebar()
        self._refresh_track_list()

    def _set_scanning(self, active: bool) -> None:
        self._scanning = active
        self.scan_all_btn.setEnabled(not active)
        for btn in self._source_scan_btns:
            try:
                btn.setEnabled(not active)
            except RuntimeError:
                continue

    def _run_scan_source(self, source_id: str) -> None:
        if self._scanning:
            self.statusBar().showMessage("已有扫描任务正在进行中，请等待完成")
            return
        self._set_scanning(True)

        def _work(prog: Any) -> ScanResult:
            return scan_source(self.workspace, source_id, progress_cb=prog)

        def _done(res: ScanResult) -> None:
            self._sync_and_refresh()
            if res.errors:
                record_errors(
                    "scan",
                    [(e["file"], e["error"]) for e in res.errors],
                    summary=f"source={res.source_name} errors={len(res.errors)}",
                )
            self.statusBar().showMessage(
                f"扫描完成：新增 {res.added}，重连 {res.relinked}，缺失 {res.missing}，歌词 {res.lyrics_imported}，错误 {len(res.errors)}"
            )

        self._run_bg(
            _work,
            _done,
            "正在只读扫描本地目录",
            pass_progress=True,
            on_finally=lambda: self._set_scanning(False),
        )

    def _on_scan_all(self) -> None:
        if not self.workspace.load_config().sources:
            self._on_add_source()
            return
        if self._scanning:
            self.statusBar().showMessage("已有扫描任务正在进行中，请等待完成")
            return
        self._set_scanning(True)

        def _work(prog: Any) -> list[ScanResult]:
            return scan_all_sources(self.workspace, progress_cb=prog)

        def _done(results: list[ScanResult]) -> None:
            self._sync_and_refresh()
            added = sum(r.added for r in results)
            relinked = sum(r.relinked for r in results)
            missing = sum(r.missing for r in results)
            errs = sum(len(r.errors) for r in results)
            for r in results:
                if r.errors:
                    record_errors(
                        "scan",
                        [(e["file"], e["error"]) for e in r.errors],
                        summary=f"source={r.source_name} errors={len(r.errors)}",
                    )
            self.statusBar().showMessage(
                f"全部扫描完成：新增 {added}，重连 {relinked}，缺失 {missing}，错误 {errs}"
            )

        self._run_bg(
            _work,
            _done,
            "正在扫描全部本地目录",
            pass_progress=True,
            on_finally=lambda: self._set_scanning(False),
        )

    # ---- Online scraping & sources ----
    def _on_open_source_manager(self) -> None:
        dlg = SourceManagerDialog(self.source_registry, self.app_settings, parent=self)
        dlg.exec()

    def _on_open_scrape_dialog(self, track_id: str, initial_tab: str = "metadata") -> None:
        if not self.inspector.confirm_discard_if_dirty():
            return
        dlg = ScrapeDialog(
            self.workspace,
            self.source_registry,
            track_id,
            self.app_settings,
            initial_tab=initial_tab,
            parent=self,
        )

        def _on_updated(tid: str) -> None:
            meta = self.workspace.load_track_meta(tid)
            self.track_list.invalidate_cover(meta.cover_hash)
            self._refresh_sidebar()
            self._refresh_track_list()
            if self.inspector.current_track_id() == tid:
                self.inspector.load_track(self.workspace, tid)

        dlg.track_updated.connect(_on_updated)
        dlg.exec()

    def _on_batch_scrape_click(self) -> None:
        ids = self.track_list.selected_track_ids() or self.track_list.visible_track_ids()
        self._open_batch_scrape_for_ids(ids)

    def _open_batch_scrape_for_ids(self, ids: list[str]) -> None:
        if not ids:
            return
        if not self.inspector.confirm_discard_if_dirty():
            return
        dlg = BatchScrapeDialog(
            self.workspace,
            self.source_registry,
            ids,
            self.app_settings,
            parent=self,
        )

        def _on_applied() -> None:
            self._sync_and_refresh()
            cur = self.inspector.current_track_id()
            if cur and cur in ids:
                self.inspector.load_track(self.workspace, cur)

        dlg.batch_applied.connect(_on_applied)
        dlg.exec()

    # ---- Export actions ----
    def _on_open_export_profiles(self) -> None:
        dlg = ExportProfilesDialog(self.workspace, parent=self)
        if dlg.exec():
            cfg = self.workspace.load_config()
            self.inspector.set_profiles([(p.id, p.name) for p in cfg.export_profiles])
            self.statusBar().showMessage("已更新导出配置")

    def _on_export_click(self) -> None:
        ids = self.track_list.selected_track_ids() or self.track_list.visible_track_ids()
        self._open_export_for_ids(ids)

    def _open_export_for_ids(self, ids: list[str]) -> None:
        if not ids:
            return
        if not self.inspector.confirm_discard_if_dirty():
            return
        profiles = self.workspace.load_config().export_profiles
        dlg = ExportRunDialog(len(ids), profiles, parent=self)
        if not dlg.exec():
            return
        profile_id, force = dlg.values()
        self._run_export(ids, profile_id, force)

    def _on_export_single(self, track_id: str, profile_id: str) -> None:
        self._run_export([track_id], profile_id, force=False)

    def _run_export(self, track_ids: list[str], profile_id: str, force: bool) -> None:
        def _work(prog: Any) -> dict[str, Any]:
            return export_tracks(self.workspace, track_ids, profile_id, force=force, progress_cb=prog)

        def _done(summary: dict[str, Any]) -> None:
            cur = self.inspector.current_track_id()
            if cur and cur in track_ids:
                self.inspector.load_track(self.workspace, cur)
            errors = summary.get("errors") or []
            if errors:
                record_errors(
                    "export",
                    [(str(e.get("track_id", "")), str(e.get("error", ""))) for e in errors],
                    summary=f"profile={profile_id} errors={len(errors)}",
                )
            QMessageBox.information(
                self,
                "导出完成",
                f"新导出: {summary['exported']}\n仅重打标签: {summary['retagged']}\n跳过未变: {summary['skipped']}\n错误: {len(errors)}",
            )
            self.statusBar().showMessage("导出完成")

        self._run_bg(_work, _done, "正在导出曲目", pass_progress=True)

    # ---- Settings ----
    def _on_open_settings(self) -> None:
        if self._workers:
            QMessageBox.information(self, "后台任务进行中", "请等扫描或导出完成后再修改设置。")
            return
        dlg = SettingsDialog(self.workspace, self.app_settings, parent=self)
        if dlg.exec() and dlg.workspace_changed is not None:
            if not self.inspector.confirm_discard_if_dirty():
                return
            try:
                new_workspace = Workspace(dlg.workspace_changed, cache_db=self.cache_db)
                new_workspace.load_config()
                self.cache_db.sync_workspace(new_workspace)
                settings = dlg.pending.model_copy(update={"workspace_dir": str(new_workspace.root)})
                save_app_settings(settings)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "无法切换工作区", f"当前工作区已保留。\n{exc}")
                return
            self.app_settings = settings
            self.workspace = new_workspace
            self._active_source_id = None
            self._active_view = "all"
            self.inspector.clear()
            self._sync_and_refresh()
            self.statusBar().showMessage(f"已切换工作数据目录：{self.workspace.root}")

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if not self.inspector.confirm_discard_if_dirty():
            event.ignore()
            return
        super().closeEvent(event)
