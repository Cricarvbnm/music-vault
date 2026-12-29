"""Center track list panel with cached cover thumbnails, status badges, and empty-state onboarding."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...domain.utils import format_duration
from ...storage.workspace import Workspace


class TrackListPanel(QWidget):
    track_selected = Signal(str)
    selection_changed = Signal(list)
    add_source_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._thumb_cache: dict[str, QIcon] = {}
        self._current_rows: list[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        # Page 0: Empty onboarding state
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.setSpacing(12)
        self.empty_title = QLabel("还没有添加歌曲源")
        self.empty_title.setStyleSheet("font-size: 18px; font-weight: 600; color: #dce1ee;")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_desc = QLabel("添加一个或多个本地/网络音乐文件夹作为只读歌曲源，\n即可开始浏览、编辑元数据与歌词并导出。")
        self.empty_desc.setStyleSheet("color: #8b94a8; font-size: 13px;")
        self.empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_btn = QPushButton("+ 添加第一个音乐文件夹源")
        self.empty_btn.setObjectName("primaryBtn")
        self.empty_btn.clicked.connect(self.add_source_requested.emit)
        el.addWidget(self.empty_title)
        el.addWidget(self.empty_desc)
        el.addSpacing(4)
        el.addWidget(self.empty_btn, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.stack.addWidget(empty)

        # Page 1: Track table with cover thumbnails
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["", "标题", "艺术家", "专辑", "时长 / 格式", "状态"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.setIconSize(QPixmap(38, 38).size())

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 50)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(3, 150)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)

        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.stack.addWidget(self.table)

    def _get_thumb(self, workspace: Workspace, cover_hash: str | None) -> QIcon:
        if not cover_hash:
            return QIcon()
        if cover_hash in self._thumb_cache:
            return self._thumb_cache[cover_hash]
        data = workspace.load_cover_bytes(cover_hash)
        if not data:
            return QIcon()
        pix = QPixmap()
        if not pix.loadFromData(data):
            return QIcon()
        scaled = pix.scaled(38, 38, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        icon = QIcon(scaled)
        self._thumb_cache[cover_hash] = icon
        return icon

    def invalidate_cover(self, cover_hash: str | None) -> None:
        if cover_hash and cover_hash in self._thumb_cache:
            del self._thumb_cache[cover_hash]

    def set_tracks(
        self,
        workspace: Workspace,
        rows: list[dict],
        has_sources: bool,
        preserve_track_id: str | None = None,
    ) -> None:
        self._current_rows = rows
        if not rows:
            if not has_sources:
                self.empty_title.setText("还没有添加歌曲源")
                self.empty_desc.setText("添加一个或多个本地/网络音乐文件夹作为只读歌曲源，\n即可开始浏览、编辑元数据与歌词并导出。")
                self.empty_btn.setVisible(True)
            else:
                self.empty_title.setText("没有匹配的曲目")
                self.empty_desc.setText("尝试切换筛选视图、清空搜索关键词，或扫描歌曲源。")
                self.empty_btn.setVisible(False)
            self.stack.setCurrentIndex(0)
            return

        self.stack.setCurrentIndex(1)
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        selected_row = -1
        for r_idx, row in enumerate(rows):
            tid = row["track_id"]
            if preserve_track_id and tid == preserve_track_id:
                selected_row = r_idx

            icon_item = QTableWidgetItem()
            icon_item.setIcon(self._get_thumb(workspace, row.get("cover_hash")))
            icon_item.setData(Qt.ItemDataRole.UserRole, tid)
            self.table.setItem(r_idx, 0, icon_item)

            title_item = QTableWidgetItem(row["title"])
            title_item.setData(Qt.ItemDataRole.UserRole, tid)
            self.table.setItem(r_idx, 1, title_item)
            self.table.setItem(r_idx, 2, QTableWidgetItem("; ".join(row["artists"])))
            self.table.setItem(r_idx, 3, QTableWidgetItem(row["album"]))
            dur = format_duration(row.get("duration_ms"))
            self.table.setItem(r_idx, 4, QTableWidgetItem(f"{dur} · {row['source_format'].upper()}"))

            badges: list[str] = []
            if row["is_missing"]:
                badges.append("缺失")
            if row["has_lyrics"]:
                badges.append("词")
            if row["has_cover"]:
                badges.append("图")
            self.table.setItem(r_idx, 5, QTableWidgetItem(" · ".join(badges) if badges else "—"))

        if selected_row >= 0:
            self.table.selectRow(selected_row)
        self.table.blockSignals(False)

    def selected_track_ids(self) -> list[str]:
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        ids: list[str] = []
        for r in rows:
            item = self.table.item(r, 0)
            if item:
                tid = item.data(Qt.ItemDataRole.UserRole)
                if tid:
                    ids.append(str(tid))
        return ids

    def visible_track_ids(self) -> list[str]:
        return [r["track_id"] for r in self._current_rows]

    def _on_selection_changed(self) -> None:
        ids = self.selected_track_ids()
        self.selection_changed.emit(ids)
        if len(ids) == 1:
            self.track_selected.emit(ids[0])
