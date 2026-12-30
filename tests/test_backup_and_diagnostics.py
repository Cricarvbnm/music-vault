"""Tests for workspace copy boundaries, failure cleanup, and crash log rotation."""

import shutil

import pytest

from music_vault.storage.backup import copy_workspace
from music_vault.storage.workspace import Workspace
from music_vault.ui import diagnostics


def test_workspace_copy_excludes_audio_exports_and_local_settings(tmp_path):
    ws = Workspace(tmp_path / "workspace")
    music = tmp_path / "audio"
    music.mkdir()
    ws.add_source("Library", music)
    (music / "original.mp3").write_bytes(b"audio")
    (ws.exports_dir / "copy.mp3").write_bytes(b"export")
    (ws.root / "app_settings.json").write_text("private")
    (ws.covers_dir / "cover.jpg").write_bytes(b"cover")
    (ws.tracks_dir / "notes.json").write_text("{}")
    backup = copy_workspace(ws, tmp_path / "副本")
    assert {p.name for p in backup.iterdir()} == {"tracks", "covers", "workspace.json", "export-state.json"}
    assert Workspace(backup).load_config() == ws.load_config()
    assert (backup / "tracks/notes.json").read_text() == "{}"
    (backup / "covers/cover.jpg").write_bytes(b"changed")
    assert (ws.covers_dir / "cover.jpg").read_bytes() == b"cover"
    for path in (backup, ws.root / "child", music / "child"):
        with pytest.raises(ValueError):
            copy_workspace(ws, path)


def test_copy_failure_keeps_source_and_removes_partial_output(tmp_path, monkeypatch):
    ws = Workspace(tmp_path / "workspace")

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(shutil, "copytree", fail)
    with pytest.raises(OSError, match="disk full"):
        copy_workspace(ws, tmp_path / "backup")
    assert list(tmp_path.iterdir()) == [ws.root]
    assert ws.config_path.exists()


def test_log_rotation_records_exception_traceback(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics, "get_local_cache_dir", lambda: tmp_path)
    log = diagnostics.record_failure(RuntimeError, None, None)
    assert log is not None
    log.write_bytes(b"x" * 262144)
    try:
        raise ValueError("boom-details")
    except ValueError as exc:
        diagnostics.record_failure(type(exc), exc, exc.__traceback__)
    text = log.read_text(encoding="utf-8")
    assert "ValueError" in text
    assert "boom-details" in text
    assert "test_backup_and_diagnostics.py" in text
    assert (log.parent / "errors.previous.log").is_file()


def test_record_errors_writes_and_rotates_and_skips_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostics, "get_local_cache_dir", lambda: tmp_path)
    assert diagnostics.record_errors("scan", []) is None
    assert not (tmp_path / "logs" / "errors.log").exists()

    log = diagnostics.record_errors(
        "scan",
        [("a.flac", "not a valid FLAC file"), ("b.mp3", "can't sync to MPEG frame")],
        summary="source=Library errors=2",
    )
    assert log is not None
    text = log.read_text(encoding="utf-8")
    assert "[scan] source=Library errors=2" in text
    assert "a.flac: not a valid FLAC file" in text
    assert "b.mp3: can't sync to MPEG frame" in text

    log.write_bytes(b"y" * 262144)
    diagnostics.record_errors("export", [("trk_1", "ffmpeg failed")], summary="profile=mp3 errors=1")
    assert (log.parent / "errors.previous.log").is_file()
    rotated = log.read_text(encoding="utf-8")
    assert "[export] profile=mp3 errors=1" in rotated
    assert "trk_1: ffmpeg failed" in rotated
