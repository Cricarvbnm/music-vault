"""LRC / plain-text lyrics parsing with encoding fallback and multi-language compilation."""

from __future__ import annotations

import re
from pathlib import Path

from ..domain.models import LyricLine, LyricsDocument, LyricsLayout, LyricsRubyMode
from ..domain.utils import (
    DEFAULT_RUBY_TEMPLATE,
    render_ruby_inline,
    render_ruby_reading,
    validate_ruby_template,
)

_TIMESTAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "cp932", "utf-16")


def read_text_with_fallback(path: Path) -> str:
    """Decode text safely handling UTF-8, GB18030/GBK, Shift-JIS, and UTF-16."""
    data = path.read_bytes()
    for enc in _ENCODINGS:
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def format_timestamp(ms: int) -> str:
    """Format milliseconds as [mm:ss.xxx]."""
    ms = max(0, int(ms))
    minutes, rem = divmod(ms, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"[{minutes:02d}:{seconds:02d}.{millis:03d}]"


def _parse_ts_ms(m: re.Match[str]) -> int:
    minutes = int(m.group(1))
    seconds = int(m.group(2))
    frac = m.group(3) or "0"
    if len(frac) == 1:
        millis = int(frac) * 100
    elif len(frac) == 2:
        millis = int(frac) * 10
    else:
        millis = int(frac[:3])
    return (minutes * 60 + seconds) * 1000 + millis


def parse_lrc_entries(text: str) -> list[tuple[int, str]]:
    """Parse timestamped LRC text into sorted (start_ms, text) tuples."""
    entries: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        matches = list(_TIMESTAMP_RE.finditer(line))
        if not matches:
            continue
        lyric_text = _TIMESTAMP_RE.sub("", line).strip()
        if not lyric_text:
            continue
        for m in matches:
            entries.append((_parse_ts_ms(m), lyric_text))
    entries.sort(key=lambda item: item[0])
    return entries


def parse_lrc(
    text: str,
    origin: str = "",
    default_trans_lang: str = "trans",
) -> LyricsDocument:
    """Parse LRC text (or fallback to plain unsynced text) into a LyricsDocument."""
    entries = parse_lrc_entries(text)
    if not entries:
        plain_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return LyricsDocument(
            origin=origin,
            lines=[LyricLine(start_ms=0, text=ln) for ln in plain_lines],
        )

    lines: list[LyricLine] = []
    i = 0
    while i < len(entries):
        ts, content = entries[i]
        translations: dict[str, str] = {}
        if i + 1 < len(entries) and entries[i + 1][0] == ts:
            next_text = entries[i + 1][1]
            if next_text and next_text != content:
                translations[default_trans_lang] = next_text
            i += 2
        else:
            i += 1
        lines.append(LyricLine(start_ms=ts, text=content, translations=translations))
    return LyricsDocument(origin=origin, lines=lines)


def _pick_translation(translations: dict[str, str], preferred_lang: str = "") -> str:
    if not translations:
        return ""
    if preferred_lang and preferred_lang in translations:
        return translations[preferred_lang].strip()
    for val in translations.values():
        if val and val.strip():
            return val.strip()
    return ""


def compile_lrc(
    doc: LyricsDocument,
    *,
    layout: LyricsLayout = "same_ts",
    include_translation: bool = True,
    trans_lang: str = "",
    ruby_mode: LyricsRubyMode = "none",
    ruby_template: str = DEFAULT_RUBY_TEMPLATE,
    inline_separator: str = " / ",
) -> str:
    """Compile structured LyricsDocument to standard synchronized LRC/SPL text."""
    if ruby_mode == "inline":
        validate_ruby_template(ruby_template)

    out: list[str] = []
    for line in doc.lines:
        ts = format_timestamp(line.start_ms)
        layers: list[str]
        if ruby_mode == "inline" and line.ruby:
            layers = [render_ruby_inline(line.ruby, template=ruby_template)]
        elif ruby_mode == "reading_only" and line.ruby:
            layers = [render_ruby_reading(line.ruby)]
        elif ruby_mode == "separate_line":
            layers = [line.text]
            if line.ruby:
                reading = render_ruby_reading(line.ruby)
                if reading and reading != line.text:
                    layers.append(reading)
        else:
            layers = [line.text]

        if include_translation:
            trans = _pick_translation(line.translations, trans_lang)
            if trans:
                layers.append(trans)

        if layout == "inline":
            out.append(f"{ts}{inline_separator.join(layers)}")
        else:
            for layer in layers:
                out.append(f"{ts}{layer}")
    return "\n".join(out)


def merge_lrc_translations(
    primary_lrc: str,
    translations_lrc: dict[str, str],
    lang: str = "",
    origin: str = "",
    tolerance_ms: int = 50,
) -> LyricsDocument:
    """Merge a primary LRC string with separate per-language translation LRCs by timestamp tolerance."""
    active_translations = {
        k.strip(): v for k, v in (translations_lrc or {}).items() if k.strip() and v and v.strip()
    }
    if not active_translations:
        doc = parse_lrc(primary_lrc, origin=origin)
        doc.lang = lang
        return doc

    primary_entries = parse_lrc_entries(primary_lrc)
    if not primary_entries:
        plain_lines = [ln.strip() for ln in primary_lrc.splitlines() if ln.strip()]
        lines = [LyricLine(start_ms=0, text=ln) for ln in plain_lines]
        for t_lang, t_text in active_translations.items():
            t_plain = [ln.strip() for ln in t_text.splitlines() if ln.strip()]
            if len(t_plain) == len(lines):
                for line, t_val in zip(lines, t_plain):
                    line.translations[t_lang] = t_val
        return LyricsDocument(lang=lang, origin=origin, lines=lines)

    lines = [LyricLine(start_ms=ts, text=txt) for ts, txt in primary_entries]
    for t_lang, t_text in active_translations.items():
        t_entries = parse_lrc_entries(t_text)
        if not t_entries:
            continue
        used_indices: set[int] = set()
        for t_ts, t_content in t_entries:
            best_idx: int | None = None
            best_diff = tolerance_ms + 1
            for idx, line in enumerate(lines):
                if idx in used_indices:
                    continue
                diff = abs(line.start_ms - t_ts)
                if diff <= tolerance_ms and diff < best_diff:
                    best_diff = diff
                    best_idx = idx
            if best_idx is not None:
                lines[best_idx].translations[t_lang] = t_content
                used_indices.add(best_idx)
    return LyricsDocument(lang=lang, origin=origin, lines=lines)
