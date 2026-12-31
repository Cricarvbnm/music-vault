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

from ...i18n import t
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
        self.setWindowTitle(t("src_dlg.add_title") if not path else t("src_dlg.edit_title"))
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
        self.name_edit.setPlaceholderText(t("src_dlg.name_placeholder"))

        path_row = QHBoxLayout()
        path_row.setSpacing(6)
        self.path_edit = QLineEdit(path)
        self.path_edit.setPlaceholderText(t("src_dlg.path_placeholder"))
        self.path_edit.setToolTip(path)
        self.path_edit.setCursorPosition(0)
        browse_btn = QPushButton(t("common.browse"))
        browse_btn.clicked.connect(self._browse)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse_btn)

        self.recursive_chk = QCheckBox(t("src_dlg.recursive"))
        self.recursive_chk.setChecked(recursive)

        form.addRow(t("src_dlg.field.name"), self.name_edit)
        form.addRow(t("src_dlg.field.path"), path_row)
        form.addRow(t("src_dlg.field.scan_opts"), self.recursive_chk)
        cl.addLayout(form)
        layout.addWidget(card)

        banner = QWidget()
        banner.setObjectName("infoBanner")
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(12, 8, 12, 8)
        hint_lbl = QLabel(t("src_dlg.readonly_hint"))
        hint_lbl.setStyleSheet("color: #9bb8ff; font-size: 12px;")
        hint_lbl.setWordWrap(True)
        bl.addWidget(hint_lbl)
        layout.addWidget(banner)
        layout.addStretch(1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        localize_button_box(btns, ok_text=t("common.ok"), cancel_text=t("common.cancel"))
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, t("src_dlg.pick_dir"))
        if chosen:
            self.path_edit.setText(chosen)
            self.path_edit.setToolTip(chosen)
            self.path_edit.setCursorPosition(0)
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(chosen).name)

    def _on_accept(self) -> None:
        raw_path = self.path_edit.text().strip()
        if not raw_path or not Path(raw_path).is_dir():
            QMessageBox.warning(self, t("src_dlg.invalid_path_title"), t("src_dlg.invalid_path_body"))
            return
        self.accept()

    def values(self) -> tuple[str, Path, bool]:
        p = Path(self.path_edit.text().strip())
        name = self.name_edit.text().strip() or p.name
        return name, p, self.recursive_chk.isChecked()
