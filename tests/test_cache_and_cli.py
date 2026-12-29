"""Tests for local SQLite cache sync/search and Typer CLI commands."""

import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from music_vault.audio.ffmpeg_tools import resolve_ffmpeg
from music_vault.cli.main import app
from music_vault.core.cache_db import LocalCacheDB
from music_vault.core.library import MusicLibrary

runner = CliRunner()


def _make_mp3(ffmpeg_exe: str, path: Path, freq: int = 520) -> None:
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
            str(path),
        ],
        check=True,
        capture_output=True,
    )


def test_local_sqlite_cache_and_search(tmp_path: Path):
    ffmpeg_exe = resolve_ffmpeg()
    src = tmp_path / "Alpha - SingerX.mp3"
    _make_mp3(ffmpeg_exe, src)

    db = LocalCacheDB(db_path=tmp_path / "local.sqlite3")
    lib = MusicLibrary.init(tmp_path / "vault", cache_db=db)
    meta, _ = lib.import_audio(src, collection="default", mode="managed")
    meta.composers = ["CompY"]
    lib.save_track_meta(meta)

    sync_stats = db.sync_library(lib.root)
    assert sync_stats["total"] == 1

    assert len(db.search(lib.library_key, query="alpha")) == 1
    assert len(db.search(lib.library_key, query="compy")) == 1
    assert len(db.search(lib.library_key, collection="other")) == 0
    assert len(db.search(lib.library_key, missing_lyrics=True)) == 1


def test_cli_init_import_audit(tmp_path: Path):
    ffmpeg_exe = resolve_ffmpeg()
    vault_dir = tmp_path / "vault"
    src = tmp_path / "Beta - ArtistZ.mp3"
    _make_mp3(ffmpeg_exe, src)

    r1 = runner.invoke(app, ["init", str(vault_dir)])
    assert r1.exit_code == 0

    r2 = runner.invoke(app, ["import-files", str(vault_dir), str(src), "--collection", "default"])
    assert r2.exit_code == 0
    data = json.loads(r2.stdout)
    assert data["imported"][0]["title"] == "Beta"

    r3 = runner.invoke(app, ["audit", str(vault_dir), "--json"])
    assert r3.exit_code == 0
    audit = json.loads(r3.stdout)
    assert audit["total_tracks"] == 1
    assert audit["by_collection"]["default"] == 1


def test_cli_import_dir_recursive_and_external_ref(tmp_path: Path):
    ffmpeg_exe = resolve_ffmpeg()
    vault_dir = tmp_path / "vault"
    src_root = tmp_path / "incoming"
    sub = src_root / "nested"
    sub.mkdir(parents=True)
    _make_mp3(ffmpeg_exe, src_root / "Song1 - A.mp3", freq=440)
    _make_mp3(ffmpeg_exe, sub / "Song2 - B.mp3", freq=660)
    (sub / "Song2 - B.lrc").write_text("[00:01.00]Hello\n", encoding="utf-8")

    assert runner.invoke(app, ["init", str(vault_dir)]).exit_code == 0

    r = runner.invoke(
        app,
        ["import-dir", str(vault_dir), str(src_root), "--collection", "default", "--mode", "external_ref", "--recursive"],
    )
    assert r.exit_code == 0
    stats = json.loads(r.stdout)
    assert stats["imported"] == 2
    assert stats["lyrics_imported"] == 1
    assert stats["errors"] == []

    # Re-importing the same directory skips duplicates
    r_dup = runner.invoke(
        app,
        ["import-dir", str(vault_dir), str(src_root), "--collection", "default", "--mode", "managed", "--recursive"],
    )
    assert r_dup.exit_code == 0
    assert json.loads(r_dup.stdout)["skipped_duplicate"] == 2
