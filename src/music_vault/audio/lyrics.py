"""LRC / plain-text lyrics parsing with encoding fallback and multi-language compilation."""

from __future__ import annotations

import re
from pathlib import Path

from ..domain.models import LyricLine, LyricsDocument
from ..domain.utils import render_ruby_inline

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
    template: str = "bilingual_same_ts",
    trans_lang: str = "",
    include_ruby: bool = False,
) -> str:
    """Compile structured LyricsDocument to standard synchronized LRC/SPL text."""
    out: list[str] = []
    for line in doc.lines:
        ts = format_timestamp(line.start_ms)
        main = render_ruby_inline(line.ruby) if (include_ruby and line.ruby) else line.text
        trans = _pick_translation(line.translations, trans_lang)
        if template == "original_only" or not trans:
            out.append(f"{ts}{main}")
        elif template == "bilingual_inline":
            out.append(f"{ts}{main} / {trans}")
        else:
            # Default: bilingual_same_ts (widely supported SPL / modern player style)
            out.append(f"{ts}{main}")
            out.append(f"{ts}{trans}")
    return "\n".join(out)
