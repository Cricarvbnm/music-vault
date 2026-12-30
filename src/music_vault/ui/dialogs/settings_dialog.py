"""Workspace settings dialog grouped into clean cards."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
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

from ... import __version__
from ...storage.backup import copy_workspace
from ...storage.paths import AppSettings, get_default_workspace_dir, get_local_cache_dir, save_app_settings
from ...storage.workspace import Workspace
from ..icons import localize_button_box, make_icon


class SettingsDialog(QDialog):
    def __init__(
        self, workspace: Workspace, app_settings: AppSettings, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self.app_settings = app_settings
        self.cfg = workspace.load_config()
        self.workspace_changed: Path | None = None
        self.setWindowTitle("设置")
        self.resize(740, 412)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        # Card 1: 工作区与本地缓存
        ws_card = QWidget()
        ws_card.setObjectName("panelCard")
        wcl = QVBoxLayout(ws_card)
        wcl.setContentsMargins(14, 12, 14, 12)
        wcl.setSpacing(10)
        w_hdr = QLabel("工作区与本地缓存")
        w_hdr.setObjectName("cardTitle")
        wcl.addWidget(w_hdr)

        form1 = QFormLayout()
        form1.setSpacing(8)
        ws_row = QHBoxLayout()
        ws_row.setSpacing(6)
        self.ws_edit = QLineEdit(str(workspace.root))
        self.ws_edit.setToolTip(str(workspace.root))
        self.ws_edit.setCursorPosition(0)
        ws_btn = QPushButton("切换...")
        ws_btn.clicked.connect(self._browse_ws)
        reset_btn = QPushButton("恢复默认")
        reset_btn.clicked.connect(self._reset_ws)
        ws_row.addWidget(self.ws_edit, 1)
        ws_row.addWidget(ws_btn)
        ws_row.addWidget(reset_btn)
        form1.addRow("工作数据目录", ws_row)
        copy_btn = QPushButton("复制当前工作区…")
        copy_btn.clicked.connect(self._copy_workspace)
        note = QLabel("切换目录不会迁移数据。副本包含已保存的编辑、封面和配置，不含原曲及导出文件。")
        note.setWordWrap(True)
        note.setObjectName("mutedText")
        form1.addRow(copy_btn, note)

        cache_path = workspace.ensure_cache().db_path
        cache_row = QHBoxLayout()
        cache_row.setSpacing(6)
        cache_lbl = QLabel(str(cache_path))
        cache_lbl.setObjectName("monoText")
        cache_lbl.setWordWrap(True)
        cache_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        open_cache_btn = QPushButton(" 打开目录")
        open_cache_btn.setIcon(make_icon("folder_open", "#cbd5e1", 13))
        open_cache_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(cache_path.parent)))
        )
        cache_row.addWidget(cache_lbl, 1)
        cache_row.addWidget(open_cache_btn)
        form1.addRow("本地 SQLite 缓存", cache_row)
        wcl.addLayout(form1)
        layout.addWidget(ws_card)

        # Card 2: 外部工具与网络代理
        tool_card = QWidget()
        tool_card.setObjectName("panelCard")
        tcl = QVBoxLayout(tool_card)
        tcl.setContentsMargins(14, 12, 14, 12)
        tcl.setSpacing(10)
        t_hdr = QLabel("外部工具与网络代理")
        t_hdr.setObjectName("cardTitle")
        tcl.addWidget(t_hdr)

        form2 = QFormLayout()
        form2.setSpacing(8)
        ff_row = QHBoxLayout()
        ff_row.setSpacing(6)
        self.ff_edit = QLineEdit(self.cfg.ffmpeg_path or "")
        self.ff_edit.setPlaceholderText("可选，留空从系统 PATH 查找（转码、测量响度时需要）")
        self.ws_edit.textChanged.connect(self._workspace_edited)
        self.ff_btn = ff_btn = QPushButton("浏览...")
        ff_btn.clicked.connect(self._browse_ffmpeg)
        ff_row.addWidget(self.ff_edit, 1)
        ff_row.addWidget(ff_btn)
        form2.addRow("自定义 FFmpeg", ff_row)

        self.proxy_edit = QLineEdit(self.app_settings.proxy_url or "")
        self.proxy_edit.setPlaceholderText(
            "留空遵循系统代理，例如 http://127.0.0.1:7890 或 socks5://127.0.0.1:7890"
        )
        form2.addRow("网络代理", self.proxy_edit)
        tcl.addLayout(form2)
        layout.addWidget(tool_card)

        info = QHBoxLayout()
        info.addWidget(QLabel(f"Music Vault  {__version__}    ·    AGPL-3.0-only"))
        info.addStretch()
        logs = QPushButton("打开错误日志目录")
        logs.clicked.connect(self._open_logs)
        info.addWidget(logs)
        repo = QPushButton("项目主页")
        repo.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/Cricarvbnm/music-vault"))
        )
        info.addWidget(repo)
        layout.addLayout(info)
        layout.addStretch(1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        localize_button_box(btns, ok_text="保存设置", cancel_text="取消")
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _workspace_edited(self, value: str) -> None:
        self.ws_edit.setToolTip(value)
        same = Path(value.strip() or str(get_default_workspace_dir())) == self.workspace.root
        self.ff_edit.setEnabled(same)
        self.ff_btn.setEnabled(same)
        self.ff_edit.setToolTip("" if same else "切换后沿用目标工作区的 FFmpeg 设置")

    def _open_logs(self) -> None:
        directory = get_local_cache_dir() / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    def _copy_workspace(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择存放副本的位置，将新建 MusicVault-Backup 子目录")
        if not folder:
            return
        target = Path(folder) / "MusicVault-Backup"
        try:
            copy_workspace(self.workspace, target)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "未能复制工作区", str(exc))
            return
        if (
            QMessageBox.question(self, "副本已保存", f"{target}\n\n保存设置时切换到副本？原工作区会保留。")
            == QMessageBox.StandardButton.Yes
        ):
            self.ws_edit.setText(str(target))
            self.ws_edit.setToolTip(str(target))

    def _reset_ws(self) -> None:
        default_dir = str(get_default_workspace_dir())
        self.ws_edit.setText(default_dir)
        self.ws_edit.setToolTip(default_dir)
        self.ws_edit.setCursorPosition(0)

    def _browse_ws(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择工作数据目录", self.ws_edit.text())
        if chosen:
            self.ws_edit.setText(chosen)
            self.ws_edit.setToolTip(chosen)
            self.ws_edit.setCursorPosition(0)

    def _browse_ffmpeg(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, "选择 ffmpeg 可执行文件")
        if chosen:
            self.ff_edit.setText(chosen)
            self.ff_edit.setCursorPosition(0)

    def _on_save(self) -> None:
        try:
            self._save()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "未能保存设置", str(exc))

    def _save(self) -> None:
        target_ws = Path(self.ws_edit.text().strip() or str(get_default_workspace_dir())).resolve()
        self.pending = self.app_settings.model_copy(update={"proxy_url": self.proxy_edit.text().strip()})
        if target_ws != self.workspace.root:
            if (
                target_ws.is_dir()
                and not (target_ws / "workspace.json").exists()
                and any(target_ws.iterdir())
            ):
                QMessageBox.warning(self, "无法切换工作区", "请选择空文件夹或包含 workspace.json 的工作区。")
                return
            self.workspace_changed = target_ws
        else:
            self.cfg.ffmpeg_path = self.ff_edit.text().strip() or None
            self.workspace.save_config(self.cfg)
            save_app_settings(self.pending)
            self.app_settings.proxy_url = self.pending.proxy_url
        self.accept()
