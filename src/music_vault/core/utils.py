"""Core utility helpers for music-vault."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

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


def generate_track_id() -> str:
    return f"trk_{uuid.uuid4().hex[:12]}"


def strip_ruby(text: str) -> str:
    """Strip {base|reading} ruby annotations leaving only the base text."""
    return _RUBY_RE.sub(r"\1", text)


def render_ruby_inline(text: str) -> str:
    """Render {base|reading} as base(reading) for players without native ruby."""
    return _RUBY_RE.sub(r"\1(\2)", text)


def sanitize_filename(name: str, max_len: int = 180) -> str:
    """Convert arbitrary title/artist strings into a Windows/Linux safe filename stem."""
    cleaned = name.translate(_FILENAME_MAP)
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = cleaned.rstrip(". ")
    if not cleaned:
        cleaned = "untitled"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(". ")
    return cleaned


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write bytes to path using a temp file in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                # Some network filesystems (SMB) may not support fsync reliably
                pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    atomic_write_bytes(path, text.encode(encoding))


def compute_fast_sha256(path: Path, chunk_size: int = 65536) -> str:
    """Fast content fingerprint for SMB/large files: size + first/mid/last 64KB chunks."""
    size = path.stat().st_size
    h = hashlib.sha256()
    h.update(f"size:{size}:".encode("ascii"))
    with path.open("rb") as f:
        h.update(f.read(chunk_size))
        if size > chunk_size * 2:
            mid = max(0, (size // 2) - (chunk_size // 2))
            f.seek(mid)
            h.update(f.read(chunk_size))
        if size > chunk_size:
            f.seek(max(0, size - chunk_size))
            h.update(f.read(chunk_size))
    return h.hexdigest()


def compute_full_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            buf = f.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def compute_bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def get_local_cache_dir() -> Path:
    """Return local (non-SMB) cache directory for SQLite index and app state."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "music-vault"
        return Path.home() / "AppData" / "Local" / "music-vault"
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "music-vault"
    return Path.home() / ".cache" / "music-vault"


def split_artist_string(raw: str) -> list[str]:
    """Split a combined artist string into clean individual artist names."""
    if not raw or not raw.strip():
        return []
    # Preserve standalone names; split on common unambiguous delimiters
    parts = re.split(r"\s*[;；、]\s*|\s+/\s+|\s*&\s*|\s+feat\.?\s+", raw.strip(), flags=re.IGNORECASE)
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        item = p.strip()
        if item and item.lower() not in seen:
            seen.add(item.lower())
            out.append(item)
    return out
