"""Cover art card widget with click-to-pick, drag-and-drop image, and clear actions."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QPixmap
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


class CoverCard(QWidget):
    cover_changed = Signal(object)  # bytes | None

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.preview = QLabel("无封面\n拖入或点击更换")
        self.preview.setFixedSize(124, 124)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet(
            "background-color: #242936; border: 1px dashed #3d465b; border-radius: 10px; color: #7e879c; font-size: 11px;"
        )
        layout.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignHCenter)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        pick_btn = QPushButton("更换")
        pick_btn.setFixedHeight(26)
        pick_btn.clicked.connect(self._on_pick)
        clear_btn = QPushButton("清除")
        clear_btn.setFixedHeight(26)
        clear_btn.clicked.connect(lambda: self.cover_changed.emit(None))
        btn_row.addWidget(pick_btn)
        btn_row.addWidget(clear_btn)
        layout.addLayout(btn_row)

    def set_cover_bytes(self, data: bytes | None) -> None:
        if not data:
            self.preview.setPixmap(QPixmap())
            self.preview.setText("无封面\n拖入或点击更换")
            return
        pix = QPixmap()
        if not pix.loadFromData(data):
            self.preview.setPixmap(QPixmap())
            self.preview.setText("图片无效")
            return
        scaled = pix.scaled(120, 120, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.preview.setText("")
        self.preview.setPixmap(scaled)

    def _on_pick(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择封面图片", "", "Images (*.jpg *.jpeg *.png *.webp)")
        if path:
            self.cover_changed.emit(Path(path).read_bytes())

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for u in event.mimeData().urls():
                if u.isLocalFile() and Path(u.toLocalFile()).suffix.lower() in _IMAGE_EXTS:
                    event.acceptProposedAction()
                    return

    def dropEvent(self, event: QDropEvent) -> None:
        for u in event.mimeData().urls():
            if u.isLocalFile():
                p = Path(u.toLocalFile())
                if p.suffix.lower() in _IMAGE_EXTS and p.is_file():
                    self.cover_changed.emit(p.read_bytes())
                    return
