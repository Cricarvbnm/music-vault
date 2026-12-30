"""LRC / plain-text lyrics parsing with encoding fallback and multi-language compilation."""

from __future__ import annotations

import re
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr as xml_quoteattr

from ..domain.models import (
    LyricLine,
    LyricLinePatch,
    LyricsDocument,
    LyricsFormat,
    LyricsLayout,
    LyricsPatch,
    LyricsRubyMode,
    LyricWord,
)
from ..domain.utils import (
    DEFAULT_RUBY_TEMPLATE,
    iter_ruby_tokens,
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


def format_elrc_word_timestamp(ms: int) -> str:
    """Format milliseconds as ELRC word tag <mm:ss.xxx>."""
    ms = max(0, int(ms))
    minutes, rem = divmod(ms, 60_000)
    seconds, millis = divmod(rem, 1_000)
    return f"<{minutes:02d}:{seconds:02d}.{millis:03d}>"


def format_ttml_timestamp(ms: int) -> str:
    """Format milliseconds as TTML timestamp (mm:ss.xxx or hh:mm:ss.xxx)."""
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1_000)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"
    return f"{minutes:02d}:{seconds:02d}.{millis:03d}"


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


def _pick_translation_pair(translations: dict[str, str], preferred_lang: str = "") -> tuple[str, str]:
    if not translations:
        return "", ""
    if preferred_lang and preferred_lang in translations:
        val = translations[preferred_lang].strip()
        if val:
            return preferred_lang, val
    for lang, val in translations.items():
        if val and val.strip():
            return lang, val.strip()
    return "", ""


def _pick_translation(translations: dict[str, str], preferred_lang: str = "") -> str:
    return _pick_translation_pair(translations, preferred_lang)[1]


def _align_word_spans(
    spans: list[tuple[int, int, str, str | None]],
    w_start: int,
    w_end: int,
) -> str | None:
    parts: list[str] = []
    for s_start, s_end, base, reading in spans:
        if s_end <= w_start or s_start >= w_end:
            continue
        if s_start < w_start or s_end > w_end:
            if reading is not None:
                return None
            parts.append(base[max(0, w_start - s_start) : min(len(base), w_end - s_start)])
        elif reading is not None:
            parts.append(f"{{{base}|{reading}}}")
        else:
            parts.append(base)
    return "".join(parts) if parts else None


def align_ruby_to_words(line_ruby: str | None, words: list[LyricWord]) -> list[str | None]:
    """Align line-level {base|reading} annotations onto word spans without splitting tokens."""
    result: list[str | None] = [w.ruby if w.ruby else None for w in words]
    if not line_ruby or not words:
        return result

    spans: list[tuple[int, int, str, str | None]] = []
    cursor = 0
    for base, reading in iter_ruby_tokens(line_ruby):
        end = cursor + len(base)
        spans.append((cursor, end, base, reading))
        cursor = end

    word_cursor = 0
    for idx, word in enumerate(words):
        w_start = word_cursor
        w_end = w_start + len(word.text)
        word_cursor = w_end
        if result[idx] is None:
            result[idx] = _align_word_spans(spans, w_start, w_end)
    return result


def _render_word_text(
    word: LyricWord,
    aligned_ruby: str | None,
    *,
    ruby_mode: LyricsRubyMode,
    ruby_template: str,
) -> str:
    if ruby_mode == "inline" and aligned_ruby:
        return render_ruby_inline(aligned_ruby, template=ruby_template)
    if ruby_mode == "reading_only" and aligned_ruby:
        return render_ruby_reading(aligned_ruby)
    return word.text


def _render_ttml_ruby_content(ruby_text: str) -> str:
    parts: list[str] = []
    for base, reading in iter_ruby_tokens(ruby_text):
        esc_base = xml_escape(base)
        if reading is None:
            parts.append(esc_base)
        else:
            esc_read = xml_escape(reading)
            parts.append(
                f'<span tts:ruby="container">'
                f'<span tts:ruby="base">{esc_base}</span>'
                f'<span tts:ruby="textContainer"><span tts:ruby="text">{esc_read}</span></span>'
                f"</span>"
            )
    return "".join(parts)


def _render_line_ruby_layers(
    line: LyricLine,
    *,
    ruby_mode: LyricsRubyMode,
    ruby_template: str,
) -> list[str]:
    if ruby_mode == "inline" and line.ruby:
        return [render_ruby_inline(line.ruby, template=ruby_template)]
    if ruby_mode == "reading_only" and line.ruby:
        return [render_ruby_reading(line.ruby)]
    layers = [line.text]
    if ruby_mode == "separate_line" and line.ruby:
        reading = render_ruby_reading(line.ruby)
        if reading and reading != line.text:
            layers.append(reading)
    return layers


def _render_elrc_word_layers(
    line: LyricLine,
    *,
    ruby_mode: LyricsRubyMode,
    ruby_template: str,
) -> list[str]:
    aligned = align_ruby_to_words(line.ruby, line.words)
    chunks = [
        f"{format_elrc_word_timestamp(word.start_ms)}"
        f"{_render_word_text(word, w_ruby, ruby_mode=ruby_mode, ruby_template=ruby_template)}"
        for word, w_ruby in zip(line.words, aligned, strict=True)
    ]
    last_word = line.words[-1]
    if last_word.end_ms is not None and last_word.end_ms > last_word.start_ms:
        chunks.append(format_elrc_word_timestamp(last_word.end_ms))

    layers = ["".join(chunks)]
    if ruby_mode == "separate_line" and line.ruby:
        reading = render_ruby_reading(line.ruby)
        if reading and reading != line.text:
            layers.append(reading)
    return layers


def _append_lrc_layers(
    out: list[str],
    line: LyricLine,
    layers: list[str],
    *,
    layout: LyricsLayout,
    include_translation: bool,
    trans_lang: str,
    inline_separator: str,
) -> None:
    if include_translation:
        trans = _pick_translation(line.translations, trans_lang)
        if trans:
            layers.append(trans)

    ts = format_timestamp(line.start_ms)
    if layout == "inline":
        out.append(f"{ts}{inline_separator.join(layers)}")
    else:
        out.extend(f"{ts}{layer}" for layer in layers)


def compile_elrc(
    doc: LyricsDocument,
    *,
    layout: LyricsLayout = "same_ts",
    include_translation: bool = True,
    trans_lang: str = "",
    ruby_mode: LyricsRubyMode = "none",
    ruby_template: str = DEFAULT_RUBY_TEMPLATE,
    inline_separator: str = " / ",
) -> str:
    """Compile structured LyricsDocument to Enhanced LRC (ELRC) with word timestamps."""
    if ruby_mode == "inline":
        validate_ruby_template(ruby_template)

    out: list[str] = []
    for line in doc.lines:
        layers = (
            _render_elrc_word_layers(line, ruby_mode=ruby_mode, ruby_template=ruby_template)
            if line.words
            else _render_line_ruby_layers(line, ruby_mode=ruby_mode, ruby_template=ruby_template)
        )
        _append_lrc_layers(
            out,
            line,
            layers,
            layout=layout,
            include_translation=include_translation,
            trans_lang=trans_lang,
            inline_separator=inline_separator,
        )
    return "\n".join(out)


def _resolve_ttml_line_end_ms(line: LyricLine, next_start: int | None, duration_ms: int | None) -> int:
    if line.end_ms is not None and line.end_ms >= line.start_ms:
        return line.end_ms
    if line.words and line.words[-1].end_ms is not None and line.words[-1].end_ms >= line.start_ms:
        return line.words[-1].end_ms
    if next_start is not None and next_start > line.start_ms:
        return next_start
    if duration_ms is not None and duration_ms > line.start_ms:
        return duration_ms
    return line.start_ms + 5000


def _render_ttml_word_spans(line: LyricLine, line_end_ms: int, *, ruby_mode: LyricsRubyMode) -> list[str]:
    aligned = align_ruby_to_words(line.ruby, line.words)
    parts: list[str] = []
    for w_idx, (word, w_ruby) in enumerate(zip(line.words, aligned, strict=True)):
        if word.end_ms is not None and word.end_ms >= word.start_ms:
            w_end = word.end_ms
        elif w_idx + 1 < len(line.words):
            w_end = max(word.start_ms, line.words[w_idx + 1].start_ms)
        else:
            w_end = max(word.start_ms, line_end_ms)

        if ruby_mode == "inline" and w_ruby:
            w_content = _render_ttml_ruby_content(w_ruby)
        elif ruby_mode == "reading_only" and w_ruby:
            w_content = xml_escape(render_ruby_reading(w_ruby))
        else:
            w_content = xml_escape(word.text)

        parts.append(
            f"<span begin={xml_quoteattr(format_ttml_timestamp(word.start_ms))} "
            f"end={xml_quoteattr(format_ttml_timestamp(w_end))}>{w_content}</span>"
        )
    return parts


def _render_ttml_paragraph(
    line: LyricLine,
    next_start: int | None,
    *,
    include_translation: bool,
    trans_lang: str,
    ruby_mode: LyricsRubyMode,
    duration_ms: int | None,
) -> str:
    end_ms = _resolve_ttml_line_end_ms(line, next_start, duration_ms)
    begin_attr = xml_quoteattr(format_ttml_timestamp(line.start_ms))
    end_attr = xml_quoteattr(format_ttml_timestamp(end_ms))

    if line.words:
        inner_parts = _render_ttml_word_spans(line, end_ms, ruby_mode=ruby_mode)
    elif ruby_mode == "inline" and line.ruby:
        inner_parts = [_render_ttml_ruby_content(line.ruby)]
    elif ruby_mode == "reading_only" and line.ruby:
        inner_parts = [xml_escape(render_ruby_reading(line.ruby))]
    else:
        inner_parts = [xml_escape(line.text)]

    if ruby_mode == "separate_line" and line.ruby:
        reading = render_ruby_reading(line.ruby)
        if reading and reading != line.text:
            inner_parts.append(f'<span ttm:role="x-roman">{xml_escape(reading)}</span>')

    if include_translation:
        t_lang, t_text = _pick_translation_pair(line.translations, trans_lang)
        if t_text:
            t_lang_attr = f" xml:lang={xml_quoteattr(t_lang)}" if t_lang and t_lang != "trans" else ""
            inner_parts.append(f'<span ttm:role="x-translation"{t_lang_attr}>{xml_escape(t_text)}</span>')

    return f"      <p begin={begin_attr} end={end_attr}>{''.join(inner_parts)}</p>"


def compile_ttml(
    doc: LyricsDocument,
    *,
    include_translation: bool = True,
    trans_lang: str = "",
    ruby_mode: LyricsRubyMode = "none",
    duration_ms: int | None = None,
) -> str:
    """Compile structured LyricsDocument to TTML (with tts:ruby, word spans, x-roman, x-translation)."""
    if not doc.lines:
        return ""

    timing = "Word" if any(line.words for line in doc.lines) else "Line"
    lang_attr = f" xml:lang={xml_quoteattr(doc.lang.strip())}" if doc.lang.strip() else ""
    lines_out: list[str] = [
        '<?xml version="1.0" encoding="utf-8"?>',
        (
            '<tt xmlns="http://www.w3.org/ns/ttml" '
            'xmlns:ttm="http://www.w3.org/ns/ttml#metadata" '
            'xmlns:tts="http://www.w3.org/ns/ttml#styling" '
            'xmlns:itunes="http://music.apple.com/lyric-ttml-internal"'
            f"{lang_attr} itunes:timing={xml_quoteattr(timing)}>"
        ),
        "  <body>",
        "    <div>",
    ]
    for idx, line in enumerate(doc.lines):
        next_start = doc.lines[idx + 1].start_ms if idx + 1 < len(doc.lines) else None
        lines_out.append(
            _render_ttml_paragraph(
                line,
                next_start,
                include_translation=include_translation,
                trans_lang=trans_lang,
                ruby_mode=ruby_mode,
                duration_ms=duration_ms,
            )
        )
    lines_out.extend(["    </div>", "  </body>", "</tt>"])
    return "\n".join(lines_out)


def compile_lyrics(
    doc: LyricsDocument,
    *,
    fmt: LyricsFormat = "lrc",
    layout: LyricsLayout = "same_ts",
    include_translation: bool = True,
    trans_lang: str = "",
    ruby_mode: LyricsRubyMode = "none",
    ruby_template: str = DEFAULT_RUBY_TEMPLATE,
    inline_separator: str = " / ",
    duration_ms: int | None = None,
) -> str:
    """Dispatch lyrics compilation to LRC, ELRC, or TTML format."""
    if fmt == "ttml":
        return compile_ttml(
            doc,
            include_translation=include_translation,
            trans_lang=trans_lang,
            ruby_mode=ruby_mode,
            duration_ms=duration_ms,
        )
    if fmt == "elrc":
        return compile_elrc(
            doc,
            layout=layout,
            include_translation=include_translation,
            trans_lang=trans_lang,
            ruby_mode=ruby_mode,
            ruby_template=ruby_template,
            inline_separator=inline_separator,
        )
    return compile_lrc(
        doc,
        layout=layout,
        include_translation=include_translation,
        trans_lang=trans_lang,
        ruby_mode=ruby_mode,
        ruby_template=ruby_template,
        inline_separator=inline_separator,
    )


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
        layers = _render_line_ruby_layers(line, ruby_mode=ruby_mode, ruby_template=ruby_template)
        _append_lrc_layers(
            out,
            line,
            layers,
            layout=layout,
            include_translation=include_translation,
            trans_lang=trans_lang,
            inline_separator=inline_separator,
        )
    return "\n".join(out)


def _merge_plain_translations(
    primary_lrc: str,
    active_translations: dict[str, str],
    lang: str,
    origin: str,
) -> LyricsDocument:
    plain_lines = [ln.strip() for ln in primary_lrc.splitlines() if ln.strip()]
    lines = [LyricLine(start_ms=0, text=ln) for ln in plain_lines]
    for t_lang, t_text in active_translations.items():
        t_plain = [ln.strip() for ln in t_text.splitlines() if ln.strip()]
        if len(t_plain) == len(lines):
            for line, t_val in zip(lines, t_plain, strict=True):
                line.translations[t_lang] = t_val
    return LyricsDocument(lang=lang, origin=origin, lines=lines)


def _find_nearest_line_index(
    lines: list[LyricLine],
    target_ts: int,
    used_indices: set[int],
    tolerance_ms: int,
) -> int | None:
    best_idx: int | None = None
    best_diff = tolerance_ms + 1
    for idx, line in enumerate(lines):
        if idx in used_indices:
            continue
        diff = abs(line.start_ms - target_ts)
        if diff <= tolerance_ms and diff < best_diff:
            best_diff = diff
            best_idx = idx
    return best_idx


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
        return _merge_plain_translations(primary_lrc, active_translations, lang, origin)

    lines = [LyricLine(start_ms=ts, text=txt) for ts, txt in primary_entries]
    for t_lang, t_text in active_translations.items():
        t_entries = parse_lrc_entries(t_text)
        if not t_entries:
            continue
        used_indices: set[int] = set()
        for t_ts, t_content in t_entries:
            best_idx = _find_nearest_line_index(lines, t_ts, used_indices, tolerance_ms)
            if best_idx is not None:
                lines[best_idx].translations[t_lang] = t_content
                used_indices.add(best_idx)
    return LyricsDocument(lang=lang, origin=origin, lines=lines)


def _resolve_patch_target_index(lines: list[LyricLine], lp: LyricLinePatch) -> int:
    if lp.index is None and lp.start_ms is None:
        raise ValueError("Each line patch must specify 'index' and/or 'start_ms'.")
    if lp.index is not None:
        if lp.index < 0 or lp.index >= len(lines):
            raise LookupError(f"Lyric line index out of range: {lp.index} (line_count={len(lines)})")
        if lp.start_ms is not None and lines[lp.index].start_ms != lp.start_ms:
            raise ValueError(
                f"Line patch mismatch: index {lp.index} has start_ms={lines[lp.index].start_ms}, "
                f"not {lp.start_ms}."
            )
        return lp.index

    matches = [i for i, ln in enumerate(lines) if ln.start_ms == lp.start_ms]
    if not matches:
        raise LookupError(f"No lyric line found with start_ms={lp.start_ms}.")
    if len(matches) > 1:
        raise ValueError(
            f"Ambiguous start_ms={lp.start_ms} matches {len(matches)} lines; specify 'index' instead."
        )
    return matches[0]


def _apply_line_patch(line: LyricLine, lp: LyricLinePatch) -> tuple[LyricLine, bool, bool]:
    line_data = line.model_dump()
    fields = lp.model_fields_set
    line_changed = False
    needs_sort = False

    if "new_start_ms" in fields and lp.new_start_ms is not None and lp.new_start_ms != line_data["start_ms"]:
        line_data["start_ms"] = lp.new_start_ms
        needs_sort = True
        line_changed = True
    if "end_ms" in fields:
        line_data["end_ms"] = lp.end_ms
        line_changed = True
    if "text" in fields and lp.text is not None:
        line_data["text"] = lp.text
        line_changed = True
    if "ruby" in fields:
        line_data["ruby"] = None if (lp.ruby is None or lp.ruby == "") else lp.ruby
        line_changed = True
    if "words" in fields:
        line_data["words"] = [w.model_dump() for w in (lp.words or [])]
        line_changed = True
    if "translations" in fields and lp.translations is not None:
        tr = dict(line_data.get("translations") or {})
        for k, v in lp.translations.items():
            if v is None or v == "":
                tr.pop(k, None)
            else:
                tr[k] = v
        line_data["translations"] = tr
        line_changed = True

    return LyricLine.model_validate(line_data), line_changed, needs_sort


def _resolve_header_value(
    current: str,
    override: str | None,
    patch: LyricsPatch,
    field_name: str,
) -> tuple[str, bool]:
    if override is not None:
        candidate = override.strip()
    elif field_name in patch.model_fields_set and getattr(patch, field_name) is not None:
        candidate = str(getattr(patch, field_name)).strip()
    else:
        return current, False
    return (candidate, True) if candidate != current else (current, False)


def apply_lyrics_patch(
    doc: LyricsDocument,
    patch: LyricsPatch,
    *,
    lang: str | None = None,
    origin: str | None = None,
) -> tuple[LyricsDocument, list[str], int]:
    """Apply an incremental LyricsPatch and optional header overrides to a LyricsDocument.

    Returns ``(updated_doc, changed_fields, patched_lines)``.
    Raises ``LookupError`` when a target line cannot be found and ``ValueError`` on validation/ambiguity errors.
    """
    changed_fields: list[str] = []
    new_lang, lang_changed = _resolve_header_value(doc.lang, lang, patch, "lang")
    if lang_changed:
        changed_fields.append("lang")

    new_origin, origin_changed = _resolve_header_value(doc.origin, origin, patch, "origin")
    if origin_changed:
        changed_fields.append("origin")

    lines = list(doc.lines)
    patched_lines = 0
    needs_sort = False
    for lp in patch.lines:
        target_idx = _resolve_patch_target_index(lines, lp)
        updated_line, line_changed, line_moved = _apply_line_patch(lines[target_idx], lp)
        lines[target_idx] = updated_line
        needs_sort = needs_sort or line_moved
        if line_changed:
            patched_lines += 1

    if needs_sort:
        lines.sort(key=lambda x: x.start_ms)
    updated = LyricsDocument.model_validate(
        {
            "schema_version": doc.schema_version,
            "lang": new_lang,
            "origin": new_origin,
            "lines": [ln.model_dump() for ln in lines],
        }
    )
    if patched_lines > 0 and "lines" not in changed_fields:
        changed_fields.append("lines")
    return updated, changed_fields, patched_lines
