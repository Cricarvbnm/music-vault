"""Pure utility helpers with no filesystem or UI side effects."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

_RUBY_RE = re.compile(r"\{([^|{}]+)\|([^{}]+)\}")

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


def render_ruby_inline(text: str) -> str:
    """Render {base|reading} as base(reading) for players without native ruby."""
    return _RUBY_RE.sub(r"\1(\2)", text)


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
