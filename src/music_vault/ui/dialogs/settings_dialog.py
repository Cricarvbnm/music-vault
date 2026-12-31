"""Workspace settings dialog grouped into clean cards."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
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
from ...i18n import t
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
        self.language_changed: bool = False
        self.setWindowTitle(t("settings.title"))
        self.resize(740, 452)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        # Card 1: Workspace & local cache
        ws_card = QWidget()
        ws_card.setObjectName("panelCard")
        wcl = QVBoxLayout(ws_card)
        wcl.setContentsMargins(14, 12, 14, 12)
        wcl.setSpacing(10)
        w_hdr = QLabel(t("settings.card.workspace"))
        w_hdr.setObjectName("cardTitle")
        wcl.addWidget(w_hdr)

        form1 = QFormLayout()
        form1.setSpacing(8)
        ws_row = QHBoxLayout()
        ws_row.setSpacing(6)
        self.ws_edit = QLineEdit(str(workspace.root))
        self.ws_edit.setToolTip(str(workspace.root))
        self.ws_edit.setCursorPosition(0)
        ws_btn = QPushButton(t("settings.workspace_switch"))
        ws_btn.clicked.connect(self._browse_ws)
        reset_btn = QPushButton(t("settings.workspace_reset"))
        reset_btn.clicked.connect(self._reset_ws)
        ws_row.addWidget(self.ws_edit, 1)
        ws_row.addWidget(ws_btn)
        ws_row.addWidget(reset_btn)
        form1.addRow(t("settings.workspace_dir"), ws_row)
        copy_btn = QPushButton(t("settings.workspace_copy"))
        copy_btn.clicked.connect(self._copy_workspace)
        note = QLabel(t("settings.workspace_note"))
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
        open_cache_btn = QPushButton(f" {t('settings.open_dir')}")
        open_cache_btn.setIcon(make_icon("folder_open", "#cbd5e1", 13))
        open_cache_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(cache_path.parent)))
        )
        cache_row.addWidget(cache_lbl, 1)
        cache_row.addWidget(open_cache_btn)
        form1.addRow(t("settings.sqlite_cache"), cache_row)
        wcl.addLayout(form1)
        layout.addWidget(ws_card)

        # Card 2: General & external tools
        tool_card = QWidget()
        tool_card.setObjectName("panelCard")
        tcl = QVBoxLayout(tool_card)
        tcl.setContentsMargins(14, 12, 14, 12)
        tcl.setSpacing(10)
        t_hdr = QLabel(t("settings.card.general_tools"))
        t_hdr.setObjectName("cardTitle")
        tcl.addWidget(t_hdr)

        form2 = QFormLayout()
        form2.setSpacing(8)
        self.lang_combo = QComboBox()
        self.lang_combo.addItem(t("settings.language.auto"), "auto")
        self.lang_combo.addItem(t("settings.language.zh_CN"), "zh_CN")
        self.lang_combo.addItem(t("settings.language.en_US"), "en_US")
        lang_idx = self.lang_combo.findData(self.app_settings.language)
        self.lang_combo.setCurrentIndex(lang_idx if lang_idx >= 0 else 0)
        form2.addRow(t("settings.language"), self.lang_combo)

        ff_row = QHBoxLayout()
        ff_row.setSpacing(6)
        self.ff_edit = QLineEdit(self.cfg.ffmpeg_path or "")
        self.ff_edit.setPlaceholderText(t("settings.ffmpeg_placeholder"))
        self.ws_edit.textChanged.connect(self._workspace_edited)
        self.ff_btn = ff_btn = QPushButton(t("common.browse"))
        ff_btn.clicked.connect(self._browse_ffmpeg)
        ff_row.addWidget(self.ff_edit, 1)
        ff_row.addWidget(ff_btn)
        form2.addRow(t("settings.ffmpeg"), ff_row)

        self.proxy_edit = QLineEdit(self.app_settings.proxy_url or "")
        self.proxy_edit.setPlaceholderText(t("settings.proxy_placeholder"))
        form2.addRow(t("settings.proxy"), self.proxy_edit)
        tcl.addLayout(form2)
        layout.addWidget(tool_card)

        info = QHBoxLayout()
        info.addWidget(QLabel(f"Music Vault  {__version__}    ·    AGPL-3.0-only"))
        info.addStretch()
        logs = QPushButton(t("settings.open_logs"))
        logs.clicked.connect(self._open_logs)
        info.addWidget(logs)
        repo = QPushButton(t("settings.homepage"))
        repo.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/Cricarvbnm/music-vault"))
        )
        info.addWidget(repo)
        layout.addLayout(info)
        layout.addStretch(1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        localize_button_box(btns, ok_text=t("settings.save"), cancel_text=t("common.cancel"))
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _workspace_edited(self, value: str) -> None:
        self.ws_edit.setToolTip(value)
        same = Path(value.strip() or str(get_default_workspace_dir())) == self.workspace.root
        self.ff_edit.setEnabled(same)
        self.ff_btn.setEnabled(same)
        self.ff_edit.setToolTip("" if same else t("settings.ffmpeg_disabled_tip"))

    def _open_logs(self) -> None:
        directory = get_local_cache_dir() / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory)))

    def _copy_workspace(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, t("settings.dialog.copy_pick_dir"))
        if not folder:
            return
        target = Path(folder) / "MusicVault-Backup"
        try:
            copy_workspace(self.workspace, target)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, t("settings.dialog.copy_failed_title"), str(exc))
            return
        if (
            QMessageBox.question(
                self,
                t("settings.dialog.copy_done_title"),
                t("settings.dialog.copy_done_body", target=target),
            )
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
        chosen = QFileDialog.getExistingDirectory(
            self, t("settings.dialog.pick_workspace"), self.ws_edit.text()
        )
        if chosen:
            self.ws_edit.setText(chosen)
            self.ws_edit.setToolTip(chosen)
            self.ws_edit.setCursorPosition(0)

    def _browse_ffmpeg(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(self, t("settings.dialog.pick_ffmpeg"))
        if chosen:
            self.ff_edit.setText(chosen)
            self.ff_edit.setCursorPosition(0)

    def _on_save(self) -> None:
        try:
            self._save()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, t("settings.dialog.save_failed_title"), str(exc))

    def _save(self) -> None:
        target_ws = Path(self.ws_edit.text().strip() or str(get_default_workspace_dir())).resolve()
        new_lang = str(self.lang_combo.currentData() or "auto")
        self.language_changed = new_lang != self.app_settings.language
        self.pending = self.app_settings.model_copy(
            update={"proxy_url": self.proxy_edit.text().strip(), "language": new_lang}
        )
        if target_ws != self.workspace.root:
            if (
                target_ws.is_dir()
                and not (target_ws / "workspace.json").exists()
                and any(target_ws.iterdir())
            ):
                QMessageBox.warning(
                    self,
                    t("settings.dialog.switch_blocked_title"),
                    t("settings.dialog.switch_blocked_body"),
                )
                return
            self.workspace_changed = target_ws
        else:
            self.cfg.ffmpeg_path = self.ff_edit.text().strip() or None
            self.workspace.save_config(self.cfg)
            save_app_settings(self.pending)
            self.app_settings.proxy_url = self.pending.proxy_url
            self.app_settings.language = self.pending.language
        if self.language_changed:
            QMessageBox.information(
                self,
                t("settings.dialog.restart_title"),
                t("settings.dialog.restart_body"),
            )
        self.accept()
