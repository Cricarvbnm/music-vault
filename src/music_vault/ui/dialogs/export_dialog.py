"""Export profile manager (with live path template preview) and quick export runner dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...audio.exporter import format_export_rel_path
from ...domain.models import ExportProfile, TrackMeta, TrackSourceRef
from ...domain.utils import generate_id
from ...storage.workspace import Workspace

_SAMPLE_META = TrackMeta(
    track_id="trk_sample",
    title="Sample Track",
    artists=["Artist A", "Artist B"],
    album="Demo Album",
    album_artists=["Artist A"],
    track_number=3,
    year="2025",
    source=TrackSourceRef(
        source_id="src_demo",
        rel_path="sample.flac",
        format="flac",
        size_bytes=1024,
        fast_sha256="0" * 64,
    ),
)


class ExportProfilesDialog(QDialog):
    def __init__(self, workspace: Workspace, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self.cfg = workspace.load_config()
        self.setWindowTitle("导出配置 (Export Profiles)")
        self.resize(620, 500)

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("选择配置:"))
        self.combo = QComboBox()
        for p in self.cfg.export_profiles:
            self.combo.addItem(p.name, p.id)
        self.combo.currentIndexChanged.connect(self._load_selected)
        top.addWidget(self.combo, 1)
        new_btn = QPushButton("新建")
        new_btn.clicked.connect(self._on_new)
        del_btn = QPushButton("删除")
        del_btn.clicked.connect(self._on_delete)
        top.addWidget(new_btn)
        top.addWidget(del_btn)
        layout.addLayout(top)

        form = QFormLayout()
        self.name_edit = QLineEdit()

        out_row = QHBoxLayout()
        self.out_dir_edit = QLineEdit()
        self.out_dir_edit.setPlaceholderText("留空默认输出到 <workspace>/exports/<profile_id>")
        out_btn = QPushButton("浏览...")
        out_btn.clicked.connect(self._browse_out_dir)
        out_row.addWidget(self.out_dir_edit, 1)
        out_row.addWidget(out_btn)

        self.tpl_edit = QLineEdit()
        self.tpl_edit.setPlaceholderText("变量: {source} {title} {artists} {album_artist} {album} {track_number} {year}")
        self.tpl_edit.textChanged.connect(self._update_preview)
        self.preview_lbl = QLabel("")
        self.preview_lbl.setObjectName("mutedText")

        self.fmt_combo = QComboBox()
        self.fmt_combo.addItems(["mp3-v0", "passthrough", "flac"])
        self.fmt_combo.currentTextChanged.connect(self._update_preview)

        self.loud_combo = QComboBox()
        self.loud_combo.addItems(["replaygain", "bake", "none"])

        self.lufs_spin = QDoubleSpinBox()
        self.lufs_spin.setRange(-36.0, -6.0)
        self.lufs_spin.setSingleStep(0.5)

        self.tp_spin = QDoubleSpinBox()
        self.tp_spin.setRange(-6.0, 0.0)
        self.tp_spin.setSingleStep(0.5)

        self.sr_spin = QSpinBox()
        self.sr_spin.setRange(8000, 192000)
        self.sr_spin.setSingleStep(100)

        self.inc_comp_chk = QCheckBox("将作曲同时写入 ARTIST 标签以方便播放器搜索")

        self.lyr_mode_combo = QComboBox()
        self.lyr_mode_combo.addItems(["embed", "sidecar", "both", "none"])

        self.lyr_tpl_combo = QComboBox()
        self.lyr_tpl_combo.addItems(["bilingual_same_ts", "original_only", "bilingual_inline"])

        self.lyr_lang_edit = QLineEdit()
        self.lyr_lang_edit.setPlaceholderText("留空自动选择首个可用译文语言，例如 zh / en")

        form.addRow("配置名称:", self.name_edit)
        form.addRow("输出根目录:", out_row)
        form.addRow("路径模板:", self.tpl_edit)
        form.addRow("路径预览:", self.preview_lbl)
        form.addRow("格式策略:", self.fmt_combo)
        form.addRow("响度策略:", self.loud_combo)
        form.addRow("目标响度 (LUFS):", self.lufs_spin)
        form.addRow("真峰值上限 (dBTP):", self.tp_spin)
        form.addRow("采样率 (Hz):", self.sr_spin)
        form.addRow("多作者兜底:", self.inc_comp_chk)
        form.addRow("歌词输出:", self.lyr_mode_combo)
        form.addRow("双语排版:", self.lyr_tpl_combo)
        form.addRow("首选译文语言:", self.lyr_lang_edit)
        layout.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

        self._active_idx = 0
        if self.cfg.export_profiles:
            self._load_selected(0)

    def _browse_out_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择导出根目录")
        if chosen:
            self.out_dir_edit.setText(chosen)

    def _store_active(self) -> None:
        if not (0 <= self._active_idx < len(self.cfg.export_profiles)):
            return
        cur = self.cfg.export_profiles[self._active_idx]
        self.cfg.export_profiles[self._active_idx] = ExportProfile(
            id=cur.id,
            name=self.name_edit.text().strip() or cur.id,
            output_dir=self.out_dir_edit.text().strip(),
            path_template=self.tpl_edit.text().strip() or "{source}/{title} - {artists}",
            format=self.fmt_combo.currentText(),  # type: ignore[arg-type]
            loudness=self.loud_combo.currentText(),  # type: ignore[arg-type]
            target_lufs=self.lufs_spin.value(),
            true_peak_db=self.tp_spin.value(),
            sample_rate=self.sr_spin.value(),
            include_composers_in_artists=self.inc_comp_chk.isChecked(),
            lyrics_mode=self.lyr_mode_combo.currentText(),  # type: ignore[arg-type]
            lyrics_template=self.lyr_tpl_combo.currentText(),  # type: ignore[arg-type]
            lyrics_translation_lang=self.lyr_lang_edit.text().strip(),
        )
        self.combo.setItemText(self._active_idx, self.cfg.export_profiles[self._active_idx].name)

    def _load_selected(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.cfg.export_profiles):
            return
        if hasattr(self, "_active_idx") and 0 <= self._active_idx < len(self.cfg.export_profiles) and self._active_idx != idx:
            self._store_active()
        self._active_idx = idx
        p = self.cfg.export_profiles[idx]
        self.name_edit.setText(p.name)
        self.out_dir_edit.setText(p.output_dir)
        self.tpl_edit.setText(p.path_template)
        self.fmt_combo.setCurrentText(p.format)
        self.loud_combo.setCurrentText(p.loudness)
        self.lufs_spin.setValue(p.target_lufs)
        self.tp_spin.setValue(p.true_peak_db)
        self.sr_spin.setValue(p.sample_rate)
        self.inc_comp_chk.setChecked(p.include_composers_in_artists)
        self.lyr_mode_combo.setCurrentText(p.lyrics_mode)
        self.lyr_tpl_combo.setCurrentText(p.lyrics_template)
        self.lyr_lang_edit.setText(p.lyrics_translation_lang)
        self._update_preview()

    def _update_preview(self) -> None:
        try:
            temp = ExportProfile(
                id="preview",
                name="preview",
                path_template=self.tpl_edit.text().strip() or "{title}",
                format=self.fmt_combo.currentText(),  # type: ignore[arg-type]
            )
            rel = format_export_rel_path(_SAMPLE_META, "MyMusic", temp)
            self.preview_lbl.setText(rel)
        except Exception as exc:
            self.preview_lbl.setText(f"模板错误: {exc}")

    def _on_new(self) -> None:
        self._store_active()
        name, ok = QInputDialog.getText(self, "新建导出配置", "配置名称:")
        if not ok or not name.strip():
            return
        prof = ExportProfile(id=generate_id("prf", 8), name=name.strip())
        self.cfg.export_profiles.append(prof)
        self.combo.addItem(prof.name, prof.id)
        self.combo.setCurrentIndex(len(self.cfg.export_profiles) - 1)

    def _on_delete(self) -> None:
        if len(self.cfg.export_profiles) <= 1:
            QMessageBox.warning(self, "无法删除", "至少需要保留一个导出配置。")
            return
        idx = self.combo.currentIndex()
        if idx < 0:
            return
        self.cfg.export_profiles.pop(idx)
        self._active_idx = -1
        self.combo.removeItem(idx)

    def _on_save(self) -> None:
        self._store_active()
        self.workspace.save_config(self.cfg)
        self.accept()


class ExportRunDialog(QDialog):
    def __init__(self, track_count: int, profiles: list[ExportProfile], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("导出曲目")
        self.resize(420, 170)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"准备导出 <b>{track_count}</b> 首曲目："))
        form = QFormLayout()
        self.profile_combo = QComboBox()
        for p in profiles:
            self.profile_combo.addItem(p.name, p.id)
        self.force_chk = QCheckBox("强制重新编码与写入（忽略增量跳过）")
        form.addRow("导出配置:", self.profile_combo)
        form.addRow("选项:", self.force_chk)
        layout.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText("开始导出")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def values(self) -> tuple[str, bool]:
        return str(self.profile_combo.currentData()), self.force_chk.isChecked()
