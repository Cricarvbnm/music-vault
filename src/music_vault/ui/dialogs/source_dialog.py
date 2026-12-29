"""Add / edit read-only directory music source dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class SourceDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        name: str = "",
        path: str = "",
        recursive: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("添加目录歌曲源" if not path else "编辑目录歌曲源")
        self.resize(520, 220)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.name_edit = QLineEdit(name)
        self.name_edit.setPlaceholderText("例如：本地收藏、无损专辑（留空自动取文件夹名）")

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(path)
        self.path_edit.setPlaceholderText("选择音乐文件夹路径...")
        browse_btn = QPushButton("浏览...")
        browse_btn.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse_btn)

        self.recursive_chk = QCheckBox("递归扫描子文件夹")
        self.recursive_chk.setChecked(recursive)

        form.addRow("源名称:", self.name_edit)
        form.addRow("文件夹:", path_row)
        form.addRow("选项:", self.recursive_chk)
        layout.addLayout(form)

        hint_lbl = QLabel("提示：软件仅以只读方式扫描此目录，不会修改、移动或删除你的原文件。")
        hint_lbl.setObjectName("mutedText")
        hint_lbl.setWordWrap(True)
        layout.addWidget(hint_lbl)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择音乐文件夹")
        if chosen:
            self.path_edit.setText(chosen)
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
