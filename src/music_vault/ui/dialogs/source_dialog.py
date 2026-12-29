"""Add / edit read-only local directory dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..icons import localize_button_box


class SourceDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        name: str = "",
        path: str = "",
        recursive: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("添加本地音乐目录" if not path else "编辑本地音乐目录")
        self.resize(600, 260)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        card = QWidget()
        card.setObjectName("panelCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 12, 14, 12)
        form = QFormLayout()
        form.setSpacing(10)

        self.name_edit = QLineEdit(name)
        self.name_edit.setPlaceholderText("例如：本地收藏、无损专辑（留空自动取文件夹名）")

        path_row = QHBoxLayout()
        path_row.setSpacing(6)
        self.path_edit = QLineEdit(path)
        self.path_edit.setPlaceholderText("选择音乐文件夹路径...")
        self.path_edit.setToolTip(path)
        self.path_edit.setCursorPosition(0)
        browse_btn = QPushButton("浏览...")
        browse_btn.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse_btn)

        self.recursive_chk = QCheckBox("递归扫描子文件夹")
        self.recursive_chk.setChecked(recursive)

        form.addRow("目录名称", self.name_edit)
        form.addRow("文件夹路径", path_row)
        form.addRow("扫描选项", self.recursive_chk)
        cl.addLayout(form)
        layout.addWidget(card)

        banner = QWidget()
        banner.setObjectName("infoBanner")
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(12, 8, 12, 8)
        hint_lbl = QLabel("提示：软件仅以只读方式扫描此目录，永远不会修改、移动或删除你的原始音频文件。")
        hint_lbl.setStyleSheet("color: #9bb8ff; font-size: 12px;")
        hint_lbl.setWordWrap(True)
        bl.addWidget(hint_lbl)
        layout.addWidget(banner)
        layout.addStretch(1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        localize_button_box(btns, ok_text="确定", cancel_text="取消")
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择音乐文件夹")
        if chosen:
            self.path_edit.setText(chosen)
            self.path_edit.setToolTip(chosen)
            self.path_edit.setCursorPosition(0)
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(chosen).name)

    def _on_accept(self) -> None:
        raw_path = self.path_edit.text().strip()
        if not raw_path or not Path(raw_path).is_dir():
            QMessageBox.warning(self, "路径无效", "请选择一个存在的文件夹。")
            return
        self.accept()

    def values(self) -> tuple[str, Path, bool]:
        p = Path(self.path_edit.text().strip())
        name = self.name_edit.text().strip() or p.name
        return name, p, self.recursive_chk.isChecked()
