"""Center track list panel with rounded thumbnails, semantic badges, sorting, and context menu."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QMenu,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...domain.utils import format_duration
from ...i18n import t
from ...storage.workspace import Workspace
from ..icons import make_icon, make_pixmap, placeholder_cover_pixmap, rounded_pixmap

_BADGE_STYLES: dict[str, tuple[str, str, str]] = {
    "缺失": ("#3b1c22", "#f87171", "#6b2b36"),
    "Missing": ("#3b1c22", "#f87171", "#6b2b36"),
    "词": ("#163026", "#4ade80", "#22543d"),
    "Lyr": ("#163026", "#4ade80", "#22543d"),
    "图": ("#162a3f", "#60a5fa", "#25496d"),
    "Cov": ("#162a3f", "#60a5fa", "#25496d"),
}

_SORT_KEY_ROLE = Qt.ItemDataRole.UserRole + 1


class _SortableItem(QTableWidgetItem):
    """Table item that sorts by numeric/custom key in _SORT_KEY_ROLE when present."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        a = self.data(_SORT_KEY_ROLE)
        b = other.data(_SORT_KEY_ROLE)
        if a is not None and b is not None and type(a) is type(b):
            return a < b
        return (self.text() or "").casefold() < (other.text() or "").casefold()


class StatusBadgeDelegate(QStyledItemDelegate):
    """Paints crisp semantic pill badges for the track status column."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # noqa: ANN001
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "").strip()

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Draw row selection/hover background cleanly without text
        if opt.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(opt.rect, QColor("#24365c"))
        elif opt.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(opt.rect, QColor("#1d2331"))
        else:
            bg = index.data(Qt.ItemDataRole.BackgroundRole)
            if isinstance(bg, QColor):
                painter.fillRect(opt.rect, bg)
            elif opt.features & QStyleOptionViewItem.ViewItemFeature.Alternate:
                painter.fillRect(opt.rect, QColor("#181c26"))
            else:
                painter.fillRect(opt.rect, QColor("#141720"))

        tokens = [t.strip() for t in text.split("·") if t.strip() and t.strip() != "—"]
        if not tokens:
            painter.setPen(QColor("#5b667f"))
            painter.drawText(opt.rect, Qt.AlignmentFlag.AlignCenter, "—")
            painter.restore()
            return

        font = QFont(opt.font)
        font.setPointSizeF(max(8.5, font.pointSizeF() - 1.0))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        fm = painter.fontMetrics()

        pill_h = 20
        pad_x = 7
        gap = 4
        widths = [fm.horizontalAdvance(tok) + pad_x * 2 for tok in tokens]
        total_w = sum(widths) + gap * (len(tokens) - 1)
        x = opt.rect.left() + max(6, (opt.rect.width() - total_w) / 2.0)
        y = opt.rect.top() + (opt.rect.height() - pill_h) / 2.0

        for tok, w in zip(tokens, widths, strict=True):
            bg_hex, fg_hex, bd_hex = _BADGE_STYLES.get(tok, ("#252c3c", "#b7c2d9", "#343d52"))
            rect = QRectF(x, y, w, pill_h)
            painter.setBrush(QColor(bg_hex))
            painter.setPen(QColor(bd_hex))
            painter.drawRoundedRect(rect, 5, 5)
            painter.setPen(QColor(fg_hex))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, tok)
            x += w + gap

        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: ANN001
        return QSize(118, 52)


class TrackListPanel(QWidget):
    track_selected = Signal(str)
    selection_changed = Signal(list)
    add_source_requested = Signal()
    scrape_metadata_requested = Signal(str)
    scrape_lyrics_requested = Signal(str)
    batch_scrape_requested = Signal(list)
    export_requested = Signal(list)
    open_folder_requested = Signal(str)
    remove_tracks_requested = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._thumb_cache: dict[str, QIcon] = {}
        self._placeholder_icon = QIcon(placeholder_cover_pixmap(size=38, radius=6))
        self._current_rows: list[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack)

        # Page 0: Polished empty onboarding state
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.setSpacing(10)

        self.empty_icon = QLabel()
        self.empty_icon.setFixedSize(64, 64)
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_icon.setStyleSheet(
            "background-color: #1b2130; border: 1px solid #2b3449; border-radius: 16px;"
        )
        self.empty_icon.setPixmap(make_pixmap("folder_plus", color="#6d8cff", size=28))

        self.empty_title = QLabel(t("track.empty_title"))
        self.empty_title.setStyleSheet("font-size: 17px; font-weight: 700; color: #e8ecf5;")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.empty_desc = QLabel(t("track.empty_body"))
        self.empty_desc.setStyleSheet("color: #8b95ad; font-size: 13px; line-height: 1.5;")
        self.empty_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.empty_btn = QPushButton(t("track.add_first_dir"))
        self.empty_btn.setObjectName("primaryBtn")
        self.empty_btn.setIcon(make_icon("plus", "#ffffff", 15))
        self.empty_btn.setFixedHeight(36)
        self.empty_btn.clicked.connect(self.add_source_requested.emit)

        el.addWidget(self.empty_icon, alignment=Qt.AlignmentFlag.AlignHCenter)
        el.addSpacing(4)
        el.addWidget(self.empty_title)
        el.addWidget(self.empty_desc)
        el.addSpacing(6)
        el.addWidget(self.empty_btn, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.stack.addWidget(empty)

        # Page 1: Track table with rounded cover thumbnails & badge delegate
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            [
                "",
                t("track.col.title"),
                t("track.col.artist"),
                t("track.col.album"),
                t("track.col.duration_format"),
                t("track.col.status"),
            ]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(52)
        self.table.setIconSize(QSize(38, 38))
        self.table.setMouseTracking(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_context_menu)

        self._badge_delegate = StatusBadgeDelegate(self.table)
        self.table.setItemDelegateForColumn(5, self._badge_delegate)

        hdr = self.table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setMinimumSectionSize(48)
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 50)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(3, 130)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(5, 96)

        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.stack.addWidget(self.table)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # Keep Title and Artist generously readable at compact window widths
        compact = self.width() < 600
        self.table.setColumnHidden(3, compact)

    def _get_thumb(self, workspace: Workspace, cover_hash: str | None) -> QIcon:
        if not cover_hash:
            return self._placeholder_icon
        if cover_hash in self._thumb_cache:
            return self._thumb_cache[cover_hash]
        data = workspace.load_cover_bytes(cover_hash)
        if not data:
            return self._placeholder_icon
        pix = QPixmap()
        if not pix.loadFromData(data):
            return self._placeholder_icon
        icon = QIcon(rounded_pixmap(pix, size=38, radius=6))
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
        self._current_rows = list(rows)
        if not rows:
            if not has_sources:
                self.empty_icon.setPixmap(make_pixmap("folder_plus", color="#6d8cff", size=28))
                self.empty_title.setText(t("track.empty_title"))
                self.empty_desc.setText(t("track.empty_body"))
                self.empty_btn.setVisible(True)
            else:
                self.empty_icon.setPixmap(make_pixmap("search", color="#6d7894", size=26))
                self.empty_title.setText(t("track.no_match_title"))
                self.empty_desc.setText(t("track.no_match_body"))
                self.empty_btn.setVisible(False)
            self.stack.setCurrentIndex(0)
            return

        self.stack.setCurrentIndex(1)
        prev_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        selected_row = -1

        for r_idx, row in enumerate(rows):
            tid = row["track_id"]
            if preserve_track_id and tid == preserve_track_id:
                selected_row = r_idx

            icon_item = _SortableItem()
            icon_item.setIcon(self._get_thumb(workspace, row.get("cover_hash")))
            icon_item.setData(Qt.ItemDataRole.UserRole, tid)
            icon_item.setData(_SORT_KEY_ROLE, 1 if row.get("has_cover") else 0)
            self.table.setItem(r_idx, 0, icon_item)

            title_txt = row["title"] or ""
            title_item = _SortableItem(title_txt)
            title_item.setData(Qt.ItemDataRole.UserRole, tid)
            title_item.setToolTip(title_txt)
            self.table.setItem(r_idx, 1, title_item)

            artist_txt = "; ".join(row["artists"])
            artist_item = _SortableItem(artist_txt)
            artist_item.setToolTip(artist_txt)
            self.table.setItem(r_idx, 2, artist_item)

            album_txt = row["album"] or ""
            album_item = _SortableItem(album_txt)
            album_item.setToolTip(album_txt)
            self.table.setItem(r_idx, 3, album_item)

            dur_ms = row.get("duration_ms") or 0
            dur = format_duration(row.get("duration_ms"))
            fmt = str(row.get("source_format") or "").upper()
            dur_item = _SortableItem(f"{dur} · {fmt}")
            dur_item.setData(_SORT_KEY_ROLE, int(dur_ms))
            dur_item.setForeground(QColor("#9aa5be"))
            self.table.setItem(r_idx, 4, dur_item)

            badges: list[str] = []
            if row["is_missing"]:
                badges.append(t("track.badge.missing"))
            if row["has_lyrics"]:
                badges.append(t("track.badge.lyrics"))
            if row["has_cover"]:
                badges.append(t("track.badge.cover"))
            status_text = " · ".join(badges) if badges else "—"
            status_item = _SortableItem(status_text)
            status_item.setData(_SORT_KEY_ROLE, (1 if row["is_missing"] else 0, len(badges)))
            self.table.setItem(r_idx, 5, status_item)

        self.table.setSortingEnabled(prev_sorting)
        if selected_row >= 0:
            self.table.selectRow(selected_row)
        self.table.blockSignals(False)

    def select_track_id(self, track_id: str | None) -> None:
        """Silently restore table selection to a given track_id (no selection signals)."""
        self.table.blockSignals(True)
        try:
            self.table.clearSelection()
            if not track_id:
                return
            for r in range(self.table.rowCount()):
                item = self.table.item(r, 0)
                if item and str(item.data(Qt.ItemDataRole.UserRole) or "") == track_id:
                    self.table.selectRow(r)
                    break
        finally:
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
        ids: list[str] = []
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            if item:
                tid = item.data(Qt.ItemDataRole.UserRole)
                if tid:
                    ids.append(str(tid))
        return ids or [r["track_id"] for r in self._current_rows]

    def _on_selection_changed(self) -> None:
        ids = self.selected_track_ids()
        self.selection_changed.emit(ids)
        if len(ids) == 1:
            self.track_selected.emit(ids[0])

    def _on_context_menu(self, pos: QPoint) -> None:
        row_idx = self.table.rowAt(pos.y())
        if row_idx < 0:
            return
        clicked_item = self.table.item(row_idx, 0)
        clicked_id = str(clicked_item.data(Qt.ItemDataRole.UserRole) or "") if clicked_item else ""
        selected = self.selected_track_ids()
        if clicked_id and clicked_id not in selected:
            self.table.selectRow(row_idx)
            selected = [clicked_id]
        if not selected:
            return

        menu = QMenu(self)
        if len(selected) == 1:
            tid = selected[0]
            actions = {
                menu.addAction(make_icon("sparkles", "#93c5fd", 14), t("track.menu.scrape_meta")): lambda: (
                    self.scrape_metadata_requested.emit(tid)
                ),
                menu.addAction(
                    make_icon("file_text_off", "#93c5fd", 14), t("track.menu.search_lyrics")
                ): lambda: self.scrape_lyrics_requested.emit(tid),
                menu.addAction(make_icon("download", "#cbd5e1", 14), t("track.menu.export_one")): lambda: (
                    self.export_requested.emit([tid])
                ),
                menu.addAction(
                    make_icon("folder_open", "#cbd5e1", 14), t("track.menu.open_folder")
                ): lambda: self.open_folder_requested.emit(tid),
            }
            menu.addSeparator()
            actions[menu.addAction(make_icon("trash", "#f87171", 14), t("track.menu.remove_record"))] = (
                lambda: self.remove_tracks_requested.emit([tid])
            )
        else:
            cnt = len(selected)
            actions = {
                menu.addAction(
                    make_icon("sparkles", "#93c5fd", 14), t("track.menu.batch_scrape", count=cnt)
                ): lambda: self.batch_scrape_requested.emit(selected),
                menu.addAction(
                    make_icon("download", "#cbd5e1", 14), t("track.menu.batch_export", count=cnt)
                ): lambda: self.export_requested.emit(selected),
            }
            menu.addSeparator()
            actions[
                menu.addAction(make_icon("trash", "#f87171", 14), t("track.menu.batch_remove", count=cnt))
            ] = lambda: self.remove_tracks_requested.emit(selected)

        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is not None and (callback := actions.get(chosen)) is not None:
            callback()
