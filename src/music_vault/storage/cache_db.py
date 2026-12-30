"""Local SQLite cache index stored strictly outside network shares."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from ..domain.models import TrackMeta
from .paths import get_local_cache_dir

if TYPE_CHECKING:
    from .workspace import Workspace


class LocalCacheDB:
    """Fast local SQLite index synced from plain-text workspace JSON files."""

    def __init__(self, db_path: Path | None = None) -> None:
        if db_path is None:
            cache_dir = get_local_cache_dir()
            cache_dir.mkdir(parents=True, exist_ok=True)
            db_path = cache_dir / "cache.sqlite3"
        else:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._init_schema()

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        # SQLite's context manager completes the transaction but leaves the file open.
        with closing(sqlite3.connect(str(self.db_path))) as conn, conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tracks (
                    workspace_key TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    artists_json TEXT NOT NULL,
                    composers_json TEXT NOT NULL,
                    album TEXT NOT NULL,
                    genres_json TEXT NOT NULL,
                    year TEXT NOT NULL,
                    source_format TEXT NOT NULL,
                    duration_ms INTEGER,
                    cover_hash TEXT,
                    has_cover INTEGER NOT NULL,
                    has_lyrics INTEGER NOT NULL,
                    has_ruby INTEGER NOT NULL DEFAULT 0,
                    is_missing INTEGER NOT NULL,
                    comment TEXT NOT NULL,
                    meta_mtime REAL NOT NULL,
                    PRIMARY KEY (workspace_key, track_id)
                );

                CREATE TABLE IF NOT EXISTS track_artists (
                    workspace_key TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    artist TEXT NOT NULL,
                    FOREIGN KEY (workspace_key, track_id)
                        REFERENCES tracks (workspace_key, track_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS track_composers (
                    workspace_key TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    composer TEXT NOT NULL,
                    FOREIGN KEY (workspace_key, track_id)
                        REFERENCES tracks (workspace_key, track_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS track_genres (
                    workspace_key TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    genre TEXT NOT NULL,
                    FOREIGN KEY (workspace_key, track_id)
                        REFERENCES tracks (workspace_key, track_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_tracks_ws_src
                    ON tracks (workspace_key, source_id);
                CREATE INDEX IF NOT EXISTS idx_track_artists_val
                    ON track_artists (workspace_key, artist);
                CREATE INDEX IF NOT EXISTS idx_track_composers_val
                    ON track_composers (workspace_key, composer);
                CREATE INDEX IF NOT EXISTS idx_track_genres_val
                    ON track_genres (workspace_key, genre);
                """
            )
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(tracks)").fetchall()}
            if "has_ruby" not in cols:
                conn.execute("ALTER TABLE tracks ADD COLUMN has_ruby INTEGER NOT NULL DEFAULT 0")
                conn.execute("UPDATE tracks SET meta_mtime = -1")

    @staticmethod
    def make_workspace_key(workspace_root: Path) -> str:
        norm = str(workspace_root.resolve()).lower()
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]

    def upsert_track(
        self,
        workspace_key: str,
        meta: TrackMeta,
        has_lyrics: bool,
        has_ruby: bool = False,
        meta_mtime: float = 0.0,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO tracks (
                    workspace_key, track_id, source_id, title, artists_json,
                    composers_json, album, genres_json, year, source_format,
                    duration_ms, cover_hash, has_cover, has_lyrics, has_ruby, is_missing,
                    comment, meta_mtime
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workspace_key, track_id) DO UPDATE SET
                    source_id=excluded.source_id,
                    title=excluded.title,
                    artists_json=excluded.artists_json,
                    composers_json=excluded.composers_json,
                    album=excluded.album,
                    genres_json=excluded.genres_json,
                    year=excluded.year,
                    source_format=excluded.source_format,
                    duration_ms=excluded.duration_ms,
                    cover_hash=excluded.cover_hash,
                    has_cover=excluded.has_cover,
                    has_lyrics=excluded.has_lyrics,
                    has_ruby=excluded.has_ruby,
                    is_missing=excluded.is_missing,
                    comment=excluded.comment,
                    meta_mtime=excluded.meta_mtime
                """,
                (
                    workspace_key,
                    meta.track_id,
                    meta.source.source_id,
                    meta.title,
                    json.dumps(meta.artists, ensure_ascii=False),
                    json.dumps(meta.composers, ensure_ascii=False),
                    meta.album,
                    json.dumps(meta.genres, ensure_ascii=False),
                    meta.year,
                    meta.source.format,
                    meta.source.duration_ms,
                    meta.cover_hash,
                    1 if meta.cover_hash else 0,
                    1 if has_lyrics else 0,
                    1 if has_ruby else 0,
                    1 if meta.source.missing else 0,
                    meta.comment,
                    meta_mtime,
                ),
            )
            for table, col, vals in (
                ("track_artists", "artist", meta.artists),
                ("track_composers", "composer", meta.composers),
                ("track_genres", "genre", meta.genres),
            ):
                conn.execute(
                    f"DELETE FROM {table} WHERE workspace_key=? AND track_id=?",
                    (workspace_key, meta.track_id),
                )
                if vals:
                    conn.executemany(
                        f"INSERT INTO {table} (workspace_key, track_id, {col}) VALUES (?, ?, ?)",
                        [(workspace_key, meta.track_id, v) for v in vals],
                    )

    def delete_track(self, workspace_key: str, track_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM tracks WHERE workspace_key=? AND track_id=?",
                (workspace_key, track_id),
            )

    def clear_workspace(self, workspace_key: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM tracks WHERE workspace_key=?", (workspace_key,))

    @staticmethod
    def _inspect_lyrics_flags(workspace: Workspace, track_id: str, lyrics_path: Path) -> tuple[bool, bool]:
        if not lyrics_path.is_file():
            return False, False
        try:
            doc = workspace.load_lyrics(track_id)
            return bool(doc.lines), any(bool(ln.ruby) for ln in doc.lines)
        except Exception:
            return False, False

    def _sync_track_dir(
        self,
        workspace: Workspace,
        ws_key: str,
        child: Path,
        existing: dict[str, float],
        *,
        force: bool,
    ) -> tuple[str | None, bool]:
        meta_path = child / "meta.json"
        if not child.is_dir() or not meta_path.is_file():
            return None, False
        tid = child.name
        lp = child / "lyrics.json"
        mtime = max(meta_path.stat().st_mtime, lp.stat().st_mtime if lp.is_file() else 0.0)
        if not force and tid in existing and abs(existing[tid] - mtime) < 1e-6:
            return tid, False
        try:
            meta = workspace.load_track_meta(tid)
        except Exception:
            return tid, False
        has_lyrics, has_ruby = self._inspect_lyrics_flags(workspace, tid, lp)
        self.upsert_track(ws_key, meta, has_lyrics=has_lyrics, has_ruby=has_ruby, meta_mtime=mtime)
        return tid, True

    def sync_workspace(self, workspace: Workspace, force: bool = False) -> dict[str, int]:
        """Incrementally sync workspace track JSON files into local SQLite."""
        ws_key = self.make_workspace_key(workspace.root)
        tracks_dir = workspace.tracks_dir
        if not tracks_dir.exists():
            self.clear_workspace(ws_key)
            return {"updated": 0, "deleted": 0, "total": 0}

        if force:
            self.clear_workspace(ws_key)

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT track_id, meta_mtime FROM tracks WHERE workspace_key=?",
                (ws_key,),
            ).fetchall()
            existing = {r["track_id"]: float(r["meta_mtime"]) for r in rows}

        seen: set[str] = set()
        updated = 0
        for child in tracks_dir.iterdir():
            tid, did_update = self._sync_track_dir(workspace, ws_key, child, existing, force=force)
            if tid is not None:
                seen.add(tid)
            if did_update:
                updated += 1

        deleted_ids = set(existing.keys()) - seen
        if deleted_ids:
            with self._connect() as conn:
                conn.executemany(
                    "DELETE FROM tracks WHERE workspace_key=? AND track_id=?",
                    [(ws_key, tid) for tid in deleted_ids],
                )
        return {"updated": updated, "deleted": len(deleted_ids), "total": len(seen)}

    def query_tracks(
        self,
        workspace_key: str,
        view: str = "all",
        source_id: str | None = None,
        search: str = "",
    ) -> list[dict]:
        sql = "SELECT * FROM tracks WHERE workspace_key=?"
        params: list[object] = [workspace_key]

        if source_id:
            sql += " AND source_id=?"
            params.append(source_id)
        if view == "missing_cover":
            sql += " AND has_cover=0"
        elif view == "missing_lyrics":
            sql += " AND has_lyrics=0"
        elif view == "missing_source":
            sql += " AND is_missing=1"

        if search and search.strip():
            like = f"%{search.strip().lower()}%"
            sql += (
                " AND (lower(title) LIKE ? OR lower(artists_json) LIKE ? "
                "OR lower(composers_json) LIKE ? OR lower(album) LIKE ? "
                "OR lower(genres_json) LIKE ? OR lower(comment) LIKE ?)"
            )
            params.extend([like, like, like, like, like, like])

        sql += " ORDER BY lower(title) ASC, track_id ASC"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        return [
            {
                "track_id": r["track_id"],
                "source_id": r["source_id"],
                "title": r["title"],
                "artists": json.loads(r["artists_json"]),
                "composers": json.loads(r["composers_json"]),
                "album": r["album"],
                "genres": json.loads(r["genres_json"]),
                "year": r["year"],
                "source_format": r["source_format"],
                "duration_ms": r["duration_ms"],
                "cover_hash": r["cover_hash"],
                "has_cover": bool(r["has_cover"]),
                "has_lyrics": bool(r["has_lyrics"]),
                "has_ruby": bool(r["has_ruby"]),
                "is_missing": bool(r["is_missing"]),
            }
            for r in rows
        ]

    def get_counts(self, workspace_key: str) -> dict:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN has_cover=0 THEN 1 ELSE 0 END) AS missing_cover,
                    SUM(CASE WHEN has_lyrics=0 THEN 1 ELSE 0 END) AS missing_lyrics,
                    SUM(CASE WHEN is_missing=1 THEN 1 ELSE 0 END) AS missing_source
                FROM tracks
                WHERE workspace_key=?
                """,
                (workspace_key,),
            ).fetchone()
            src_rows = conn.execute(
                "SELECT source_id, COUNT(*) AS cnt FROM tracks WHERE workspace_key=? GROUP BY source_id",
                (workspace_key,),
            ).fetchall()

        return {
            "all": int(row["total"] or 0),
            "missing_cover": int(row["missing_cover"] or 0),
            "missing_lyrics": int(row["missing_lyrics"] or 0),
            "missing_source": int(row["missing_source"] or 0),
            "by_source": {r["source_id"]: int(r["cnt"]) for r in src_rows},
        }
