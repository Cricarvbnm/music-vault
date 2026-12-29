"""Local SQLite cache index stored outside SMB/network drives."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from .models import TrackMeta
from .utils import get_local_cache_dir


class LocalCacheDB:
    """Fast local SQLite index synced from plain-text track JSON files."""

    def __init__(self, db_path: Path | None = None) -> None:
        if db_path is None:
            cache_dir = get_local_cache_dir()
            cache_dir.mkdir(parents=True, exist_ok=True)
            db_path = cache_dir / "cache.sqlite3"
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tracks (
                    library_key TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    collection TEXT NOT NULL,
                    title TEXT NOT NULL,
                    artists_json TEXT NOT NULL,
                    composers_json TEXT NOT NULL,
                    album TEXT NOT NULL,
                    year TEXT NOT NULL,
                    source_format TEXT NOT NULL,
                    source_mode TEXT NOT NULL,
                    has_cover INTEGER NOT NULL,
                    has_lyrics INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    unindexed INTEGER NOT NULL,
                    notes TEXT NOT NULL,
                    meta_mtime REAL NOT NULL,
                    PRIMARY KEY (library_key, track_id)
                );

                CREATE TABLE IF NOT EXISTS track_artists (
                    library_key TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    artist TEXT NOT NULL,
                    FOREIGN KEY (library_key, track_id)
                        REFERENCES tracks (library_key, track_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS track_composers (
                    library_key TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    composer TEXT NOT NULL,
                    FOREIGN KEY (library_key, track_id)
                        REFERENCES tracks (library_key, track_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_tracks_lib_col
                    ON tracks (library_key, collection);
                CREATE INDEX IF NOT EXISTS idx_track_artists_artist
                    ON track_artists (library_key, artist);
                CREATE INDEX IF NOT EXISTS idx_track_composers_composer
                    ON track_composers (library_key, composer);
                """
            )

    @staticmethod
    def make_library_key(library_root: Path) -> str:
        norm = str(library_root.resolve()).lower()
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]

    def upsert_track(
        self,
        library_key: str,
        meta: TrackMeta,
        has_lyrics: bool,
        meta_mtime: float = 0.0,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tracks (
                    library_key, track_id, collection, title, artists_json,
                    composers_json, album, year, source_format, source_mode,
                    has_cover, has_lyrics, status, unindexed, notes, meta_mtime
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(library_key, track_id) DO UPDATE SET
                    collection=excluded.collection,
                    title=excluded.title,
                    artists_json=excluded.artists_json,
                    composers_json=excluded.composers_json,
                    album=excluded.album,
                    year=excluded.year,
                    source_format=excluded.source_format,
                    source_mode=excluded.source_mode,
                    has_cover=excluded.has_cover,
                    has_lyrics=excluded.has_lyrics,
                    status=excluded.status,
                    unindexed=excluded.unindexed,
                    notes=excluded.notes,
                    meta_mtime=excluded.meta_mtime
                """,
                (
                    library_key,
                    meta.track_id,
                    meta.collection,
                    meta.title,
                    json.dumps(meta.artists, ensure_ascii=False),
                    json.dumps(meta.composers, ensure_ascii=False),
                    meta.album,
                    meta.year,
                    meta.source.format,
                    meta.source.mode,
                    1 if meta.cover_hash else 0,
                    1 if has_lyrics else 0,
                    meta.status,
                    1 if meta.unindexed else 0,
                    meta.notes,
                    meta_mtime,
                ),
            )
            conn.execute(
                "DELETE FROM track_artists WHERE library_key=? AND track_id=?",
                (library_key, meta.track_id),
            )
            conn.execute(
                "DELETE FROM track_composers WHERE library_key=? AND track_id=?",
                (library_key, meta.track_id),
            )
            conn.executemany(
                "INSERT INTO track_artists (library_key, track_id, artist) VALUES (?, ?, ?)",
                [(library_key, meta.track_id, a) for a in meta.artists],
            )
            conn.executemany(
                "INSERT INTO track_composers (library_key, track_id, composer) VALUES (?, ?, ?)",
                [(library_key, meta.track_id, c) for c in meta.composers],
            )

    def delete_track(self, library_key: str, track_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM tracks WHERE library_key=? AND track_id=?",
                (library_key, track_id),
            )

    def clear_library(self, library_key: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM tracks WHERE library_key=?", (library_key,))

    def sync_library(self, library_root: Path, force: bool = False) -> dict[str, int]:
        """Incrementally sync tracks/<id>/meta.json files into local SQLite."""
        from .library import MusicLibrary

        lib = MusicLibrary(library_root, cache_db=self)
        lib_key = self.make_library_key(library_root)
        tracks_dir = library_root / "tracks"
        if not tracks_dir.exists():
            self.clear_library(lib_key)
            return {"added_or_updated": 0, "deleted": 0, "total": 0}

        if force:
            self.clear_library(lib_key)

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT track_id, meta_mtime FROM tracks WHERE library_key=?",
                (lib_key,),
            ).fetchall()
            existing = {r["track_id"]: float(r["meta_mtime"]) for r in rows}

        seen: set[str] = set()
        updated = 0
        for child in tracks_dir.iterdir():
            if not child.is_dir():
                continue
            meta_path = child / "meta.json"
            if not meta_path.is_file():
                continue
            tid = child.name
            seen.add(tid)
            mtime = meta_path.stat().st_mtime
            lyrics_path = child / "lyrics.json"
            if not force and tid in existing and abs(existing[tid] - mtime) < 1e-6:
                continue
            try:
                meta = lib.load_track_meta(tid)
            except Exception:
                continue
            has_lyrics = False
            if lyrics_path.is_file():
                try:
                    doc = lib.load_lyrics(tid)
                    has_lyrics = bool(doc.lines)
                except Exception:
                    has_lyrics = False
            self.upsert_track(lib_key, meta, has_lyrics=has_lyrics, meta_mtime=mtime)
            updated += 1

        deleted_ids = set(existing.keys()) - seen
        if deleted_ids:
            with self._connect() as conn:
                conn.executemany(
                    "DELETE FROM tracks WHERE library_key=? AND track_id=?",
                    [(lib_key, tid) for tid in deleted_ids],
                )

        return {"added_or_updated": updated, "deleted": len(deleted_ids), "total": len(seen)}

    def search(
        self,
        library_key: str,
        query: str = "",
        collection: str | None = None,
        status: str | None = None,
        missing_lyrics: bool = False,
        missing_cover: bool = False,
    ) -> list[dict]:
        sql = "SELECT * FROM tracks WHERE library_key=?"
        params: list[object] = [library_key]
        if collection and collection != "all":
            sql += " AND collection=?"
            params.append(collection)
        if status and status != "all":
            sql += " AND status=?"
            params.append(status)
        if missing_lyrics:
            sql += " AND has_lyrics=0"
        if missing_cover:
            sql += " AND has_cover=0"
        if query and query.strip():
            like = f"%{query.strip().lower()}%"
            sql += (
                " AND (lower(title) LIKE ? OR lower(artists_json) LIKE ? "
                "OR lower(composers_json) LIKE ? OR lower(album) LIKE ? OR lower(notes) LIKE ?)"
            )
            params.extend([like, like, like, like, like])
        sql += " ORDER BY collection ASC, lower(title) ASC"

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        results: list[dict] = []
        for r in rows:
            results.append(
                {
                    "track_id": r["track_id"],
                    "collection": r["collection"],
                    "title": r["title"],
                    "artists": json.loads(r["artists_json"]),
                    "composers": json.loads(r["composers_json"]),
                    "album": r["album"],
                    "year": r["year"],
                    "source_format": r["source_format"],
                    "source_mode": r["source_mode"],
                    "has_cover": bool(r["has_cover"]),
                    "has_lyrics": bool(r["has_lyrics"]),
                    "status": r["status"],
                    "unindexed": bool(r["unindexed"]),
                    "notes": r["notes"],
                }
            )
        return results
