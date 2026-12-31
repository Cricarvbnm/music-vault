"""Lyrics and translation editor tab widget for TrackInspector."""

from __future__ import annotations

import re
from pathlib import Path
from typing import cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...audio.lyrics import compile_lyrics, parse_lrc, read_text_with_fallback
from ...domain.models import (
    LyricLine,
    LyricsDocument,
    LyricsFormat,
    LyricsLayout,
    LyricsRubyMode,
    LyricWord,
)
from ...domain.utils import (
    DEFAULT_RUBY_TEMPLATE,
    RUBY_TEMPLATE_PRESETS,
    has_ruby_markup,
    strip_ruby,
    validate_ruby_template,
)
from ...i18n import t
from ..icons import make_icon

_LYRIC_TS_RE = re.compile(r"^\[?(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]?$")


def format_lyric_ts(ms: int) -> str:
    """Format milliseconds into readable mm:ss.xx timestamp."""
    ms = max(0, int(ms))
    minutes, rem = divmod(ms, 60_000)
    seconds, millis = divmod(rem, 1_000)
    centis = millis // 10
    return f"{minutes:02d}:{seconds:02d}.{centis:02d}"


def parse_lyric_ts(raw: str) -> int:
    """Parse mm:ss.xx / mm:ss.xxx / plain integer ms into non-negative milliseconds."""
    s = (raw or "").strip()
    if not s:
        return 0
    m = _LYRIC_TS_RE.match(s)
    if m:
        minutes = int(m.group(1))
        seconds = int(m.group(2))
        frac = m.group(3) or "0"
        if len(frac) == 1:
            millis = int(frac) * 100
        elif len(frac) == 2:
            millis = int(frac) * 10
        else:
            millis = int(frac[:3])
        return max(0, (minutes * 60 + seconds) * 1000 + millis)
    try:
        return max(0, int(float(s)))
    except ValueError:
        return 0


def _parse_row_meta_payload(
    meta_payload: object,
    txt: str,
) -> tuple[int | None, dict[str, str], list[LyricWord]]:
    if not isinstance(meta_payload, dict):
        return None, {}, []

    raw_end = meta_payload.get("end_ms")
    end_ms = raw_end if isinstance(raw_end, int) else None

    raw_tr = meta_payload.get("translations")
    existing_trans = {str(k): str(v) for k, v in raw_tr.items()} if isinstance(raw_tr, dict) else {}

    existing_words: list[LyricWord] = []
    raw_words = meta_payload.get("words")
    if isinstance(raw_words, list) and raw_words:
        try:
            cand_words = [LyricWord.model_validate(w) for w in raw_words]
            if "".join(w.text for w in cand_words) == txt:
                existing_words = cand_words
        except ValueError:
            existing_words = []
    return end_ms, existing_trans, existing_words


def _make_mono_font() -> QFont:
    mono = QFont("Cascadia Code", 10)
    mono.setStyleHint(QFont.StyleHint.Monospace)
    return mono


class LyricsEditorTab(QWidget):
    """Self-contained lyrics table, language selectors, ruby tools, and live export preview."""

    modified = Signal()
    scrape_lyrics_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._lyrics: LyricsDocument | None = None
        self._duration_ms: int | None = None
        self._active_trans_lang: str = "zh"
        self._loading: bool = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        layout.addLayout(self._build_toolbar())
        layout.addLayout(self._build_lang_bar())

        self.ruby_warn_lbl = QLabel("")
        self.ruby_warn_lbl.setObjectName("warnText")
        self.ruby_warn_lbl.setWordWrap(True)
        self.ruby_warn_lbl.setVisible(False)
        layout.addWidget(self.ruby_warn_lbl)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.lyrics_table = self._build_table()
        splitter.addWidget(self.lyrics_table)
        splitter.addWidget(self._build_preview_panel())
        splitter.setSizes([280, 185])
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

    def _build_toolbar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(5)

        import_btn = QPushButton(t("lyrics.import"))
        import_btn.setIcon(make_icon("file_import", "#cbd5e1", 13))
        import_btn.setToolTip(t("lyrics.import_tooltip"))
        import_btn.clicked.connect(self._on_import_lyrics_file)

        search_lyr_btn = QPushButton(t("lyrics.search"))
        search_lyr_btn.setIcon(make_icon("sparkles", "#93c5fd", 13))
        search_lyr_btn.setToolTip(t("lyrics.search_tooltip"))
        search_lyr_btn.clicked.connect(self.scrape_lyrics_requested.emit)

        more_btn = QToolButton()
        more_btn.setIcon(make_icon("more_horizontal", "#cbd5e1", 14))
        more_btn.setToolTip(t("lyrics.more_tooltip"))
        more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more_btn.setFixedSize(28, 28)
        more_menu = QMenu(more_btn)
        act_paste = more_menu.addAction(make_icon("copy", "#cbd5e1", 13), t("lyrics.paste_lrc"))
        act_paste.triggered.connect(self._on_paste_lrc)
        act_shift = more_menu.addAction(make_icon("clock", "#cbd5e1", 13), t("lyrics.shift_offset"))
        act_shift.triggered.connect(self._on_shift_timestamps)
        more_menu.addSeparator()
        act_clear = more_menu.addAction(make_icon("trash", "#f87171", 13), t("lyrics.clear_all"))
        act_clear.triggered.connect(self._on_clear_lyrics)
        more_btn.setMenu(more_menu)
        self.lyrics_more_btn = more_btn

        self.ruby_col_btn = QPushButton(t("lyrics.ruby_btn"))
        self.ruby_col_btn.setCheckable(True)
        self.ruby_col_btn.setChecked(False)
        self.ruby_col_btn.setToolTip(t("lyrics.ruby_tooltip"))
        self.ruby_col_btn.toggled.connect(self._on_ruby_col_toggled)

        add_btn = QPushButton()
        add_btn.setObjectName("iconBtn")
        add_btn.setIcon(make_icon("plus", "#cbd5e1", 14))
        add_btn.setToolTip(t("lyrics.add_row_tooltip"))
        add_btn.setFixedSize(26, 26)
        add_btn.clicked.connect(self.add_lyric_row)

        del_btn = QPushButton()
        del_btn.setObjectName("iconBtn")
        del_btn.setIcon(make_icon("trash", "#e88995", 14))
        del_btn.setToolTip(t("lyrics.del_row_tooltip"))
        del_btn.setFixedSize(26, 26)
        del_btn.clicked.connect(self._delete_lyric_row)

        bar.addWidget(import_btn)
        bar.addWidget(search_lyr_btn)
        bar.addWidget(self.ruby_col_btn)
        bar.addWidget(more_btn)
        bar.addStretch(1)
        bar.addWidget(add_btn)
        bar.addWidget(del_btn)
        return bar

    def _build_lang_bar(self) -> QHBoxLayout:
        lang_bar = QHBoxLayout()
        lang_bar.setSpacing(6)

        doc_lang_lbl = QLabel(t("lyrics.doc_lang"))
        doc_lang_lbl.setObjectName("mutedText")
        self.doc_lang_combo = QComboBox()
        self.doc_lang_combo.setEditable(True)
        self.doc_lang_combo.addItems(["", "ja", "zh", "en", "ko"])
        self.doc_lang_combo.setCurrentText("")
        self.doc_lang_combo.setFixedWidth(72)
        self.doc_lang_combo.setToolTip(t("lyrics.doc_lang_tooltip"))
        self.doc_lang_combo.currentTextChanged.connect(self._on_doc_lang_changed)

        lang_lbl = QLabel(t("lyrics.trans_lang"))
        lang_lbl.setObjectName("mutedText")
        self.trans_lang_combo = QComboBox()
        self.trans_lang_combo.setEditable(True)
        self.trans_lang_combo.addItems(["zh", "en", "ja", "ko", "trans"])
        self.trans_lang_combo.setCurrentText("zh")
        self.trans_lang_combo.setFixedWidth(72)
        self.trans_lang_combo.currentTextChanged.connect(self._on_trans_lang_changed)

        lang_bar.addWidget(doc_lang_lbl)
        lang_bar.addWidget(self.doc_lang_combo)
        lang_bar.addSpacing(8)
        lang_bar.addWidget(lang_lbl)
        lang_bar.addWidget(self.trans_lang_combo)
        lang_bar.addStretch(1)
        return lang_bar

    def _build_table(self) -> QTableWidget:
        table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(
            [
                t("lyrics.col.time"),
                t("lyrics.col.original"),
                t("lyrics.col.translation"),
                t("lyrics.col.ruby"),
            ]
        )
        hdr = table.horizontalHeader()
        hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 86)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        table.setColumnHidden(3, True)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(32)
        table.setAlternatingRowColors(True)
        table.cellChanged.connect(self._on_lyrics_cell_changed)
        return table

    def _build_preview_panel(self) -> QWidget:
        preview_wrap = QWidget()
        pl = QVBoxLayout(preview_wrap)
        pl.setContentsMargins(0, 6, 0, 0)
        pl.setSpacing(6)

        ph = QHBoxLayout()
        ph.setSpacing(6)
        p_lbl = QLabel(t("lyrics.preview_title"))
        p_lbl.setObjectName("cardTitle")

        self.preview_fmt_combo = QComboBox()
        self.preview_fmt_combo.addItem("LRC", "lrc")
        self.preview_fmt_combo.addItem("ELRC", "elrc")
        self.preview_fmt_combo.addItem("TTML", "ttml")
        self.preview_fmt_combo.setFixedWidth(70)
        self.preview_fmt_combo.currentIndexChanged.connect(lambda _i: self.refresh_preview())

        self.preview_trans_chk = QCheckBox(t("lyrics.preview_trans"))
        self.preview_trans_chk.setChecked(True)
        self.preview_trans_chk.toggled.connect(lambda _v: self.refresh_preview())

        self.preview_layout_combo = QComboBox()
        self.preview_layout_combo.addItem(t("lyrics.layout.same_ts"), "same_ts")
        self.preview_layout_combo.addItem(t("lyrics.layout.inline"), "inline")
        self.preview_layout_combo.setMinimumWidth(84)
        self.preview_layout_combo.currentIndexChanged.connect(lambda _i: self.refresh_preview())

        self.preview_ruby_combo = QComboBox()
        self.preview_ruby_combo.addItem(t("lyrics.ruby.none"), "none")
        self.preview_ruby_combo.addItem(t("lyrics.ruby.inline"), "inline")
        self.preview_ruby_combo.addItem(t("lyrics.ruby.separate_line"), "separate_line")
        self.preview_ruby_combo.addItem(t("lyrics.ruby.reading_only"), "reading_only")
        self.preview_ruby_combo.setMinimumWidth(90)
        self.preview_ruby_combo.currentIndexChanged.connect(lambda _i: self.refresh_preview())

        self.preview_ruby_tpl_combo = QComboBox()
        self.preview_ruby_tpl_combo.setEditable(True)
        for _label, tpl_val in RUBY_TEMPLATE_PRESETS:
            self.preview_ruby_tpl_combo.addItem(tpl_val, tpl_val)
        self.preview_ruby_tpl_combo.setCurrentText(DEFAULT_RUBY_TEMPLATE)
        self.preview_ruby_tpl_combo.setMinimumWidth(120)
        self.preview_ruby_tpl_combo.setToolTip(t("lyrics.ruby_tpl_tooltip"))
        self.preview_ruby_tpl_combo.currentTextChanged.connect(lambda _t: self.refresh_preview())

        ph.addWidget(p_lbl)
        ph.addWidget(self.preview_fmt_combo)
        ph.addStretch(1)
        ph.addWidget(self.preview_trans_chk)
        ph.addWidget(self.preview_layout_combo)
        ph.addWidget(self.preview_ruby_combo)
        ph.addWidget(self.preview_ruby_tpl_combo)
        pl.addLayout(ph)

        self.lyrics_preview = QPlainTextEdit()
        self.lyrics_preview.setObjectName("monoEdit")
        self.lyrics_preview.setReadOnly(True)
        self.lyrics_preview.setPlaceholderText(t("lyrics.preview_placeholder"))
        pl.addWidget(self.lyrics_preview, 1)
        return preview_wrap

    # ---- Public API ----
    def clear(self) -> None:
        self._lyrics = None
        self._duration_ms = None

    def set_saved_doc(self, doc: LyricsDocument) -> None:
        self._lyrics = doc

    def load_lyrics(self, doc: LyricsDocument, *, duration_ms: int | None = None) -> None:
        self._lyrics = doc
        self._duration_ms = duration_ms
        self._loading = True
        try:
            existing_langs: list[str] = []
            for ln in doc.lines:
                for k in ln.translations:
                    if k not in existing_langs:
                        existing_langs.append(k)
            if existing_langs:
                lang = existing_langs[0]
                if self.trans_lang_combo.findText(lang) < 0:
                    self.trans_lang_combo.addItem(lang)
                self.trans_lang_combo.setCurrentText(lang)
                self._active_trans_lang = lang
            else:
                self._active_trans_lang = self.trans_lang_combo.currentText().strip() or "zh"

            doc_lang = doc.lang.strip()
            if doc_lang and self.doc_lang_combo.findText(doc_lang) < 0:
                self.doc_lang_combo.addItem(doc_lang)
            self.doc_lang_combo.setCurrentText(doc_lang)

            has_ruby = any(bool(ln.ruby) for ln in doc.lines)
            self.ruby_col_btn.setChecked(has_ruby)
            self.lyrics_table.setColumnHidden(3, not has_ruby)
            ruby_idx = self.preview_ruby_combo.findData("inline" if has_ruby else "none")
            if ruby_idx >= 0:
                self.preview_ruby_combo.setCurrentIndex(ruby_idx)

            self._populate_table(doc)
            if has_ruby:
                self._prefill_empty_ruby_cells()
        finally:
            self._loading = False

    def collect_lyrics(self, lang: str | None = None, *, strict: bool = True) -> LyricsDocument:
        use_lang = (lang or self._active_trans_lang or "zh").strip() or "trans"
        prev_origin = self._lyrics.origin if self._lyrics else ""
        doc_lang = self.doc_lang_combo.currentText().strip()
        lines: list[LyricLine] = []
        mismatches: list[str] = []

        for row in range(self.lyrics_table.rowCount()):
            line = self._build_line_from_row(row, use_lang, strict=strict, mismatches=mismatches)
            if line is not None:
                lines.append(line)

        lines.sort(key=lambda x: x.start_ms)
        if not strict:
            self._set_ruby_warning(mismatches)
            return LyricsDocument.model_construct(
                schema_version=2,
                lang=doc_lang,
                origin=prev_origin,
                lines=lines,
            )
        return LyricsDocument(lang=doc_lang, origin=prev_origin, lines=lines)

    def add_lyric_row(self) -> None:
        mono = _make_mono_font()
        r = self.lyrics_table.rowCount()
        self.lyrics_table.insertRow(r)
        ts_item = QTableWidgetItem("00:00.00")
        ts_item.setFont(mono)
        ts_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        ts_item.setData(Qt.ItemDataRole.UserRole, {"end_ms": None, "translations": {}, "words": []})
        txt_item = QTableWidgetItem("")
        txt_item.setData(Qt.ItemDataRole.UserRole, "")
        self.lyrics_table.setItem(r, 0, ts_item)
        self.lyrics_table.setItem(r, 1, txt_item)
        self.lyrics_table.setItem(r, 2, QTableWidgetItem(""))
        self.lyrics_table.setItem(r, 3, QTableWidgetItem(""))
        self.lyrics_table.setCurrentCell(r, 1)
        self._emit_modified()

    def refresh_preview(self) -> None:
        lang = self._active_trans_lang or "zh"
        fmt_mode = str(self.preview_fmt_combo.currentData() or "lrc")
        is_ttml = fmt_mode == "ttml"
        include_trans = self.preview_trans_chk.isChecked()
        layout_mode = str(self.preview_layout_combo.currentData() or "same_ts")
        ruby_mode = str(self.preview_ruby_combo.currentData() or "none")
        ruby_tpl = self.preview_ruby_tpl_combo.currentText().strip() or DEFAULT_RUBY_TEMPLATE
        is_inline_ruby = ruby_mode == "inline"

        self.preview_ruby_tpl_combo.setEnabled(is_inline_ruby and not is_ttml)
        self.preview_ruby_tpl_combo.setVisible(is_inline_ruby and not is_ttml)
        self.preview_layout_combo.setEnabled(
            (not is_ttml) and (include_trans or ruby_mode == "separate_line")
        )

        doc = self.collect_lyrics(lang=lang, strict=False)
        if is_inline_ruby and not is_ttml:
            try:
                validate_ruby_template(ruby_tpl)
            except ValueError as exc:
                self.ruby_warn_lbl.setText(t("lyrics.ruby_tpl_invalid", error=exc))
                self.ruby_warn_lbl.setVisible(True)
                self.lyrics_preview.setPlainText("")
                return
        self.lyrics_preview.setPlainText(
            compile_lyrics(
                doc,
                fmt=cast(LyricsFormat, fmt_mode),
                trans_lang=lang,
                layout=cast(LyricsLayout, layout_mode),
                include_translation=include_trans,
                ruby_mode=cast(LyricsRubyMode, ruby_mode),
                ruby_template=ruby_tpl,
                duration_ms=self._duration_ms,
            )
        )

    # ---- Internals ----
    def _emit_modified(self) -> None:
        if not self._loading:
            self.modified.emit()

    def _set_ruby_warning(self, mismatches: list[str]) -> None:
        if mismatches:
            suffix = t("lyrics.mismatch_count", count=len(mismatches)) if len(mismatches) > 1 else ""
            self.ruby_warn_lbl.setText(mismatches[0] + suffix)
            self.ruby_warn_lbl.setVisible(True)
        else:
            self.ruby_warn_lbl.setText("")
            self.ruby_warn_lbl.setVisible(False)

    def _build_line_from_row(
        self,
        row: int,
        use_lang: str,
        *,
        strict: bool,
        mismatches: list[str],
    ) -> LyricLine | None:
        ts_item = self.lyrics_table.item(row, 0)
        txt_item = self.lyrics_table.item(row, 1)
        tr_item = self.lyrics_table.item(row, 2)
        ruby_item = self.lyrics_table.item(row, 3)

        txt = (txt_item.text() if txt_item else "").strip()
        if not txt:
            return None

        ts = parse_lyric_ts(ts_item.text() if ts_item else "0")
        meta_payload = ts_item.data(Qt.ItemDataRole.UserRole) if ts_item else None
        end_ms, existing_trans, existing_words = _parse_row_meta_payload(meta_payload, txt)

        tr = (tr_item.text() if tr_item else "").strip()
        if tr:
            existing_trans[use_lang] = tr
        else:
            existing_trans.pop(use_lang, None)

        ruby_raw = (ruby_item.text() if ruby_item else "").strip()
        ruby_val = None if (not ruby_raw or (ruby_raw == txt and not has_ruby_markup(ruby_raw))) else ruby_raw
        if ruby_val is not None and strip_ruby(ruby_val) != txt:
            mismatches.append(
                t("lyrics.mismatch_line", row=row + 1, ruby_base=strip_ruby(ruby_val), text=txt)
            )
            if strict:
                raise ValueError("\n".join(mismatches))
            return LyricLine.model_construct(
                start_ms=ts,
                end_ms=end_ms,
                text=txt,
                ruby=ruby_val,
                words=existing_words,
                translations=existing_trans,
            )
        return LyricLine(
            start_ms=ts,
            end_ms=end_ms,
            text=txt,
            ruby=ruby_val,
            words=existing_words,
            translations=existing_trans,
        )

    def _populate_table(self, doc: LyricsDocument) -> None:
        lang = self._active_trans_lang or "zh"
        mono = _make_mono_font()
        self.lyrics_table.blockSignals(True)
        self.lyrics_table.setRowCount(0)
        for line in doc.lines:
            r = self.lyrics_table.rowCount()
            self.lyrics_table.insertRow(r)
            ts_item = QTableWidgetItem(format_lyric_ts(line.start_ms))
            ts_item.setFont(mono)
            ts_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            ts_item.setData(
                Qt.ItemDataRole.UserRole,
                {
                    "end_ms": line.end_ms,
                    "translations": dict(line.translations),
                    "words": [w.model_dump() for w in line.words],
                },
            )
            txt_item = QTableWidgetItem(line.text)
            txt_item.setData(Qt.ItemDataRole.UserRole, line.text)
            self.lyrics_table.setItem(r, 0, ts_item)
            self.lyrics_table.setItem(r, 1, txt_item)
            self.lyrics_table.setItem(r, 2, QTableWidgetItem(line.translations.get(lang, "")))
            ruby_val = line.ruby or (line.text if self.ruby_col_btn.isChecked() else "")
            self.lyrics_table.setItem(r, 3, QTableWidgetItem(ruby_val))
        self.lyrics_table.blockSignals(False)
        self.refresh_preview()

    def _prefill_empty_ruby_cells(self) -> None:
        """Prefill blank ruby cells with the row's base text without marking dirty."""
        self.lyrics_table.blockSignals(True)
        try:
            for r in range(self.lyrics_table.rowCount()):
                txt_item = self.lyrics_table.item(r, 1)
                txt = (txt_item.text() if txt_item else "").strip()
                if not txt:
                    continue
                ruby_item = self.lyrics_table.item(r, 3)
                if ruby_item is None:
                    self.lyrics_table.setItem(r, 3, QTableWidgetItem(txt))
                elif not ruby_item.text().strip():
                    ruby_item.setText(txt)
        finally:
            self.lyrics_table.blockSignals(False)

    # ---- Events ----
    def _on_ruby_col_toggled(self, checked: bool) -> None:
        self.lyrics_table.setColumnHidden(3, not checked)
        if checked:
            self._prefill_empty_ruby_cells()

    def _on_doc_lang_changed(self, _new_lang: str) -> None:
        if self._loading:
            return
        self.refresh_preview()
        self._emit_modified()

    def _on_trans_lang_changed(self, new_lang: str) -> None:
        if self._loading or self._lyrics is None:
            self._active_trans_lang = new_lang.strip() or "zh"
            return
        # Flush unsaved edits into self._lyrics BEFORE switching language view
        self._lyrics = self.collect_lyrics(lang=self._active_trans_lang, strict=False)
        self._active_trans_lang = new_lang.strip() or "zh"
        self._populate_table(self._lyrics)

    def _on_lyrics_cell_changed(self, row: int, col: int) -> None:
        if self._loading:
            return
        if col == 1:
            self._sync_ruby_on_text_edit(row)
        self.refresh_preview()
        self._emit_modified()

    def _sync_ruby_on_text_edit(self, row: int) -> None:
        txt_item = self.lyrics_table.item(row, 1)
        if txt_item is None:
            return
        ruby_item = self.lyrics_table.item(row, 3)
        new_txt = txt_item.text().strip()
        old_txt = str(txt_item.data(Qt.ItemDataRole.UserRole) or "")

        self.lyrics_table.blockSignals(True)
        try:
            txt_item.setData(Qt.ItemDataRole.UserRole, new_txt)
            if self.ruby_col_btn.isChecked() and new_txt:
                cur_ruby = (ruby_item.text() if ruby_item else "").strip()
                if not cur_ruby or (cur_ruby == old_txt and not has_ruby_markup(cur_ruby)):
                    if ruby_item is None:
                        self.lyrics_table.setItem(row, 3, QTableWidgetItem(new_txt))
                    else:
                        ruby_item.setText(new_txt)
        finally:
            self.lyrics_table.blockSignals(False)

    def _on_import_lyrics_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, t("lyrics.import_title"), "", "Lyrics (*.lrc *.txt)")
        if not path:
            return
        lang = self._active_trans_lang or "zh"
        doc = parse_lrc(
            read_text_with_fallback(Path(path)),
            origin=f"lrc:{Path(path).name}",
            default_trans_lang=lang,
        )
        self._lyrics = doc
        self._populate_table(doc)
        self._emit_modified()

    def _on_paste_lrc(self) -> None:
        text, ok = QInputDialog.getMultiLineText(self, t("lyrics.paste_title"), t("lyrics.paste_prompt"))
        if not ok or not text.strip():
            return
        lang = self._active_trans_lang or "zh"
        doc = parse_lrc(text, origin="paste", default_trans_lang=lang)
        self._lyrics = doc
        self._populate_table(doc)
        self._emit_modified()

    def _on_shift_timestamps(self) -> None:
        offset_ms, ok = QInputDialog.getInt(
            self,
            t("lyrics.shift_title"),
            t("lyrics.shift_prompt"),
            0,
            -600_000,
            600_000,
            100,
        )
        if not ok or offset_ms == 0:
            return
        doc = self.collect_lyrics(lang=self._active_trans_lang, strict=False)
        for ln in doc.lines:
            ln.start_ms = max(0, ln.start_ms + offset_ms)
        self._lyrics = doc
        self._populate_table(doc)
        self._emit_modified()

    def _on_clear_lyrics(self) -> None:
        if self.lyrics_table.rowCount() == 0:
            return
        ans = QMessageBox.question(
            self,
            t("lyrics.clear_title"),
            t("lyrics.clear_body"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._lyrics = LyricsDocument(origin="cleared", lines=[])
        self._populate_table(self._lyrics)
        self._emit_modified()

    def _delete_lyric_row(self) -> None:
        row = self.lyrics_table.currentRow()
        if row >= 0:
            self.lyrics_table.removeRow(row)
            self.refresh_preview()
            self._emit_modified()
