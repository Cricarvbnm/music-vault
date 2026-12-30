"""Workspace storage managing plain-text canonical metadata, lyrics, covers, and config."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from ..domain.models import (
    DirectorySource,
    ExportProfile,
    ExportState,
    LyricsDocument,
    TrackMeta,
    WorkspaceConfig,
)
from ..domain.utils import generate_id, utc_now_iso
from .cache_db import LocalCacheDB
from .fs_utils import atomic_write_bytes, atomic_write_text, compute_bytes_sha256, detect_image_ext


class Workspace:
    """Plain-text workspace storing canonical metadata/lyrics separately from read-only sources."""

    def __init__(self, root: Path, cache_db: LocalCacheDB | None = None) -> None:
        self.root = Path(root).resolve()
        self.cache_db = cache_db
        self.workspace_key = LocalCacheDB.make_workspace_key(self.root)
        self.ensure_initialized()

    @property
    def config_path(self) -> Path:
        return self.root / "workspace.json"

    @property
    def export_state_path(self) -> Path:
        return self.root / "export-state.json"

    @property
    def tracks_dir(self) -> Path:
        return self.root / "tracks"

    @property
    def covers_dir(self) -> Path:
        return self.root / "covers"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    def ensure_cache(self) -> LocalCacheDB:
        if self.cache_db is None:
            self.cache_db = LocalCacheDB()
        return self.cache_db

    def ensure_initialized(self) -> None:
        for sub in (self.root, self.tracks_dir, self.covers_dir, self.exports_dir):
            sub.mkdir(parents=True, exist_ok=True)
        if not self.config_path.exists():
            self.save_config(WorkspaceConfig())
        if not self.export_state_path.exists():
            self.save_export_state(ExportState())

    # ---- Config / Sources / Profiles ----
    def load_config(self) -> WorkspaceConfig:
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        return WorkspaceConfig.model_validate(data)

    def save_config(self, config: WorkspaceConfig) -> None:
        atomic_write_text(self.config_path, config.model_dump_json(indent=2) + "\n")

    def add_source(self, name: str, path: Path, recursive: bool = False) -> DirectorySource:
        cfg = self.load_config()
        resolved = str(Path(path).resolve())
        source = DirectorySource(
            id=generate_id("src", 8),
            name=name.strip() or Path(resolved).name,
            path=resolved,
            recursive=recursive,
        )
        cfg.sources.append(source)
        self.save_config(cfg)
        return source

    def get_source(self, source_id: str) -> DirectorySource | None:
        for s in self.load_config().sources:
            if s.id == source_id:
                return s
        return None

    def update_source(self, source: DirectorySource) -> None:
        cfg = self.load_config()
        for idx, s in enumerate(cfg.sources):
            if s.id == source.id:
                cfg.sources[idx] = source
                self.save_config(cfg)
                return
        cfg.sources.append(source)
        self.save_config(cfg)

    def remove_source(self, source_id: str) -> None:
        cfg = self.load_config()
        cfg.sources = [s for s in cfg.sources if s.id != source_id]
        self.save_config(cfg)

    def get_profile(self, profile_id: str) -> ExportProfile:
        cfg = self.load_config()
        for p in cfg.export_profiles:
            if p.id == profile_id:
                return p
        raise KeyError(f"Export profile not found: {profile_id}")

    def upsert_profile(self, profile: ExportProfile) -> None:
        cfg = self.load_config()
        for idx, p in enumerate(cfg.export_profiles):
            if p.id == profile.id:
                cfg.export_profiles[idx] = profile
                self.save_config(cfg)
                return
        cfg.export_profiles.append(profile)
        self.save_config(cfg)

    def delete_profile(self, profile_id: str) -> None:
        cfg = self.load_config()
        if len(cfg.export_profiles) <= 1:
            raise ValueError("At least one export profile must remain.")
        cfg.export_profiles = [p for p in cfg.export_profiles if p.id != profile_id]
        self.save_config(cfg)

    # ---- Export state ----
    def load_export_state(self) -> ExportState:
        if not self.export_state_path.is_file():
            return ExportState()
        return ExportState.model_validate(json.loads(self.export_state_path.read_text(encoding="utf-8")))

    def save_export_state(self, state: ExportState) -> None:
        atomic_write_text(self.export_state_path, state.model_dump_json(indent=2) + "\n")

    # ---- Tracks / Lyrics / Covers ----
    def track_dir(self, track_id: str) -> Path:
        return self.tracks_dir / track_id

    def track_meta_path(self, track_id: str) -> Path:
        return self.track_dir(track_id) / "meta.json"

    def track_lyrics_path(self, track_id: str) -> Path:
        return self.track_dir(track_id) / "lyrics.json"

    def list_track_ids(self) -> list[str]:
        if not self.tracks_dir.exists():
            return []
        return sorted(p.name for p in self.tracks_dir.iterdir() if p.is_dir() and (p / "meta.json").is_file())

    def load_track_meta(self, track_id: str) -> TrackMeta:
        data = json.loads(self.track_meta_path(track_id).read_text(encoding="utf-8"))
        return TrackMeta.model_validate(data)

    def save_track_meta(self, meta: TrackMeta, update_cache: bool = True) -> None:
        meta.updated_at = utc_now_iso()
        p = self.track_meta_path(meta.track_id)
        atomic_write_text(p, meta.model_dump_json(indent=2) + "\n")
        if update_cache and self.cache_db is not None:
            has_lyrics = False
            has_ruby = False
            lp = self.track_lyrics_path(meta.track_id)
            if lp.is_file():
                try:
                    doc = self.load_lyrics(meta.track_id)
                    has_lyrics = bool(doc.lines)
                    has_ruby = any(bool(ln.ruby) for ln in doc.lines)
                except Exception:
                    has_lyrics = False
                    has_ruby = False
            eff_mtime = max(p.stat().st_mtime, lp.stat().st_mtime if lp.is_file() else 0.0)
            self.cache_db.upsert_track(
                self.workspace_key, meta, has_lyrics=has_lyrics, has_ruby=has_ruby, meta_mtime=eff_mtime
            )

    def delete_track_record(self, track_id: str) -> None:
        """Remove track metadata record from workspace ONLY (never touches source audio)."""
        tdir = self.track_dir(track_id)
        if tdir.exists():
            shutil.rmtree(tdir, ignore_errors=True)
        if self.cache_db is not None:
            self.cache_db.delete_track(self.workspace_key, track_id)

    def load_lyrics(self, track_id: str) -> LyricsDocument:
        p = self.track_lyrics_path(track_id)
        if not p.is_file():
            return LyricsDocument()
        return LyricsDocument.model_validate(json.loads(p.read_text(encoding="utf-8")))

    def save_lyrics(self, track_id: str, doc: LyricsDocument, update_cache: bool = True) -> None:
        p = self.track_lyrics_path(track_id)
        atomic_write_text(p, doc.model_dump_json(indent=2) + "\n")
        if update_cache and self.cache_db is not None:
            mp = self.track_meta_path(track_id)
            if mp.is_file():
                eff_mtime = max(mp.stat().st_mtime, p.stat().st_mtime)
                self.cache_db.upsert_track(
                    self.workspace_key,
                    self.load_track_meta(track_id),
                    has_lyrics=bool(doc.lines),
                    has_ruby=any(bool(ln.ruby) for ln in doc.lines),
                    meta_mtime=eff_mtime,
                )

    def store_cover(self, data: bytes) -> str:
        cover_hash = compute_bytes_sha256(data)
        ext = detect_image_ext(data)
        out = self.covers_dir / f"{cover_hash}{ext}"
        if not out.exists():
            atomic_write_bytes(out, data)
        return cover_hash

    def find_cover_path(self, cover_hash: str | None) -> Path | None:
        if not cover_hash:
            return None
        for ext in (".jpg", ".png", ".webp", ".jpeg"):
            p = self.covers_dir / f"{cover_hash}{ext}"
            if p.is_file():
                return p
        return None

    def load_cover_bytes(self, cover_hash: str | None) -> bytes | None:
        p = self.find_cover_path(cover_hash)
        return p.read_bytes() if p else None

    def resolve_source_file(self, meta: TrackMeta) -> Path | None:
        src = self.get_source(meta.source.source_id)
        if src is None:
            return None
        return Path(src.path) / Path(*meta.source.rel_path.split("/"))
