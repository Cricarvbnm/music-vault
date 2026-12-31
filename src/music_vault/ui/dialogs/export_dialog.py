"""Export profile manager (grouped cards + live preview) and quick export runner dialog."""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from PySide6.QtCore import Qt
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
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...audio.exporter import format_export_rel_path
from ...audio.loudness import describe_export_behavior
from ...audio.lyrics import compile_lyrics
from ...domain.models import (
    ExportProfile,
    LyricLine,
    LyricsDocument,
    LyricsFormat,
    LyricsLayout,
    LyricsRubyMode,
    LyricWord,
    TrackMeta,
    TrackSourceRef,
)
from ...domain.utils import DEFAULT_RUBY_TEMPLATE, RUBY_TEMPLATE_PRESETS, generate_id, validate_ruby_template
from ...i18n import t
from ...storage.workspace import Workspace
from ..icons import localize_button_box, make_icon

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


def _format_options() -> list[tuple[str, str]]:
    return [
        (t("export.fmt.original"), "original"),
        (t("export.fmt.mp3_v0"), "mp3-v0"),
        (t("export.fmt.flac"), "flac"),
    ]


def _loudness_options() -> list[tuple[str, str]]:
    return [
        (t("export.loud.replaygain"), "replaygain"),
        (t("export.loud.bake"), "bake"),
        (t("export.loud.none"), "none"),
    ]


def _bake_mode_options() -> list[tuple[str, str]]:
    return [
        (t("export.bake.linear"), "linear"),
        (t("export.bake.loudnorm"), "loudnorm"),
    ]


def _sample_rate_options() -> list[tuple[str, int | None]]:
    return [
        (t("export.sr.source"), None),
        (t("export.sr.44100"), 44100),
        (t("export.sr.48000"), 48000),
    ]


def _lufs_presets() -> list[tuple[str, float, str]]:
    return [
        ("-18", -18.0, t("export.lufs.preset.18")),
        ("-16", -16.0, t("export.lufs.preset.16")),
        ("-14", -14.0, t("export.lufs.preset.14")),
    ]


def _lyrics_mode_options() -> list[tuple[str, str]]:
    return [
        (t("export.lyr_mode.embed"), "embed"),
        (t("export.lyr_mode.sidecar"), "sidecar"),
        (t("export.lyr_mode.both"), "both"),
        (t("export.lyr_mode.none"), "none"),
    ]


def _lyrics_format_options() -> list[tuple[str, str]]:
    return [
        (t("export.lyr_fmt.lrc"), "lrc"),
        (t("export.lyr_fmt.elrc"), "elrc"),
        (t("export.lyr_fmt.ttml"), "ttml"),
    ]


def _lyrics_layout_options() -> list[tuple[str, str]]:
    return [
        (t("export.lyr_layout.same_ts"), "same_ts"),
        (t("export.lyr_layout.inline"), "inline"),
    ]


def _lyrics_ruby_mode_options() -> list[tuple[str, str]]:
    return [
        (t("export.ruby.none"), "none"),
        (t("export.ruby.inline"), "inline"),
        (t("export.ruby.separate_line"), "separate_line"),
        (t("export.ruby.reading_only"), "reading_only"),
    ]


_SAMPLE_LYRICS = LyricsDocument(
    lang="ja",
    lines=[
        LyricLine(
            start_ms=12_340,
            end_ms=15_800,
            text="春の風が吹く",
            ruby="{春|はる}の{風|かぜ}が{吹|ふ}く",
            words=[
                LyricWord(start_ms=12_340, end_ms=13_200, text="春の"),
                LyricWord(start_ms=13_200, end_ms=14_500, text="風が"),
                LyricWord(start_ms=14_500, end_ms=15_800, text="吹く"),
            ],
            translations={"zh": "春风吹拂"},
        )
    ],
)


def _fill_combo(combo: QComboBox, options: Sequence[tuple[str, object]]) -> None:
    combo.clear()
    for label, value in options:
        combo.addItem(label, value)


def _select_combo_data(combo: QComboBox, value: object) -> None:
    idx = combo.findData(value)
    if idx >= 0:
        combo.setCurrentIndex(idx)


class ExportProfilesDialog(QDialog):
    def __init__(self, workspace: Workspace, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.workspace = workspace
        self.cfg = workspace.load_config()
        self.setWindowTitle(t("export.profiles.title"))
        self.resize(740, 800)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        # Profile selector bar
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel(t("export.profiles.current")))
        self.combo = QComboBox()
        for p in self.cfg.export_profiles:
            self.combo.addItem(p.name, p.id)
        self.combo.currentIndexChanged.connect(self._load_selected)
        top.addWidget(self.combo, 1)
        new_btn = QPushButton(t("export.profiles.new"))
        new_btn.setIcon(make_icon("plus", "#cbd5e1", 13))
        new_btn.clicked.connect(self._on_new)
        del_btn = QPushButton(t("export.profiles.delete"))
        del_btn.setObjectName("dangerGhostBtn")
        del_btn.clicked.connect(self._on_delete)
        top.addWidget(new_btn)
        top.addWidget(del_btn)
        outer.addLayout(top)

        # Scrollable grouped cards
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 4, 0)
        bl.setSpacing(12)

        # Group 1: 基础与路径
        c1, f1 = self._make_section(t("export.sec.paths"))
        self.name_edit = QLineEdit()

        out_row = QHBoxLayout()
        out_row.setSpacing(6)
        self.out_dir_edit = QLineEdit()
        self.out_dir_edit.setPlaceholderText(t("export.out_dir_placeholder"))
        out_btn = QPushButton(t("common.browse"))
        out_btn.clicked.connect(self._browse_out_dir)
        out_row.addWidget(self.out_dir_edit, 1)
        out_row.addWidget(out_btn)

        self.tpl_edit = QLineEdit()
        self.tpl_edit.setPlaceholderText(t("export.tpl_placeholder"))
        self.tpl_edit.textChanged.connect(self._update_preview)
        self.preview_lbl = QLabel("")
        self.preview_lbl.setObjectName("monoText")
        self.preview_lbl.setWordWrap(True)

        f1.addRow(t("export.field.name"), self.name_edit)
        f1.addRow(t("export.field.out_dir"), out_row)
        f1.addRow(t("export.field.path_tpl"), self.tpl_edit)
        f1.addRow(t("export.field.path_preview"), self.preview_lbl)
        bl.addWidget(c1)

        # Group 2: 音频与响度
        c2, f2 = self._make_section(t("export.sec.audio"))
        self._audio_form = f2

        self.fmt_combo = QComboBox()
        _fill_combo(self.fmt_combo, _format_options())
        self.fmt_combo.currentIndexChanged.connect(self._on_strategy_changed)

        self.loud_combo = QComboBox()
        _fill_combo(self.loud_combo, _loudness_options())
        self.loud_combo.currentIndexChanged.connect(self._on_strategy_changed)

        self.bake_mode_combo = QComboBox()
        _fill_combo(self.bake_mode_combo, _bake_mode_options())
        self.bake_mode_combo.currentIndexChanged.connect(self._on_strategy_changed)

        self.lufs_row_widget = QWidget()
        lufs_row = QHBoxLayout(self.lufs_row_widget)
        lufs_row.setContentsMargins(0, 0, 0, 0)
        lufs_row.setSpacing(6)
        self.lufs_spin = QDoubleSpinBox()
        self.lufs_spin.setRange(-30.0, -6.0)
        self.lufs_spin.setSingleStep(0.5)
        self.lufs_spin.setSuffix(" LUFS")
        self.lufs_spin.valueChanged.connect(self._on_strategy_changed)
        lufs_row.addWidget(self.lufs_spin, 1)
        self._lufs_preset_btns: list[QPushButton] = []
        for label, val, tip in _lufs_presets():
            btn = QPushButton(label)
            btn.setObjectName("microBtn")
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _checked=False, v=val: self.lufs_spin.setValue(v))
            lufs_row.addWidget(btn)
            self._lufs_preset_btns.append(btn)

        self.tp_spin = QDoubleSpinBox()
        self.tp_spin.setRange(-6.0, 0.0)
        self.tp_spin.setSingleStep(0.5)
        self.tp_spin.setSuffix(" dBTP")
        self.tp_spin.valueChanged.connect(self._on_strategy_changed)

        self.sr_combo = QComboBox()
        _fill_combo(self.sr_combo, _sample_rate_options())
        self.sr_combo.currentIndexChanged.connect(self._on_strategy_changed)

        self.loud_warn_lbl = QLabel("")
        self.loud_warn_lbl.setObjectName("warnText")
        self.loud_warn_lbl.setWordWrap(True)
        self.loud_warn_lbl.setVisible(False)

        self.behavior_lbl = QLabel("")
        self.behavior_lbl.setObjectName("behaviorBanner")
        self.behavior_lbl.setWordWrap(True)

        self.inc_comp_chk = QCheckBox(t("export.inc_composers"))

        f2.addRow(t("export.field.format"), self.fmt_combo)
        f2.addRow(t("export.field.loudness"), self.loud_combo)
        f2.addRow(t("export.field.bake_mode"), self.bake_mode_combo)
        f2.addRow(t("export.field.target_lufs"), self.lufs_row_widget)
        f2.addRow(t("export.field.true_peak"), self.tp_spin)
        f2.addRow(t("export.field.sample_rate"), self.sr_combo)
        f2.addRow("", self.loud_warn_lbl)
        f2.addRow("", self.behavior_lbl)
        f2.addRow(t("export.field.multi_artist_fallback"), self.inc_comp_chk)
        bl.addWidget(c2)

        # Group 3: 歌词导出
        c3, f3 = self._make_section(t("export.sec.lyrics"))
        self._lyrics_form = f3
        self.lyr_mode_combo = QComboBox()
        _fill_combo(self.lyr_mode_combo, _lyrics_mode_options())
        self.lyr_mode_combo.currentIndexChanged.connect(self._on_strategy_changed)

        self.lyr_format_combo = QComboBox()
        _fill_combo(self.lyr_format_combo, _lyrics_format_options())
        self.lyr_format_combo.currentIndexChanged.connect(self._on_strategy_changed)

        self.lyr_ruby_mode_combo = QComboBox()
        _fill_combo(self.lyr_ruby_mode_combo, _lyrics_ruby_mode_options())
        self.lyr_ruby_mode_combo.currentIndexChanged.connect(self._on_strategy_changed)

        self.lyr_ruby_tpl_combo = QComboBox()
        self.lyr_ruby_tpl_combo.setEditable(True)
        for label, tpl_val in RUBY_TEMPLATE_PRESETS:
            self.lyr_ruby_tpl_combo.addItem(tpl_val, tpl_val)
            self.lyr_ruby_tpl_combo.setItemData(
                self.lyr_ruby_tpl_combo.count() - 1, label, role=3
            )  # Qt.ToolTipRole
        self.lyr_ruby_tpl_combo.setCurrentText(DEFAULT_RUBY_TEMPLATE)
        self.lyr_ruby_tpl_combo.currentTextChanged.connect(self._on_strategy_changed)

        self.lyr_trans_chk = QCheckBox(t("export.export_translation"))
        self.lyr_trans_chk.setChecked(True)
        self.lyr_trans_chk.toggled.connect(self._on_strategy_changed)

        self.lyr_lang_edit = QLineEdit()
        self.lyr_lang_edit.setPlaceholderText(t("export.lyr_lang_placeholder"))
        self.lyr_lang_edit.textChanged.connect(self._on_strategy_changed)

        self.lyr_layout_combo = QComboBox()
        _fill_combo(self.lyr_layout_combo, _lyrics_layout_options())
        self.lyr_layout_combo.currentIndexChanged.connect(self._on_strategy_changed)

        self.lyr_preview_lbl = QLabel("")
        self.lyr_preview_lbl.setObjectName("monoText")
        self.lyr_preview_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.lyr_preview_lbl.setWordWrap(True)

        f3.addRow(t("export.field.lyr_mode"), self.lyr_mode_combo)
        f3.addRow(t("export.field.lyr_format"), self.lyr_format_combo)
        f3.addRow(t("export.field.ruby_mode"), self.lyr_ruby_mode_combo)
        f3.addRow(t("export.field.ruby_tpl"), self.lyr_ruby_tpl_combo)
        f3.addRow(t("export.field.trans_opt"), self.lyr_trans_chk)
        f3.addRow(t("export.field.lyr_lang"), self.lyr_lang_edit)
        f3.addRow(t("export.field.lyr_layout"), self.lyr_layout_combo)
        f3.addRow(t("export.field.format_preview"), self.lyr_preview_lbl)
        bl.addWidget(c3)
        bl.addStretch(1)

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        localize_button_box(btns, ok_text=t("export.save_profiles"), cancel_text=t("common.cancel"))
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        outer.addWidget(btns)

        self._active_idx = 0
        if self.cfg.export_profiles:
            self._load_selected(0)

    @staticmethod
    def _make_section(title: str) -> tuple[QWidget, QFormLayout]:
        card = QWidget()
        card.setObjectName("panelCard")
        vl = QVBoxLayout(card)
        vl.setContentsMargins(14, 10, 14, 10)
        vl.setSpacing(8)
        hdr = QLabel(title)
        hdr.setObjectName("cardTitle")
        vl.addWidget(hdr)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(6)
        vl.addLayout(form)
        return card, form

    def _draft_profile(self) -> ExportProfile:
        cur_id = "preview"
        cur_lra = 50.0
        if 0 <= getattr(self, "_active_idx", -1) < len(self.cfg.export_profiles):
            cur = self.cfg.export_profiles[self._active_idx]
            cur_id = cur.id
            cur_lra = cur.lra_target
        sr_data = self.sr_combo.currentData()
        return ExportProfile.model_validate(
            dict(
                id=cur_id,
                name=self.name_edit.text().strip() or cur_id,
                output_dir=self.out_dir_edit.text().strip(),
                path_template=self.tpl_edit.text().strip() or "{source}/{title} - {artists}",
                format=str(self.fmt_combo.currentData() or "mp3-v0"),
                loudness=str(self.loud_combo.currentData() or "replaygain"),
                bake_mode=str(self.bake_mode_combo.currentData() or "linear"),
                target_lufs=self.lufs_spin.value(),
                true_peak_db=self.tp_spin.value(),
                lra_target=cur_lra,
                sample_rate=int(sr_data) if sr_data is not None else None,
                include_composers_in_artists=self.inc_comp_chk.isChecked(),
                lyrics_mode=str(self.lyr_mode_combo.currentData() or "embed"),
                lyrics_format=str(self.lyr_format_combo.currentData() or "lrc"),
                lyrics_layout=str(self.lyr_layout_combo.currentData() or "same_ts"),
                lyrics_include_translation=self.lyr_trans_chk.isChecked(),
                lyrics_translation_lang=self.lyr_lang_edit.text().strip(),
                lyrics_ruby_mode=str(self.lyr_ruby_mode_combo.currentData() or "none"),
                lyrics_ruby_template=self.lyr_ruby_tpl_combo.currentText().strip() or DEFAULT_RUBY_TEMPLATE,
            )
        )

    def _set_sample_rate_combo(self, sample_rate: int | None) -> None:
        self.sr_combo.blockSignals(True)
        try:
            _fill_combo(self.sr_combo, _sample_rate_options())
            if sample_rate is not None and self.sr_combo.findData(sample_rate) < 0:
                self.sr_combo.addItem(t("export.sr.custom", khz=f"{sample_rate / 1000:g}"), sample_rate)
            _select_combo_data(self.sr_combo, sample_rate)
        finally:
            self.sr_combo.blockSignals(False)

    def _on_strategy_changed(self) -> None:
        fmt_val = str(self.fmt_combo.currentData() or "mp3-v0")
        loud_val = str(self.loud_combo.currentData() or "replaygain")
        lyr_val = str(self.lyr_mode_combo.currentData() or "embed")

        is_bake = loud_val == "bake"
        has_loud = loud_val != "none"
        can_reencode = fmt_val != "original" or is_bake

        self.bake_mode_combo.setEnabled(is_bake)
        self._audio_form.setRowVisible(self.bake_mode_combo, is_bake)

        self.lufs_spin.setEnabled(has_loud)
        for btn in self._lufs_preset_btns:
            btn.setEnabled(has_loud)
        self._audio_form.setRowVisible(self.lufs_row_widget, has_loud)

        self.tp_spin.setEnabled(is_bake)
        self._audio_form.setRowVisible(self.tp_spin, is_bake)

        self.sr_combo.setEnabled(can_reencode)

        has_lyr = lyr_val != "none"
        lyr_fmt_val = str(self.lyr_format_combo.currentData() or "lrc")
        is_ttml = lyr_fmt_val == "ttml"
        ruby_mode_val = str(self.lyr_ruby_mode_combo.currentData() or "none")
        is_inline_ruby = has_lyr and ruby_mode_val == "inline" and not is_ttml
        has_trans = has_lyr and self.lyr_trans_chk.isChecked()
        needs_layout = has_lyr and (not is_ttml) and (has_trans or ruby_mode_val == "separate_line")

        self.lyr_format_combo.setEnabled(has_lyr)
        self.lyr_ruby_mode_combo.setEnabled(has_lyr)
        self.lyr_ruby_tpl_combo.setEnabled(is_inline_ruby)
        self._lyrics_form.setRowVisible(self.lyr_ruby_tpl_combo, is_inline_ruby)
        self.lyr_trans_chk.setEnabled(has_lyr)
        self.lyr_lang_edit.setEnabled(has_trans)
        self.lyr_layout_combo.setEnabled(needs_layout)
        self._lyrics_form.setRowVisible(self.lyr_layout_combo, has_lyr and not is_ttml)

        if not has_lyr:
            self.lyr_preview_lbl.setText(t("export.lyr_mode.none"))
        else:
            ruby_tpl_val = self.lyr_ruby_tpl_combo.currentText().strip() or DEFAULT_RUBY_TEMPLATE
            try:
                if is_inline_ruby:
                    validate_ruby_template(ruby_tpl_val)
                preview_text = compile_lyrics(
                    _SAMPLE_LYRICS,
                    fmt=cast(LyricsFormat, lyr_fmt_val),
                    trans_lang=self.lyr_lang_edit.text().strip(),
                    layout=cast(LyricsLayout, str(self.lyr_layout_combo.currentData() or "same_ts")),
                    include_translation=self.lyr_trans_chk.isChecked(),
                    ruby_mode=cast(LyricsRubyMode, ruby_mode_val),
                    ruby_template=ruby_tpl_val,
                    duration_ms=16_000,
                )
                self.lyr_preview_lbl.setText(preview_text)
            except ValueError as exc:
                self.lyr_preview_lbl.setText(t("lyrics.ruby_tpl_invalid", error=exc))

        try:
            behavior = describe_export_behavior(self._draft_profile())
            self.behavior_lbl.setText(behavior.summary)
            if behavior.warnings:
                self.loud_warn_lbl.setText("\n".join(behavior.warnings))
                self.loud_warn_lbl.setVisible(True)
                self._audio_form.setRowVisible(self.loud_warn_lbl, True)
            else:
                self.loud_warn_lbl.setText("")
                self.loud_warn_lbl.setVisible(False)
                self._audio_form.setRowVisible(self.loud_warn_lbl, False)
        except ValueError as exc:
            self.behavior_lbl.setText(t("export.config_error", error=exc))
            self.loud_warn_lbl.setText("")
            self.loud_warn_lbl.setVisible(False)
            self._audio_form.setRowVisible(self.loud_warn_lbl, False)

        self._update_preview()

    def _browse_out_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, t("export.pick_out_dir"))
        if chosen:
            self.out_dir_edit.setText(chosen)

    def _store_active(self) -> None:
        if not (0 <= self._active_idx < len(self.cfg.export_profiles)):
            return
        self.cfg.export_profiles[self._active_idx] = self._draft_profile()
        self.combo.setItemText(self._active_idx, self.cfg.export_profiles[self._active_idx].name)

    def _load_selected(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.cfg.export_profiles):
            return
        if (
            hasattr(self, "_active_idx")
            and 0 <= self._active_idx < len(self.cfg.export_profiles)
            and self._active_idx != idx
        ):
            self._store_active()
        self._active_idx = idx
        p = self.cfg.export_profiles[idx]
        for w in (
            self.fmt_combo,
            self.loud_combo,
            self.bake_mode_combo,
            self.lufs_spin,
            self.tp_spin,
            self.lyr_mode_combo,
            self.lyr_format_combo,
            self.lyr_ruby_mode_combo,
            self.lyr_ruby_tpl_combo,
            self.lyr_trans_chk,
            self.lyr_lang_edit,
            self.lyr_layout_combo,
        ):
            w.blockSignals(True)
        try:
            self.name_edit.setText(p.name)
            self.out_dir_edit.setText(p.output_dir)
            self.out_dir_edit.setCursorPosition(0)
            self.tpl_edit.setText(p.path_template)
            _select_combo_data(self.fmt_combo, p.format)
            _select_combo_data(self.loud_combo, p.loudness)
            _select_combo_data(self.bake_mode_combo, p.bake_mode)
            self.lufs_spin.setValue(p.target_lufs)
            self.tp_spin.setValue(p.true_peak_db)
            self._set_sample_rate_combo(p.sample_rate)
            self.inc_comp_chk.setChecked(p.include_composers_in_artists)
            _select_combo_data(self.lyr_mode_combo, p.lyrics_mode)
            _select_combo_data(self.lyr_format_combo, p.lyrics_format)
            _select_combo_data(self.lyr_ruby_mode_combo, p.lyrics_ruby_mode)
            self.lyr_ruby_tpl_combo.setCurrentText(p.lyrics_ruby_template)
            self.lyr_trans_chk.setChecked(p.lyrics_include_translation)
            self.lyr_lang_edit.setText(p.lyrics_translation_lang)
            _select_combo_data(self.lyr_layout_combo, p.lyrics_layout)
        finally:
            for w in (
                self.fmt_combo,
                self.loud_combo,
                self.bake_mode_combo,
                self.lufs_spin,
                self.tp_spin,
                self.lyr_mode_combo,
                self.lyr_format_combo,
                self.lyr_ruby_mode_combo,
                self.lyr_ruby_tpl_combo,
                self.lyr_trans_chk,
                self.lyr_lang_edit,
                self.lyr_layout_combo,
            ):
                w.blockSignals(False)
        self._on_strategy_changed()

    def _update_preview(self) -> None:
        try:
            temp = ExportProfile(
                id="preview",
                name="preview",
                path_template=self.tpl_edit.text().strip() or "{title}",
                format=str(self.fmt_combo.currentData() or "mp3-v0"),  # type: ignore[arg-type]
            )
            rel = format_export_rel_path(_SAMPLE_META, "MyMusic", temp)
            self.preview_lbl.setText(rel)
        except Exception as exc:
            self.preview_lbl.setText(t("export.tpl_error", error=exc))

    def _on_new(self) -> None:
        self._store_active()
        name, ok = QInputDialog.getText(self, t("export.new_profile_title"), t("export.new_profile_prompt"))
        if not ok or not name.strip():
            return
        prof = ExportProfile(id=generate_id("prf", 8), name=name.strip())
        self.cfg.export_profiles.append(prof)
        self.combo.addItem(prof.name, prof.id)
        self.combo.setCurrentIndex(len(self.cfg.export_profiles) - 1)

    def _on_delete(self) -> None:
        if len(self.cfg.export_profiles) <= 1:
            QMessageBox.warning(self, t("export.delete_blocked_title"), t("export.delete_blocked_body"))
            return
        idx = self.combo.currentIndex()
        if idx < 0:
            return
        self.cfg.export_profiles.pop(idx)
        self._active_idx = -1
        self.combo.removeItem(idx)

    def _on_save(self) -> None:
        try:
            self._store_active()
        except ValueError as exc:
            QMessageBox.warning(self, t("export.invalid_profile_title"), str(exc))
            return
        self.workspace.save_config(self.cfg)
        self.accept()


class ExportRunDialog(QDialog):
    def __init__(
        self, track_count: int, profiles: list[ExportProfile], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("export.run.title"))
        self.resize(440, 210)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        card = QWidget()
        card.setObjectName("panelCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(10)

        cl.addWidget(QLabel(t("export.run.ready_html", count=track_count)))
        form = QFormLayout()
        form.setSpacing(8)
        self.profile_combo = QComboBox()
        for p in profiles:
            self.profile_combo.addItem(p.name, p.id)
        self.force_chk = QCheckBox(t("export.run.force_overwrite"))
        form.addRow(t("export.run.profile_label"), self.profile_combo)
        form.addRow(t("export.run.options_label"), self.force_chk)
        cl.addLayout(form)
        layout.addWidget(card)
        layout.addStretch(1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        localize_button_box(btns, ok_text=t("export.run.start_btn"), cancel_text=t("common.cancel"))
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def values(self) -> tuple[str, bool]:
        return str(self.profile_combo.currentData()), self.force_chk.isChecked()
