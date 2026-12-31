"""Cover art card widget with click-to-pick, drag-and-drop highlight, and clear actions."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent, QMouseEvent, QPixmap
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ...i18n import t
from ..icons import make_pixmap, rounded_pixmap

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
_COVER_SIZE = 88
_COVER_RADIUS = 10


class _ClickableCoverLabel(QLabel):
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class CoverCard(QWidget):
    cover_changed = Signal(object)  # bytes | None

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._has_cover = False
        self.setFixedWidth(_COVER_SIZE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.preview = _ClickableCoverLabel()
        self.preview.setFixedSize(_COVER_SIZE, _COVER_SIZE)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setToolTip(t("cover.tooltip"))
        self.preview.clicked.connect(self._on_pick)
        layout.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignHCenter)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(4)
        self.pick_btn = QPushButton(t("cover.change"))
        self.pick_btn.setObjectName("microBtn")
        self.pick_btn.setFixedHeight(22)
        self.pick_btn.setToolTip(t("cover.change_tooltip"))
        self.pick_btn.clicked.connect(self._on_pick)

        self.clear_btn = QPushButton(t("cover.clear"))
        self.clear_btn.setObjectName("microBtn")
        self.clear_btn.setFixedHeight(22)
        self.clear_btn.setToolTip(t("cover.clear_tooltip"))
        self.clear_btn.clicked.connect(lambda: self.cover_changed.emit(None))

        btn_row.addWidget(self.pick_btn, 1)
        btn_row.addWidget(self.clear_btn, 1)
        layout.addLayout(btn_row)

        self._apply_preview_style(dragging=False, filled=False)
        self._show_empty()

    @property
    def has_cover(self) -> bool:
        return self._has_cover

    def _apply_preview_style(self, dragging: bool, filled: bool) -> None:
        if dragging:
            self.preview.setStyleSheet(
                f"background-color: #18233a; border: 2px dashed #4f7cff; border-radius: {_COVER_RADIUS}px;"
            )
        elif filled:
            self.preview.setStyleSheet(
                f"background-color: #141720; border: 1px solid #2b3346; border-radius: {_COVER_RADIUS}px;"
            )
        else:
            self.preview.setStyleSheet(
                f"background-color: #151923; border: 1px dashed #354058; border-radius: {_COVER_RADIUS}px;"
            )

    def _show_empty(self, text: str | None = None) -> None:
        resolved_text = text if text is not None else t("cover.drop_or_click")
        self._has_cover = False
        self.clear_btn.setEnabled(False)
        self.preview.setPixmap(QPixmap())
        self.preview.setText("")
        # Build centered icon + hint using child layout only once
        if self.preview.layout() is None:
            inner = QVBoxLayout(self.preview)
            inner.setContentsMargins(6, 6, 6, 6)
            inner.setSpacing(4)
            inner.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._empty_icon = QLabel()
            self._empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._empty_icon.setPixmap(make_pixmap("upload", color="#687490", size=20))
            self._empty_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._empty_lbl = QLabel(resolved_text)
            self._empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._empty_lbl.setStyleSheet("color: #77839e; font-size: 11px; background: transparent;")
            self._empty_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            inner.addWidget(self._empty_icon)
            inner.addWidget(self._empty_lbl)
        else:
            self._empty_lbl.setText(resolved_text)
            self._empty_icon.setVisible(True)
            self._empty_lbl.setVisible(True)
        self._apply_preview_style(dragging=False, filled=False)

    def set_cover_bytes(self, data: bytes | None) -> None:
        if not data:
            self._show_empty()
            return
        pix = QPixmap()
        if not pix.loadFromData(data):
            self._show_empty(t("cover.invalid_title"))
            return
        self._has_cover = True
        self.clear_btn.setEnabled(True)
        if self.preview.layout() is not None:
            self._empty_icon.setVisible(False)
            self._empty_lbl.setVisible(False)
        rounded = rounded_pixmap(pix, size=_COVER_SIZE - 2, radius=_COVER_RADIUS - 1)
        self.preview.setPixmap(rounded)
        self._apply_preview_style(dragging=False, filled=True)

    def _on_pick(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, t("cover.pick_title"), "", "Images (*.jpg *.jpeg *.png *.webp)"
        )
        if path:
            self.cover_changed.emit(Path(path).read_bytes())

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            for u in event.mimeData().urls():
                if u.isLocalFile() and Path(u.toLocalFile()).suffix.lower() in _IMAGE_EXTS:
                    self._apply_preview_style(dragging=True, filled=self._has_cover)
                    event.acceptProposedAction()
                    return

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:  # noqa: N802
        self._apply_preview_style(dragging=False, filled=self._has_cover)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        self._apply_preview_style(dragging=False, filled=self._has_cover)
        for u in event.mimeData().urls():
            if u.isLocalFile():
                p = Path(u.toLocalFile())
                if p.suffix.lower() in _IMAGE_EXTS and p.is_file():
                    self.cover_changed.emit(p.read_bytes())
                    return
