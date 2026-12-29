"""Source discovery, registration, priority ordering, and secret/non-secret settings separation."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from ..storage.fs_utils import atomic_write_text
from ..storage.paths import get_local_cache_dir, get_sources_dir
from .models import InstalledSource, SourceManifest

_SAFE_DIR_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _sanitize_dir_name(source_id: str) -> str:
    cleaned = _SAFE_DIR_RE.sub("_", source_id.strip()).strip("._")
    return cleaned or "source"


class SourceRegistry:
    """Manages built-in, imported, and linked external sources with isolated secret storage."""

    def __init__(
        self,
        sources_dir: Path | None = None,
        secrets_path: Path | None = None,
        builtin_dir: Path | None = None,
    ) -> None:
        self.sources_dir = Path(sources_dir).resolve() if sources_dir else get_sources_dir().resolve()
        self.installed_dir = self.sources_dir / "installed"
        self.state_path = self.sources_dir / "state.json"
        self.secrets_path = (
            Path(secrets_path).resolve()
            if secrets_path
            else (get_local_cache_dir() / "source_secrets.json").resolve()
        )
        self.builtin_dir = (
            Path(builtin_dir).resolve() if builtin_dir else (Path(__file__).resolve().parent / "builtin")
        )
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        self.installed_dir.mkdir(parents=True, exist_ok=True)
        self.secrets_path.parent.mkdir(parents=True, exist_ok=True)

    # ---- State & Secrets I/O ----
    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"order": [], "enabled": {}, "settings": {}, "linked_dirs": []}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {"order": [], "enabled": {}, "settings": {}, "linked_dirs": []}
        return {
            "order": list(data.get("order") or []),
            "enabled": dict(data.get("enabled") or {}),
            "settings": dict(data.get("settings") or {}),
            "linked_dirs": list(data.get("linked_dirs") or []),
        }

    def _save_state(self, state: dict[str, Any]) -> None:
        atomic_write_text(self.state_path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")

    def _load_secrets(self) -> dict[str, dict[str, Any]]:
        if not self.secrets_path.is_file():
            return {}
        try:
            data = json.loads(self.secrets_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)}
        except Exception:
            pass
        return {}

    def _save_secrets(self, secrets: dict[str, dict[str, Any]]) -> None:
        atomic_write_text(self.secrets_path, json.dumps(secrets, ensure_ascii=False, indent=2) + "\n")

    # ---- Manifest Validation & Discovery ----
    @staticmethod
    def validate_source_dir(folder: Path) -> SourceManifest:
        """Load and validate folder/source.json as a SourceManifest."""
        folder = Path(folder)
        manifest_path = folder / "source.json"
        if not manifest_path.is_file():
            raise ValueError(f"Missing source.json in {folder}")
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        return SourceManifest.model_validate(raw)

    def list_sources(
        self,
        capability: str | None = None,
        enabled_only: bool = False,
    ) -> list[InstalledSource]:
        """Discover built-in, imported, and linked sources sorted by priority."""
        state = self._load_state()
        order: list[str] = state["order"]
        enabled_map: dict[str, bool] = state["enabled"]

        discovered: dict[str, InstalledSource] = {}

        # 1. Built-in sources
        if self.builtin_dir.is_dir():
            for child in sorted(self.builtin_dir.iterdir()):
                if not child.is_dir() or not (child / "source.json").is_file():
                    continue
                try:
                    manifest = self.validate_source_dir(child)
                except Exception:
                    continue
                discovered[manifest.id] = InstalledSource(
                    manifest=manifest,
                    source_dir=child.resolve(),
                    builtin=True,
                    linked=False,
                    enabled=bool(enabled_map.get(manifest.id, True)),
                )

        # 2. Imported copies inside sources/installed/
        if self.installed_dir.is_dir():
            for child in sorted(self.installed_dir.iterdir()):
                if not child.is_dir() or not (child / "source.json").is_file():
                    continue
                try:
                    manifest = self.validate_source_dir(child)
                except Exception:
                    continue
                if manifest.id in discovered and discovered[manifest.id].builtin:
                    continue
                discovered[manifest.id] = InstalledSource(
                    manifest=manifest,
                    source_dir=child.resolve(),
                    builtin=False,
                    linked=False,
                    enabled=bool(enabled_map.get(manifest.id, True)),
                )

        # 3. User-linked local directories
        for raw_dir in state["linked_dirs"]:
            folder = Path(raw_dir)
            if not folder.is_dir() or not (folder / "source.json").is_file():
                continue
            try:
                manifest = self.validate_source_dir(folder)
            except Exception:
                continue
            if manifest.id in discovered and discovered[manifest.id].builtin:
                continue
            discovered[manifest.id] = InstalledSource(
                manifest=manifest,
                source_dir=folder.resolve(),
                builtin=False,
                linked=True,
                enabled=bool(enabled_map.get(manifest.id, True)),
            )

        # Apply ordering: explicit order first, then remaining sorted by (not builtin, id)
        ordered_ids: list[str] = [sid for sid in order if sid in discovered]
        remaining = sorted(
            (sid for sid in discovered if sid not in ordered_ids),
            key=lambda sid: (0 if discovered[sid].builtin else 1, sid),
        )
        ordered_ids.extend(remaining)

        result: list[InstalledSource] = []
        for idx, sid in enumerate(ordered_ids):
            src = discovered[sid]
            src.priority = idx
            if enabled_only and not src.enabled:
                continue
            if capability and capability not in src.manifest.capabilities:
                continue
            result.append(src)
        return result

    def get_source(self, source_id: str) -> InstalledSource | None:
        for src in self.list_sources():
            if src.manifest.id == source_id:
                return src
        return None

    # ---- Settings (non-secret in state.json, secret in local source_secrets.json) ----
    def get_effective_settings(self, source_id: str) -> dict[str, Any]:
        src = self.get_source(source_id)
        if src is None:
            return {}
        state = self._load_state()
        secrets = self._load_secrets()
        public_saved = dict(state["settings"].get(source_id) or {})
        secret_saved = dict(secrets.get(source_id) or {})

        effective: dict[str, Any] = {}
        for sdef in src.manifest.settings:
            if sdef.is_secret:
                if sdef.key in secret_saved:
                    effective[sdef.key] = secret_saved[sdef.key]
                else:
                    effective[sdef.key] = sdef.default
            else:
                if sdef.key in public_saved:
                    effective[sdef.key] = public_saved[sdef.key]
                else:
                    effective[sdef.key] = sdef.default
        return effective

    def save_source_settings(self, source_id: str, values: dict[str, Any]) -> None:
        src = self.get_source(source_id)
        if src is None:
            raise KeyError(f"Source not found: {source_id}")
        secret_keys = {sdef.key for sdef in src.manifest.settings if sdef.is_secret}

        state = self._load_state()
        secrets = self._load_secrets()
        pub_bucket = dict(state["settings"].get(source_id) or {})
        sec_bucket = dict(secrets.get(source_id) or {})

        for key, val in values.items():
            if key in secret_keys:
                if val is None or val == "":
                    sec_bucket.pop(key, None)
                else:
                    sec_bucket[key] = val
                pub_bucket.pop(key, None)
            else:
                pub_bucket[key] = val
                sec_bucket.pop(key, None)

        state["settings"][source_id] = pub_bucket
        self._save_state(state)

        if sec_bucket:
            secrets[source_id] = sec_bucket
        else:
            secrets.pop(source_id, None)
        self._save_secrets(secrets)

    # ---- Enable / Priority / Import / Remove ----
    def set_enabled(self, source_id: str, enabled: bool) -> None:
        state = self._load_state()
        state["enabled"][source_id] = bool(enabled)
        self._save_state(state)

    def move_priority(self, source_id: str, delta: int) -> None:
        if delta == 0:
            return
        sources = self.list_sources()
        ids = [s.manifest.id for s in sources]
        if source_id not in ids:
            return
        idx = ids.index(source_id)
        target = max(0, min(len(ids) - 1, idx + delta))
        if target == idx:
            return
        ids.pop(idx)
        ids.insert(target, source_id)
        state = self._load_state()
        state["order"] = ids
        self._save_state(state)

    def import_source_dir(self, folder: Path, link_only: bool = False) -> InstalledSource:
        folder = Path(folder).resolve()
        manifest = self.validate_source_dir(folder)

        # Reject colliding with built-in IDs
        for existing in self.list_sources():
            if existing.builtin and existing.manifest.id == manifest.id:
                raise ValueError(f"Source ID '{manifest.id}' conflicts with a built-in source.")

        state = self._load_state()
        if link_only:
            resolved_str = str(folder)
            if resolved_str not in state["linked_dirs"]:
                state["linked_dirs"].append(resolved_str)
            self._save_state(state)
        else:
            dest = self.installed_dir / _sanitize_dir_name(manifest.id)
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(folder, dest)
            # Remove any previously linked entry with same source ID
            new_links: list[str] = []
            for raw_dir in state["linked_dirs"]:
                try:
                    m = self.validate_source_dir(Path(raw_dir))
                    if m.id == manifest.id:
                        continue
                except Exception:
                    pass
                new_links.append(raw_dir)
            state["linked_dirs"] = new_links
            self._save_state(state)

        installed = self.get_source(manifest.id)
        if installed is None:
            raise RuntimeError(f"Failed to register source '{manifest.id}' from {folder}")
        return installed

    def remove_source(self, source_id: str) -> None:
        src = self.get_source(source_id)
        if src is None:
            return
        if src.builtin:
            raise ValueError(f"Built-in source '{source_id}' cannot be removed; disable it instead.")

        state = self._load_state()
        if src.linked:
            target = str(src.source_dir.resolve())
            state["linked_dirs"] = [d for d in state["linked_dirs"] if str(Path(d).resolve()) != target]
        else:
            if src.source_dir.exists() and self.installed_dir in src.source_dir.parents:
                shutil.rmtree(src.source_dir, ignore_errors=True)

        state["order"] = [sid for sid in state["order"] if sid != source_id]
        state["enabled"].pop(source_id, None)
        state["settings"].pop(source_id, None)
        self._save_state(state)

        secrets = self._load_secrets()
        if source_id in secrets:
            secrets.pop(source_id, None)
            self._save_secrets(secrets)
