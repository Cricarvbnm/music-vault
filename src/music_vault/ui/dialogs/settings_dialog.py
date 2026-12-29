"""Workspace settings dialog (custom workspace dir, local cache path, optional ffmpeg override)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...storage.paths import AppSettings, get_default_workspace_dir, save_app_settings
from ...storage.workspace import Workspace


class SettingsDialog(QDialog):
    def __init__(self, workspace: Workspace, app_settings: AppSettings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self.app_settings = app_settings
        self.cfg = workspace.load_config()
        self.workspace_changed: Path | None = None
        self.setWindowTitle("设置")
        self.resize(600, 300)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        ws_row = QHBoxLayout()
        self.ws_edit = QLineEdit(str(workspace.root))
        ws_btn = QPushButton("切换...")
        ws_btn.clicked.connect(self._browse_ws)
        reset_btn = QPushButton("恢复默认")
        reset_btn.clicked.connect(lambda: self.ws_edit.setText(str(get_default_workspace_dir())))
        ws_row.addWidget(self.ws_edit, 1)
        ws_row.addWidget(ws_btn)
        ws_row.addWidget(reset_btn)
        form.addRow("工作数据目录:", ws_row)

        cache_path = workspace.ensure_cache().db_path
        cache_lbl = QLabel(str(cache_path))
        cache_lbl.setObjectName("mutedText")
        cache_lbl.setWordWrap(True)
        form.addRow("本地 SQLite 缓存:", cache_lbl)

        ff_row = QHBoxLayout()
        self.ff_edit = QLineEdit(self.cfg.ffmpeg_path or "")
        self.ff_edit.setPlaceholderText("留空自动使用系统 PATH 或内置 FFmpeg")
        ff_btn = QPushButton("浏览...")
        ff_btn.clicked.connect(self._browse_ffmpeg)
        ff_row.addWidget(self.ff_edit, 1)
        ff_row.addWidget(ff_btn)
        form.addRow("自定义 FFmpeg:", ff_row)

        self.proxy_edit = QLineEdit(self.app_settings.proxy_url or "")
        self.proxy_edit.setPlaceholderText("留空遵循系统代理，例如 http://127.0.0.1:7890 或 socks5://127.0.0.1:7890")
        form.addRow("网络代理:", self.proxy_edit)

        layout.addLayout(form)
        layout.addStretch(1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _browse_ws(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择工作数据目录", self.ws_edit.text())
        if chosen:
            self.ws_edit.setText(chosen)

    def _browse_ffmpeg(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, "选择 ffmpeg 可执行文件")
        if chosen:
            self.ff_edit.setText(chosen)

    def _on_save(self) -> None:
        self.cfg.ffmpeg_path = self.ff_edit.text().strip() or None
        self.workspace.save_config(self.cfg)

        self.app_settings.proxy_url = self.proxy_edit.text().strip()
        target_ws = Path(self.ws_edit.text().strip() or str(get_default_workspace_dir())).resolve()
        if target_ws != self.workspace.root:
            self.workspace_changed = target_ws
        else:
            save_app_settings(self.app_settings)
        self.accept()
