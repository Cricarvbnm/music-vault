"""Pure utility helpers with no filesystem or UI side effects."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

_RUBY_RE = re.compile(r"\{([^|{}]+)\|([^{}]+)\}")

DEFAULT_RUBY_TEMPLATE = "{base}({reading})"
RUBY_TEMPLATE_PRESETS: tuple[tuple[str, str], ...] = (
    ("半角括号 · 漢字(かな)", "{base}({reading})"),
    ("全角括号 · 漢字（かな）", "{base}（{reading}）"),
    ("方括号 · 漢字[かな]", "{base}[{reading}]"),
    ("空格分隔 · 漢字 かな", "{base} {reading}"),
    ("HTML Ruby · <ruby>漢字<rt>かな</rt></ruby>", "<ruby>{base}<rt>{reading}</rt></ruby>"),
)

_FILENAME_MAP = str.maketrans(
    {
        "?": "？",
        ":": "：",
        "*": "＊",
        '"': "”",
        "<": "＜",
        ">": "＞",
        "|": "｜",
        "/": "_",
        "\\": "_",
    }
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def generate_id(prefix: str, length: int = 12) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:length]}"


def strip_ruby(text: str) -> str:
    """Strip {base|reading} ruby annotations leaving only the base text."""
    return _RUBY_RE.sub(r"\1", text)


def has_ruby_markup(text: str) -> bool:
    """Return True if text contains at least one {base|reading} annotation."""
    return bool(_RUBY_RE.search(text))


def iter_ruby_tokens(text: str) -> list[tuple[str, str | None]]:
    """Split text into ordered (base_or_plain, reading_or_None) tokens."""
    tokens: list[tuple[str, str | None]] = []
    pos = 0
    for m in _RUBY_RE.finditer(text):
        if m.start() > pos:
            tokens.append((text[pos : m.start()], None))
        tokens.append((m.group(1), m.group(2)))
        pos = m.end()
    if pos < len(text):
        tokens.append((text[pos:], None))
    return tokens


def render_ruby_reading(text: str) -> str:
    """Render {base|reading} leaving only the reading text."""
    return _RUBY_RE.sub(lambda m: m.group(2), text)


def validate_ruby_template(template: str) -> str:
    """Validate an inline ruby format template supporting {base} and {reading}."""
    if not template or not template.strip():
        raise ValueError("Invalid ruby_template: template cannot be empty.")
    try:
        r1 = template.format(base="漢", reading="かん")
        r2 = template.format(base="漢", reading="がく")
    except (KeyError, ValueError, IndexError) as exc:
        raise ValueError(
            f"Invalid ruby_template {template!r}: only {{base}} and {{reading}} placeholders are supported ({exc})."
        ) from exc
    if not r1.strip():
        raise ValueError(f"Invalid ruby_template {template!r}: rendered output cannot be empty.")
    if r1 == r2:
        raise ValueError(f"Invalid ruby_template {template!r}: template must include {{reading}}.")
    return template


def render_ruby_inline(text: str, template: str = DEFAULT_RUBY_TEMPLATE) -> str:
    """Render {base|reading} using a customizable template (default: base(reading))."""
    validate_ruby_template(template)
    return _RUBY_RE.sub(lambda m: template.format(base=m.group(1), reading=m.group(2)), text)


def sanitize_filename(name: str, max_len: int = 180) -> str:
    """Convert arbitrary text into a single Windows/Linux/macOS-safe path segment."""
    cleaned = name.translate(_FILENAME_MAP)
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.rstrip(". ")
    if not cleaned:
        cleaned = "untitled"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(". ")
    return cleaned


def split_multi_value(raw: str) -> list[str]:
    """Split a delimiter-separated metadata string into deduplicated items."""
    if not raw or not raw.strip():
        return []
    parts = re.split(r"\s*[;；、]\s*|\s+/\s+", raw.strip())
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        item = part.strip()
        if item and item.casefold() not in seen:
            seen.add(item.casefold())
            out.append(item)
    return out


def dedupe_strings(items: list[str]) -> list[str]:
    """Deduplicate non-empty strings while preserving original order and casing."""
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        clean = item.strip()
        if clean and clean.casefold() not in seen:
            seen.add(clean.casefold())
            out.append(clean)
    return out


def format_duration(duration_ms: int | None) -> str:
    """Format duration in milliseconds as MM:SS or H:MM:SS."""
    if duration_ms is None or duration_ms <= 0:
        return "--:--"
    total_sec = int(duration_ms // 1000)
    hours, rem = divmod(total_sec, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"
