"""LRC parsing, translation merging, encoding fallback, and SPL/LRC compilation."""

from __future__ import annotations

import re
from pathlib import Path

from ..core.models import LyricLine, LyricsDocument
from ..core.utils import render_ruby_inline

_TIMESTAMP_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_META_TAG_RE = re.compile(r"^\[[a-zA-Z]{2,8}:[^\]]*\]$")
_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "cp932", "utf-16")


def read_text_with_fallback(path: Path) -> str:
    """Decode text file safely handling UTF-8, GB18030/GBK, Shift-JIS, and UTF-16."""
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
    """Parse LRC text into sorted (start_ms, text) tuples."""
    entries: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        matches = list(_TIMESTAMP_RE.finditer(line))
        if not matches:
            continue
        lyric_text = _TIMESTAMP_RE.sub("", line).strip()
        # Keep non-empty lines; skip empty spacer lines
        if not lyric_text:
            continue
        for m in matches:
            entries.append((_parse_ts_ms(m), lyric_text))
    # Stable sort preserves original order for same-timestamp translation lines
    entries.sort(key=lambda item: item[0])
    return entries


def parse_lrc(text: str, lang: str = "ja", source: str = "local_lrc") -> LyricsDocument:
    """Parse LRC text (including same-timestamp bilingual lines) into LyricsDocument."""
    entries = parse_lrc_entries(text)
    lines: list[LyricLine] = []
    i = 0
    while i < len(entries):
        ts, content = entries[i]
        translations: dict[str, str] = {}
        # Treat consecutive line with identical timestamp as translation
        if i + 1 < len(entries) and entries[i + 1][0] == ts:
            next_text = entries[i + 1][1]
            if next_text and next_text != content:
                translations["zh"] = next_text
            i += 2
        else:
            i += 1
        lines.append(
            LyricLine(
                start_ms=ts,
                text=content,
                translations=translations,
            )
        )
    return LyricsDocument(lang=lang, source=source, lines=lines)


def merge_lrc_with_translation(
    orig_lrc: str,
    trans_lrc: str | None = None,
    lang: str = "ja",
    source: str = "",
    tolerance_ms: int = 150,
) -> LyricsDocument:
    """Parse original LRC and align optional translation LRC by timestamp."""
    doc = parse_lrc(orig_lrc, lang=lang, source=source)
    if not trans_lrc or not trans_lrc.strip():
        return doc

    trans_entries = parse_lrc_entries(trans_lrc)
    if not trans_entries:
        return doc

    trans_by_ts: dict[int, str] = {}
    for ts, t_text in trans_entries:
        trans_by_ts.setdefault(ts, t_text)

    used_ts: set[int] = set()
    for line in doc.lines:
        if line.start_ms in trans_by_ts:
            candidate = trans_by_ts[line.start_ms]
            if candidate and candidate != line.text:
                line.translations["zh"] = candidate
            used_ts.add(line.start_ms)
            continue
        # Nearest-neighbor fallback within tolerance_ms
        best_ts = None
        best_diff = tolerance_ms + 1
        for ts, _ in trans_entries:
            if ts in used_ts:
                continue
            diff = abs(ts - line.start_ms)
            if diff < best_diff:
                best_diff = diff
                best_ts = ts
        if best_ts is not None:
            candidate = trans_by_ts[best_ts]
            if candidate and candidate != line.text:
                line.translations["zh"] = candidate
            used_ts.add(best_ts)
    return doc


def compile_lrc(
    doc: LyricsDocument,
    template: str = "bilingual_same_ts",
    include_ruby: bool = False,
) -> str:
    """Compile structured LyricsDocument to embedded-ready SPL/LRC text."""
    out: list[str] = []
    for line in doc.lines:
        ts = format_timestamp(line.start_ms)
        main = render_ruby_inline(line.ruby) if (include_ruby and line.ruby) else line.text
        zh = line.translations.get("zh", "").strip()
        if template == "original_only" or not zh:
            out.append(f"{ts}{main}")
        elif template == "bilingual_inline":
            out.append(f"{ts}{main} / {zh}")
        else:
            # Default: bilingual_same_ts (Salt Player SPL / modern players)
            out.append(f"{ts}{main}")
            out.append(f"{ts}{zh}")
    return "\n".join(out)
