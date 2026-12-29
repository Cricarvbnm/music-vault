"""End-to-end audio tests: synthetic FLAC/MP3, ReplayGain 2.0, bake -18 LUFS, ID3v2.4, incremental retag."""

import subprocess
from pathlib import Path

from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp3 import MP3

from music_vault.audio.exporter import build_track
from music_vault.audio.ffmpeg_tools import measure_loudness_ebur128, resolve_ffmpeg
from music_vault.core.library import MusicLibrary
from music_vault.core.models import ExportProfile, LyricLine, LyricsDocument


def _gen_sine(ffmpeg_exe: str, out_path: Path, freq: int = 440, dur: float = 2.0, volume: str = "0.2") -> None:
    cmd = [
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
        str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True)


def _tiny_png() -> bytes:
    # Valid 1x1 PNG
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def test_replaygain_bake_tagging_and_incremental_retag(tmp_path: Path):
    ffmpeg_exe = resolve_ffmpeg()
    flac_src = tmp_path / "Test Song - Artist A;Artist B.flac"
    _gen_sine(ffmpeg_exe, flac_src, dur=2.0, volume="0.1")

    lib = MusicLibrary.init(tmp_path / "vault")
    cfg = lib.load_config()
    cfg.profiles["bake-mp3"] = ExportProfile(
        id="bake-mp3",
        format="mp3-v0",
        loudness="bake",
        target_lufs=-18.0,
        true_peak_db=-1.0,
        lra_target=50.0,
        include_composers_in_artists=True,
        write_sidecar_lrc=False,
    )
    lib.save_config(cfg)

    meta, created = lib.import_audio(flac_src, collection="default", mode="managed")
    assert created is True
    meta.composers = ["P-Chan"]
    meta.album = "Demo Album"
    meta.year = "2026"
    meta.cover_hash = lib.store_cover(_tiny_png())
    lib.save_track_meta(meta)

    lib.save_lyrics(
        meta.track_id,
        LyricsDocument(
            lines=[
                LyricLine(start_ms=1000, text="テスト歌詞", translations={"zh": "测试歌词"}),
            ]
        ),
    )

    # 1. Default profile: FLAC -> MP3 V0 with ReplayGain 2.0 (-18 LUFS)
    res1 = build_track(lib, meta.track_id, profile_id="default")
    assert res1["status"] == "built"
    out_mp3 = Path(res1["output"])
    assert out_mp3.is_file()
    assert not out_mp3.with_suffix(".lrc").exists()

    audio = MP3(str(out_mp3))
    tags = ID3(str(out_mp3))
    assert audio.tags.version == (2, 4, 0)
    assert list(tags["TIT2"].text) == ["Test Song"]
    assert "Artist A" in tags["TPE1"].text
    assert "P-Chan" in tags["TPE1"].text
    assert "Artist A" in tags["TXXX:ARTISTS"].text
    assert list(tags["TCOM"].text) == ["P-Chan"]
    assert list(tags["TALB"].text) == ["Demo Album"]
    assert [str(x) for x in tags["TDRC"].text] == ["2026"]
    assert any(k.startswith("APIC") for k in tags.keys())
    assert not any(k.startswith("SYLT") for k in tags.keys())
    assert any(k.startswith("USLT") for k in tags.keys())
    uslt_key = next(k for k in tags.keys() if k.startswith("USLT"))
    assert "テスト歌詞" in tags[uslt_key].text
    assert "测试歌词" in tags[uslt_key].text
    assert "TXXX:REPLAYGAIN_TRACK_GAIN" in tags
    assert "TXXX:REPLAYGAIN_TRACK_PEAK" in tags
    assert tags["TXXX:REPLAYGAIN_REFERENCE_LOUDNESS"].text[0] == "-18.00 LUFS"

    # 2. Unchanged rebuild skips
    res_skip = build_track(lib, meta.track_id, profile_id="default")
    assert res_skip["status"] == "skipped"

    # 3. Metadata-only change triggers retag without re-encoding
    meta = lib.load_track_meta(meta.track_id)
    meta.album = "Updated Album"
    lib.save_track_meta(meta)
    res_retag = build_track(lib, meta.track_id, profile_id="default")
    assert res_retag["status"] == "retagged"
    assert ID3(str(out_mp3))["TALB"].text[0] == "Updated Album"

    # 4. Lossless passthrough profile writes Vorbis Comments on FLAC
    res_flac = build_track(lib, meta.track_id, profile_id="lossless-rg")
    assert res_flac["status"] == "built"
    out_flac = Path(res_flac["output"])
    ftags = FLAC(str(out_flac))
    assert ftags.tags["album"] == ["Updated Album"]
    assert "replaygain_track_gain" in ftags.tags
    assert "lyrics" in ftags.tags
    assert len(ftags.pictures) == 1

    # 5. Baked -18 LUFS profile hits within +-1.5 LU of -18.0 LUFS
    res_bake = build_track(lib, meta.track_id, profile_id="bake-mp3")
    assert res_bake["status"] == "built"
    measured = measure_loudness_ebur128(Path(res_bake["output"]), ffmpeg_exe, target_lufs=-18.0)
    assert abs(measured.integrated_lufs - (-18.0)) <= 1.5
