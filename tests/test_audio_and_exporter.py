"""Tests for audio format handlers, EBU R128 loudness (ReplayGain & bake), lyrics modes, and incremental export."""

import subprocess
from pathlib import Path

from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp3 import MP3

from music_vault.audio.exporter import export_track
from music_vault.audio.ffmpeg_tools import measure_loudness_ebur128, resolve_ffmpeg
from music_vault.domain.models import ExportProfile, LyricLine, LyricsDocument
from music_vault.storage.cache_db import LocalCacheDB
from music_vault.storage.scanner import scan_source
from music_vault.storage.workspace import Workspace


def _gen_sine(ffmpeg_exe: str, out: Path, freq: int = 440, dur: float = 2.0, volume: str = "0.1") -> None:
    subprocess.run(
        [
            ffmpeg_exe,
            "-hide_banner",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={freq}:duration={dur}",
            "-af",
            f"volume={volume}",
            "-ar",
            "44100",
            str(out),
        ],
        check=True,
        capture_output=True,
    )


def _tiny_png() -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def test_full_metadata_loudness_lyrics_modes_and_incremental_export(tmp_path: Path):
    ffmpeg_exe = resolve_ffmpeg()
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    _gen_sine(ffmpeg_exe, src_dir / "Demo - Singer A;Singer B.flac", volume="0.1")

    db = LocalCacheDB(db_path=tmp_path / "cache.sqlite3")
    ws = Workspace(tmp_path / "ws", cache_db=db)
    src = ws.add_source("MySource", src_dir)
    scan_source(ws, src.id)

    tid = ws.list_track_ids()[0]
    meta = ws.load_track_meta(tid)
    meta.composers = ["Composer X"]
    meta.album = "Album One"
    meta.album_artists = ["Album Lead"]
    meta.track_number = 3
    meta.track_total = 10
    meta.disc_number = 1
    meta.disc_total = 2
    meta.year = "2025"
    meta.genres = ["Pop", "Acoustic"]
    meta.comment = "Clean note"
    meta.cover_hash = ws.store_cover(_tiny_png())
    ws.save_track_meta(meta)

    ws.save_lyrics(
        tid,
        LyricsDocument(
            lines=[LyricLine(start_ms=1000, text="Line 1", translations={"zh": "第一行", "en": "Line One"})]
        ),
    )

    # Custom profiles
    out_custom = tmp_path / "exported_album"
    ws.upsert_profile(
        ExportProfile(
            id="album-tree",
            name="Album Tree MP3",
            output_dir=str(out_custom),
            path_template="{album_artist}/{album}/{track_number} - {title}",
            format="mp3-v0",
            loudness="replaygain",
            include_composers_in_artists=True,
            lyrics_mode="both",
            lyrics_translation_lang="zh",
        )
    )
    ws.upsert_profile(
        ExportProfile(
            id="baked-test",
            name="Baked -18 LUFS",
            format="mp3-v0",
            loudness="bake",
            target_lufs=-18.0,
            lyrics_mode="none",
        )
    )

    # 1. Export MP3 with full ID3v2.4 + ReplayGain + embed & sidecar lyrics
    res1 = export_track(ws, tid, "album-tree")
    assert res1["status"] == "exported"
    mp3_path = Path(res1["output"])
    assert mp3_path == out_custom / "Album Lead" / "Album One" / "03 - Demo.mp3"
    assert mp3_path.with_suffix(".lrc").is_file()

    audio = MP3(str(mp3_path))
    tags = ID3(str(mp3_path))
    assert audio.tags.version == (2, 4, 0)
    assert list(tags["TIT2"].text) == ["Demo"]
    assert "Singer A" in tags["TPE1"].text
    assert "Composer X" in tags["TPE1"].text
    assert list(tags["TCOM"].text) == ["Composer X"]
    assert list(tags["TPE2"].text) == ["Album Lead"]
    assert list(tags["TALB"].text) == ["Album One"]
    assert list(tags["TRCK"].text) == ["3/10"]
    assert list(tags["TPOS"].text) == ["1/2"]
    assert [str(x) for x in tags["TDRC"].text] == ["2025"]
    assert "Pop" in tags["TCON"].text
    assert any(k.startswith("COMM") for k in tags.keys())
    assert any(k.startswith("APIC") for k in tags.keys())
    assert not any(k.startswith("SYLT") for k in tags.keys())
    assert "TXXX:REPLAYGAIN_TRACK_GAIN" in tags
    assert tags["TXXX:REPLAYGAIN_REFERENCE_LOUDNESS"].text[0] == "-18.00 LUFS"
    uslt_key = next(k for k in tags.keys() if k.startswith("USLT"))
    assert "第一行" in tags[uslt_key].text

    # 2. Unchanged export skips
    assert export_track(ws, tid, "album-tree")["status"] == "skipped"

    # 3. Metadata-only edit triggers retag without re-encoding
    meta.comment = "Updated note"
    ws.save_track_meta(meta)
    assert export_track(ws, tid, "album-tree")["status"] == "retagged"

    # 4. Lossless passthrough writes full FLAC Vorbis Comments
    res_flac = export_track(ws, tid, "lossless-rg")
    assert res_flac["status"] == "exported"
    ftags = FLAC(res_flac["output"])
    assert ftags.tags["tracknumber"] == ["3"]
    assert ftags.tags["tracktotal"] == ["10"]
    assert ftags.tags["genre"] == ["Pop", "Acoustic"]
    assert ftags.tags["comment"] == ["Updated note"]
    assert "replaygain_track_gain" in ftags.tags
    assert "lyrics" in ftags.tags
    assert len(ftags.pictures) == 1

    # 5. Baked -18 LUFS profile hits target within +-1.5 LU and writes no lyrics when mode=none
    res_bake = export_track(ws, tid, "baked-test")
    assert res_bake["status"] == "exported"
    baked_path = Path(res_bake["output"])
    assert not baked_path.with_suffix(".lrc").exists()
    btags = ID3(str(baked_path))
    assert not any(k.startswith("USLT") for k in btags.keys())
    measured = measure_loudness_ebur128(baked_path, ffmpeg_exe, target_lufs=-18.0)
    assert abs(measured.integrated_lufs - (-18.0)) <= 1.5
