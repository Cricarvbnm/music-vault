"""Tests for Workspace, read-only DirectorySource scanner, fingerprint relinking, and local SQLite cache."""

import subprocess
from pathlib import Path

from music_vault.audio.ffmpeg_tools import resolve_ffmpeg
from music_vault.domain.models import LyricLine, LyricsDocument
from music_vault.storage.cache_db import LocalCacheDB
from music_vault.storage.scanner import scan_source
from music_vault.storage.workspace import Workspace


def _gen_mp3(ffmpeg_exe: str, out: Path, freq: int = 440) -> None:
    subprocess.run(
        [
            ffmpeg_exe,
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:duration=1.0",
            "-ar",
            "44100",
            str(out),
        ],
        check=True,
        capture_output=True,
    )


def test_scan_relink_and_missing_protection(tmp_path: Path):
    ffmpeg_exe = resolve_ffmpeg()
    src_dir = tmp_path / "library_src"
    src_dir.mkdir()
    track1 = src_dir / "Song One - Artist A.mp3"
    track2 = src_dir / "Song Two - Artist B.mp3"
    _gen_mp3(ffmpeg_exe, track1, freq=440)
    _gen_mp3(ffmpeg_exe, track2, freq=660)
    track1.with_suffix(".lrc").write_text("[00:01.00]Hello\n[00:01.00]你好\n", encoding="utf-8")

    db = LocalCacheDB(db_path=tmp_path / "cache.sqlite3")
    ws = Workspace(tmp_path / "workspace", cache_db=db)
    src = ws.add_source("Local Music", src_dir, recursive=False)

    # 1. Initial scan
    r1 = scan_source(ws, src.id)
    assert r1.added == 2
    assert r1.lyrics_imported == 1
    assert r1.errors == []

    counts = db.get_counts(ws.workspace_key)
    assert counts["all"] == 2
    assert counts["missing_lyrics"] == 1
    assert counts["missing_cover"] == 2
    assert counts["missing_source"] == 0
    assert counts["by_source"][src.id] == 2

    # User edits metadata & lyrics on Song One
    rows = db.query_tracks(ws.workspace_key, search="song one")
    assert len(rows) == 1
    tid1 = rows[0]["track_id"]
    meta1 = ws.load_track_meta(tid1)
    meta1.title = "Custom Edited Title"
    meta1.album = "Edited Album"
    meta1.genres = ["Electronic", "OST"]
    ws.save_track_meta(meta1)
    ws.save_lyrics(tid1, LyricsDocument(lines=[LyricLine(start_ms=500, text="Edited Lyric")]))

    # 2. Rename Song One and delete Song Two in the read-only source dir
    renamed = src_dir / "Renamed File.mp3"
    track1.rename(renamed)
    track2.unlink()

    r2 = scan_source(ws, src.id)
    assert r2.added == 0
    assert r2.relinked == 1
    assert r2.missing == 1

    # Verify user edits were preserved after relink
    relinked = ws.load_track_meta(tid1)
    assert relinked.title == "Custom Edited Title"
    assert relinked.album == "Edited Album"
    assert relinked.source.rel_path == "Renamed File.mp3"
    assert relinked.source.missing is False
    assert ws.load_lyrics(tid1).lines[0].text == "Edited Lyric"

    # Verify deleted Song Two is marked missing, NOT deleted
    counts2 = db.get_counts(ws.workspace_key)
    assert counts2["all"] == 2
    assert counts2["missing_source"] == 1
    assert len(db.query_tracks(ws.workspace_key, view="missing_source")) == 1
    assert len(db.query_tracks(ws.workspace_key, search="electronic")) == 1


def test_concurrent_scan_and_exact_duplicate_cleanup(tmp_path: Path):
    from concurrent.futures import ThreadPoolExecutor

    ffmpeg_exe = resolve_ffmpeg()
    src_dir = tmp_path / "library_src"
    src_dir.mkdir()
    track = src_dir / "Single Song - Artist X.mp3"
    _gen_mp3(ffmpeg_exe, track, freq=520)

    db = LocalCacheDB(db_path=tmp_path / "cache.sqlite3")
    ws = Workspace(tmp_path / "workspace", cache_db=db)
    src = ws.add_source("Local Music", src_dir, recursive=False)

    # 1. Two concurrent scans must never create duplicate records
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(scan_source, ws, src.id)
        f2 = pool.submit(scan_source, ws, src.id)
        f1.result()
        f2.result()

    tids = ws.list_track_ids()
    assert len(tids) == 1

    # 2. Manually inject an exact (source_id, rel_path) duplicate with richer metadata/lyrics
    base_meta = ws.load_track_meta(tids[0])
    dup_meta = base_meta.model_copy(deep=True)
    dup_meta.track_id = "trk_manual_dup"
    dup_meta.album = "Richer Album"
    ws.save_track_meta(dup_meta)
    ws.save_lyrics(dup_meta.track_id, LyricsDocument(lines=[LyricLine(start_ms=1000, text="Saved Lyric")]))
    assert len(ws.list_track_ids()) == 2

    scan_source(ws, src.id)
    remaining = ws.list_track_ids()
    assert len(remaining) == 1
    kept = ws.load_track_meta(remaining[0])
    assert kept.album == "Richer Album"
    assert ws.load_lyrics(remaining[0]).lines[0].text == "Saved Lyric"
    assert db.get_counts(ws.workspace_key)["all"] == 1
