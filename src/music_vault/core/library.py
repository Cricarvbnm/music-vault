"""Music library (vault) storage manager."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from .cache_db import LocalCacheDB
from .models import (
    ArtistRegistry,
    BuildState,
    LibraryConfig,
    LyricsDocument,
    SourceRef,
    TrackMeta,
)
from .utils import (
    atomic_write_bytes,
    atomic_write_text,
    compute_bytes_sha256,
    compute_fast_sha256,
    compute_full_sha256,
    generate_track_id,
    sanitize_filename,
    split_artist_string,
    utc_now_iso,
)

SUPPORTED_AUDIO_EXTS = {".mp3", ".flac"}

EXAMPLE_CUSTOM_HTTP_PROVIDER = {
    "id": "example_http",
    "name": "Example Custom HTTP Source",
    "kind": "http_json",
    "capability": "metadata",
    "enabled": True,
    "timeout": 10.0,
    "request": {
        "method": "GET",
        "url_template": "https://example.com/api/search?q={query_encoded}",
        "headers": {
            "User-Agent": "music-vault/0.1.0"
        }
    },
    "results_path": "data.items",
    "field_map": {
        "id": "id",
        "title": "title",
        "artists": "artists",
        "composers": "composers",
        "album": "album.name",
        "year": "release_year",
        "cover_url": "cover.url"
    },
    "transforms": {
        "artists": [{"type": "split", "sep": ";"}],
        "year": [{"type": "regex_replace", "pattern": "^(\\d{4}).*$", "repl": "\\1"}]
    }
}


def parse_filename_title_artist(stem: str) -> tuple[str, list[str]]:
    """Parse '<title> - <artists>' style filenames safely."""
    clean = stem.strip()
    if " - " in clean:
        title_part, artist_part = clean.rsplit(" - ", 1)
        artists = split_artist_string(artist_part)
        return title_part.strip() or clean, artists
    return clean, []


class MusicLibrary:
    """Plain-text canonical storage backed by a local SQLite cache."""

    def __init__(self, root: Path, cache_db: LocalCacheDB | None = None) -> None:
        self.root = Path(root).resolve()
        self.cache_db = cache_db
        self.library_key = LocalCacheDB.make_library_key(self.root)

    @property
    def config_path(self) -> Path:
        return self.root / "library.json"

    @property
    def artists_path(self) -> Path:
        return self.root / "artists.json"

    @property
    def build_state_path(self) -> Path:
        return self.root / "build-state.json"

    @property
    def providers_dir(self) -> Path:
        return self.root / "providers"

    @property
    def sources_dir(self) -> Path:
        return self.root / "sources"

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

    def exists(self) -> bool:
        return self.config_path.is_file()

    @classmethod
    def init(cls, root: Path, name: str = "Music Vault", cache_db: LocalCacheDB | None = None) -> "MusicLibrary":
        lib = cls(root, cache_db=cache_db)
        lib.root.mkdir(parents=True, exist_ok=True)
        for sub in [
            lib.providers_dir,
            lib.sources_dir / "default",
            lib.tracks_dir,
            lib.covers_dir,
            lib.exports_dir,
        ]:
            sub.mkdir(parents=True, exist_ok=True)

        if not lib.config_path.exists():
            lib.save_config(LibraryConfig(name=name))
        if not lib.artists_path.exists():
            lib.save_artists(ArtistRegistry())
        if not lib.build_state_path.exists():
            lib.save_build_state(BuildState())

        example_path = lib.providers_dir / "example_custom_http.json.example"
        if not example_path.exists():
            atomic_write_text(
                example_path,
                json.dumps(EXAMPLE_CUSTOM_HTTP_PROVIDER, ensure_ascii=False, indent=2) + "\n",
            )
        return lib

    def load_config(self) -> LibraryConfig:
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        return LibraryConfig.model_validate(data)

    def save_config(self, config: LibraryConfig) -> None:
        atomic_write_text(
            self.config_path,
            config.model_dump_json(indent=2) + "\n",
        )

    def load_artists(self) -> ArtistRegistry:
        if not self.artists_path.is_file():
            return ArtistRegistry()
        data = json.loads(self.artists_path.read_text(encoding="utf-8"))
        return ArtistRegistry.model_validate(data)

    def save_artists(self, registry: ArtistRegistry) -> None:
        atomic_write_text(
            self.artists_path,
            registry.model_dump_json(indent=2) + "\n",
        )

    def load_build_state(self) -> BuildState:
        if not self.build_state_path.is_file():
            return BuildState()
        data = json.loads(self.build_state_path.read_text(encoding="utf-8"))
        return BuildState.model_validate(data)

    def save_build_state(self, state: BuildState) -> None:
        atomic_write_text(
            self.build_state_path,
            state.model_dump_json(indent=2) + "\n",
        )

    def track_dir(self, track_id: str) -> Path:
        return self.tracks_dir / track_id

    def track_meta_path(self, track_id: str) -> Path:
        return self.track_dir(track_id) / "meta.json"

    def track_lyrics_path(self, track_id: str) -> Path:
        return self.track_dir(track_id) / "lyrics.json"

    def list_track_ids(self) -> list[str]:
        if not self.tracks_dir.exists():
            return []
        return sorted(
            p.name
            for p in self.tracks_dir.iterdir()
            if p.is_dir() and (p / "meta.json").is_file()
        )

    def load_track_meta(self, track_id: str) -> TrackMeta:
        p = self.track_meta_path(track_id)
        data = json.loads(p.read_text(encoding="utf-8"))
        return TrackMeta.model_validate(data)

    def save_track_meta(self, meta: TrackMeta, update_cache: bool = True) -> None:
        meta.updated_at = utc_now_iso()
        p = self.track_meta_path(meta.track_id)
        atomic_write_text(p, meta.model_dump_json(indent=2) + "\n")
        if update_cache and self.cache_db is not None:
            has_lyrics = False
            lp = self.track_lyrics_path(meta.track_id)
            if lp.is_file():
                try:
                    has_lyrics = bool(self.load_lyrics(meta.track_id).lines)
                except Exception:
                    has_lyrics = False
            self.cache_db.upsert_track(self.library_key, meta, has_lyrics=has_lyrics, meta_mtime=p.stat().st_mtime)

    def load_lyrics(self, track_id: str) -> LyricsDocument:
        p = self.track_lyrics_path(track_id)
        if not p.is_file():
            return LyricsDocument()
        data = json.loads(p.read_text(encoding="utf-8"))
        return LyricsDocument.model_validate(data)

    def save_lyrics(self, track_id: str, doc: LyricsDocument, update_cache: bool = True) -> None:
        p = self.track_lyrics_path(track_id)
        atomic_write_text(p, doc.model_dump_json(indent=2) + "\n")
        if update_cache and self.cache_db is not None:
            mp = self.track_meta_path(track_id)
            if mp.is_file():
                meta = self.load_track_meta(track_id)
                self.cache_db.upsert_track(
                    self.library_key,
                    meta,
                    has_lyrics=bool(doc.lines),
                    meta_mtime=mp.stat().st_mtime,
                )

    def store_cover(self, data: bytes) -> str:
        """Store cover image deduplicated by SHA-256 hash."""
        cover_hash = compute_bytes_sha256(data)
        ext = _detect_image_ext(data)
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

    def resolve_source_path(self, source: SourceRef) -> Path:
        p = Path(source.path)
        if source.mode == "managed":
            return (self.root / p).resolve()
        if p.is_absolute():
            return p
        return (self.root / p).resolve()

    def _find_by_fast_sha(self, fast_sha: str) -> TrackMeta | None:
        for tid in self.list_track_ids():
            try:
                m = self.load_track_meta(tid)
                if m.source.fast_sha256 == fast_sha:
                    return m
            except Exception:
                continue
        return None

    def import_audio(
        self,
        file_path: Path,
        collection: str = "default",
        mode: str = "managed",
        lrc_path: Path | None = None,
        extra_tag_path: Path | None = None,
        skip_duplicate: bool = True,
        artist_registry: ArtistRegistry | None = None,
        existing_hashes: dict[str, TrackMeta] | None = None,
    ) -> tuple[TrackMeta, bool]:
        """Import a single MP3 or FLAC file into the library.

        Returns (meta, created_new).
        """
        from ..audio.lyrics import parse_lrc, read_text_with_fallback
        from ..audio.tagger import read_basic_tags

        src = Path(file_path).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Audio file not found: {src}")

        ext = src.suffix.lower()
        if ext not in SUPPORTED_AUDIO_EXTS:
            raise ValueError(f"Unsupported audio format: {ext} (only .mp3 and .flac supported)")
        fmt = ext.lstrip(".")

        fast_sha = compute_fast_sha256(src)
        if skip_duplicate:
            dup = existing_hashes.get(fast_sha) if existing_hashes is not None else self._find_by_fast_sha(fast_sha)
            if dup is not None:
                return dup, False

        tags = read_basic_tags(src)
        if extra_tag_path is not None and extra_tag_path.is_file():
            extra_tags = read_basic_tags(extra_tag_path)
            for k in ("title", "artists", "composers", "album", "album_artists", "year"):
                if not tags.get(k) and extra_tags.get(k):
                    tags[k] = extra_tags[k]
            if not tags.get("cover_bytes") and extra_tags.get("cover_bytes"):
                tags["cover_bytes"] = extra_tags["cover_bytes"]

        parsed_title, parsed_artists = parse_filename_title_artist(src.stem)
        title = (tags.get("title") or "").strip() or parsed_title
        artists = tags.get("artists") or parsed_artists
        composers = tags.get("composers") or []
        album = (tags.get("album") or "").strip()
        album_artists = tags.get("album_artists") or []
        year = (tags.get("year") or "").strip()

        reg = artist_registry if artist_registry is not None else self.load_artists()
        artists = reg.normalize_list(artists)
        composers = reg.normalize_list(composers)
        album_artists = reg.normalize_list(album_artists)

        track_id = generate_track_id()
        size_bytes = src.stat().st_size
        full_sha: str | None = None

        if mode == "managed":
            col_dir = self.sources_dir / collection
            col_dir.mkdir(parents=True, exist_ok=True)
            safe_stem = sanitize_filename(src.stem)
            dst_name = f"{safe_stem}__{track_id[-6:]}{ext}"
            dst_path = col_dir / dst_name
            shutil.copy2(src, dst_path)
            full_sha = compute_full_sha256(dst_path)
            rel_path = dst_path.relative_to(self.root).as_posix()
            source_ref = SourceRef(
                mode="managed",
                path=rel_path,
                format=fmt,  # type: ignore[arg-type]
                size_bytes=size_bytes,
                fast_sha256=fast_sha,
                full_sha256=full_sha,
                duration_ms=tags.get("duration_ms"),
            )
        else:
            source_ref = SourceRef(
                mode="external_ref",
                path=str(src),
                format=fmt,  # type: ignore[arg-type]
                size_bytes=size_bytes,
                fast_sha256=fast_sha,
                full_sha256=None,
                duration_ms=tags.get("duration_ms"),
            )

        cover_hash: str | None = None
        if tags.get("cover_bytes"):
            cover_hash = self.store_cover(tags["cover_bytes"])

        is_cover = bool(re.search(r"\bcover\b|歌ってみた", src.stem, flags=re.IGNORECASE))
        unindexed = False
        if self.config_path.is_file():
            col_cfg = self.load_config().collections.get(collection)
            if col_cfg is not None:
                unindexed = not col_cfg.allow_auto_scrape
        meta = TrackMeta(
            track_id=track_id,
            collection=collection,
            title=title,
            artists=artists,
            composers=composers,
            album=album,
            album_artists=album_artists,
            year=year,
            cover_hash=cover_hash,
            is_cover=is_cover,
            unindexed=unindexed,
            status="raw",
            source=source_ref,
        )
        self.save_track_meta(meta, update_cache=False)

        # Import lyrics if explicit or sibling .lrc exists
        chosen_lrc = lrc_path
        if chosen_lrc is None:
            sibling = src.with_suffix(".lrc")
            if sibling.is_file():
                chosen_lrc = sibling
        has_lyrics = False
        if chosen_lrc is not None and chosen_lrc.is_file():
            raw_text = read_text_with_fallback(chosen_lrc)
            doc = parse_lrc(raw_text, source=f"lrc:{chosen_lrc.name}")
            if doc.lines:
                self.save_lyrics(track_id, doc, update_cache=False)
                has_lyrics = True

        if self.cache_db is not None:
            mp = self.track_meta_path(track_id)
            self.cache_db.upsert_track(self.library_key, meta, has_lyrics=has_lyrics, meta_mtime=mp.stat().st_mtime)

        if existing_hashes is not None:
            existing_hashes[fast_sha] = meta
        return meta, True

    def import_directory(
        self,
        dir_path: Path,
        collection: str = "default",
        mode: str = "managed",
        recursive: bool = False,
    ) -> dict[str, Any]:
        """Scan any folder for .mp3/.flac files (and sibling .lrc) and import them into a collection."""
        target = Path(dir_path).resolve()
        if not target.is_dir():
            raise NotADirectoryError(f"Directory not found: {target}")

        reg = self.load_artists()
        existing_hashes: dict[str, TrackMeta] = {}
        for tid in self.list_track_ids():
            try:
                m = self.load_track_meta(tid)
                existing_hashes[m.source.fast_sha256] = m
            except Exception:
                continue

        stats: dict[str, Any] = {
            "imported": 0,
            "skipped_duplicate": 0,
            "lyrics_imported": 0,
            "errors": [],
        }

        iterator = target.rglob("*") if recursive else target.iterdir()
        for f in sorted(iterator):
            if not f.is_file() or f.suffix.lower() not in SUPPORTED_AUDIO_EXTS:
                continue
            try:
                meta, created = self.import_audio(
                    f,
                    collection=collection,
                    mode=mode,
                    skip_duplicate=True,
                    artist_registry=reg,
                    existing_hashes=existing_hashes,
                )
                if created:
                    stats["imported"] += 1
                    if self.track_lyrics_path(meta.track_id).is_file():
                        stats["lyrics_imported"] += 1
                else:
                    stats["skipped_duplicate"] += 1
            except Exception as exc:
                stats["errors"].append({"file": str(f), "error": str(exc)})

        self.ensure_cache().sync_library(self.root)
        return stats

    def audit(self, profile_id: str = "default") -> dict[str, Any]:
        """Compute library health statistics."""
        state = self.load_build_state()
        total = 0
        by_collection: dict[str, int] = {}
        by_status: dict[str, int] = {}
        missing_cover = 0
        missing_lyrics = 0
        missing_album = 0
        missing_source = 0
        not_built = 0
        alias_hints: list[dict[str, str]] = []
        reg = self.load_artists()

        for tid in self.list_track_ids():
            try:
                meta = self.load_track_meta(tid)
            except Exception:
                continue
            total += 1
            by_collection[meta.collection] = by_collection.get(meta.collection, 0) + 1
            by_status[meta.status] = by_status.get(meta.status, 0) + 1
            if not meta.cover_hash or not self.find_cover_path(meta.cover_hash):
                missing_cover += 1
            lp = self.track_lyrics_path(tid)
            has_lyrics = False
            if lp.is_file():
                try:
                    has_lyrics = bool(self.load_lyrics(tid).lines)
                except Exception:
                    has_lyrics = False
            if not has_lyrics:
                missing_lyrics += 1
            if not meta.album.strip():
                missing_album += 1
            if not self.resolve_source_path(meta.source).is_file():
                missing_source += 1
            if BuildState.key(profile_id, tid) not in state.records:
                not_built += 1
            for a in meta.artists + meta.composers:
                canon = reg.normalize(a)
                if canon != a:
                    alias_hints.append({"track_id": tid, "from": a, "to": canon})

        return {
            "total_tracks": total,
            "by_collection": by_collection,
            "by_status": by_status,
            "missing_cover": missing_cover,
            "missing_lyrics": missing_lyrics,
            "missing_album": missing_album,
            "missing_source": missing_source,
            "not_built": not_built,
            "alias_normalization_hints": alias_hints[:50],
        }


def _detect_image_ext(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    return ".jpg"
