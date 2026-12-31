"""OS-standard workspace, cache, and app settings paths."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from pydantic import BaseModel

from .fs_utils import atomic_write_text


def get_default_workspace_dir() -> Path:
    """Return default OS user-data directory for the music-vault workspace."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "music-vault" / "workspace"
        return Path.home() / "AppData" / "Roaming" / "music-vault" / "workspace"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "music-vault" / "workspace"
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg) / "music-vault" / "workspace"
    return Path.home() / ".local" / "share" / "music-vault" / "workspace"


def get_sources_dir() -> Path:
    """Return default OS user-data directory for installed external sources and registry state."""
    return get_default_workspace_dir().parent / "sources"


def get_local_cache_dir() -> Path:
    """Return local (non-network) cache directory for SQLite index and app state."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "music-vault" / "cache"
        return Path.home() / "AppData" / "Local" / "music-vault" / "cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "music-vault"
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "music-vault"
    return Path.home() / ".cache" / "music-vault"


class AppSettings(BaseModel):
    workspace_dir: str | None = None
    proxy_url: str = ""
    language: str = "auto"

    def effective_workspace_dir(self) -> Path:
        if self.workspace_dir and self.workspace_dir.strip():
            return Path(self.workspace_dir.strip())
        return get_default_workspace_dir()


def _settings_path() -> Path:
    d = get_local_cache_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "app_settings.json"


def load_app_settings() -> AppSettings:
    p = _settings_path()
    if not p.is_file():
        return AppSettings()
    try:
        return AppSettings.model_validate(json.loads(p.read_text(encoding="utf-8")))
    except Exception:
        return AppSettings()


def save_app_settings(settings: AppSettings) -> None:
    p = _settings_path()
    atomic_write_text(p, settings.model_dump_json(indent=2) + "\n")
