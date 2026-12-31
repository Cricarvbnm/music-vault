"""Lightweight JSON-backed internationalization (i18n) helpers."""

from __future__ import annotations

import ctypes
import functools
import importlib.resources
import json
import locale
import os
import sys

SUPPORTED_LOCALES: tuple[str, ...] = ("zh_CN", "en_US")
DEFAULT_LOCALE = "zh_CN"
FALLBACK_LOCALE = "en_US"

_current_locale: str = DEFAULT_LOCALE


def _normalize_tag(tag: str | None) -> str | None:
    if not tag:
        return None
    cleaned = tag.strip().lower().replace("-", "_")
    if not cleaned or cleaned in ("c", "posix"):
        return None
    if cleaned.startswith("zh"):
        return "zh_CN"
    if cleaned.startswith("en"):
        return "en_US"
    return "en_US"


def _detect_windows_locale() -> str | None:
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    try:
        lang_id = int(windll.kernel32.GetUserDefaultUILanguage())
    except Exception:
        return None
    return "zh_CN" if (lang_id & 0x3FF) == 0x04 else "en_US"


def detect_system_locale() -> str:
    """Detect the best matching supported locale for the current OS/environment."""
    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        normalized = _normalize_tag(os.environ.get(env_key))
        if normalized is not None:
            return normalized
    if sys.platform == "win32":
        detected = _detect_windows_locale()
        if detected is not None:
            return detected
    loc_name, _ = locale.getlocale()
    return _normalize_tag(loc_name) or FALLBACK_LOCALE


def resolve_locale(preference: str | None) -> str:
    """Resolve a user language preference ('auto', 'zh_CN', 'en_US', etc.) to a supported locale."""
    pref = (preference or "").strip()
    if pref in SUPPORTED_LOCALES:
        return pref
    if not pref or pref.lower() == "auto":
        return detect_system_locale()
    return _normalize_tag(pref) or detect_system_locale()


@functools.cache
def load_catalog(code: str) -> dict[str, str]:
    """Load and cache the translation dictionary for a supported locale code."""
    raw = importlib.resources.files(__package__).joinpath("locales", f"{code}.json").read_text("utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Locale catalog {code!r} must be a JSON object")
    return {str(k): str(v) for k, v in data.items()}


def init_locale(preference: str | None = "auto") -> str:
    """Initialize the active locale from a preference string and return the resolved locale code."""
    global _current_locale
    _current_locale = resolve_locale(preference)
    return _current_locale


def set_locale(code: str) -> str:
    """Set the active locale and return the resolved locale code."""
    return init_locale(code)


def get_locale() -> str:
    """Return the currently active locale code."""
    return _current_locale


def t(key: str, **kwargs: object) -> str:
    """Translate a message key in the active locale with fallback to en_US and raw key."""
    template = load_catalog(_current_locale).get(key)
    if template is None:
        template = load_catalog(FALLBACK_LOCALE).get(key, key)
    return template.format(**kwargs) if kwargs else template
