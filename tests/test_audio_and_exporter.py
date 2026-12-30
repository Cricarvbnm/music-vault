"""Tests for audio format handlers, EBU R128 loudness (ReplayGain & linear/loudnorm bake), lyrics modes, and incremental export."""

import subprocess
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import APIC, COMM, ID3, USLT
from mutagen.mp3 import MP3

from music_vault.audio.exporter import export_track
from music_vault.audio.ffmpeg_tools import measure_loudness_ebur128, resolve_ffmpeg
from music_vault.audio.formats import MP3FormatHandler
from music_vault.audio.loudness import (
    REPLAYGAIN_STANDARD_LUFS,
    compute_linear_bake_plan,
    derive_loudness_info,
    describe_export_behavior,
    parse_ebur128_summary,
    resolve_effective_sample_rate,
    retarget_loudness_info,
)
from music_vault.domain.models import ExportProfile, LyricLine, LyricsDocument
from music_vault.storage.cache_db import LocalCacheDB
from music_vault.storage.scanner import scan_source
from music_vault.storage.workspace import Workspace


def test_external_ffmpeg_lookup(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: {"ffmpeg": "system", "custom": "override"}.get(name))
    assert resolve_ffmpeg("custom") == "override"
    assert resolve_ffmpeg() == "system"
    with pytest.raises(RuntimeError, match="FFmpeg not found"):
        resolve_ffmpeg("missing")


def _gen_sine(
    ffmpeg_exe: str,
    out: Path,
    freq: int = 440,
    dur: float = 2.0,
    volume: str = "0.1",
    sample_rate: int = 44100,
) -> None:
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
            str(sample_rate),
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


def test_loudness_helpers_and_legacy_migration():
    # Legacy "passthrough" migrates transparently to "original", sample_rate=0 -> None
    migrated = ExportProfile.model_validate(
        {"id": "legacy", "name": "Legacy", "format": "passthrough", "sample_rate": 0}
    )
    assert migrated.format == "original"
    assert migrated.sample_rate is None

    # parse_ebur128_summary ignores per-frame Peak lines and parses -inf silence cleanly
    sample_stderr = (
        "[Parsed_ebur128_0 @ 0x0] t: 0.1 TARGET:-23 LUFS M: -70.0 Peak: -3.0 dBFS\n"
        "[Parsed_ebur128_0 @ 0x0] Summary:\n"
        "  Integrated loudness:\n"
        "    I:         -22.5 LUFS\n"
        "  True peak:\n"
        "    Peak:       -1.2 dBFS\n"
    )
    i_lufs, tp = parse_ebur128_summary(sample_stderr)
    assert i_lufs == -22.5
    assert tp == -1.2

    silence_stderr = "Summary:\n  I:         -inf LUFS\n  True peak:\n    Peak:       -inf dBFS\n"
    si, stp = parse_ebur128_summary(silence_stderr)
    s_info = derive_loudness_info(si, stp)
    assert s_info.track_gain_db == 0.0
    assert s_info.track_peak_linear == 0.0

    # Retargeting recomputes gain without re-measuring
    src = derive_loudness_info(-23.0, -4.0, reference_lufs=REPLAYGAIN_STANDARD_LUFS)
    assert src.track_gain_db == 5.0
    retargeted = retarget_loudness_info(src, -14.0)
    assert retargeted.track_gain_db == 9.0
    assert retargeted.reference_lufs == -14.0

    # Linear bake plan caps gain when true peak headroom is tight
    dynamic_src = derive_loudness_info(-24.0, -3.0)
    limited_plan = compute_linear_bake_plan(dynamic_src, target_lufs=-14.0, true_peak_db=-1.5)
    assert limited_plan.desired_gain_db == 10.0
    assert limited_plan.max_safe_gain_db == 1.5
    assert limited_plan.applied_gain_db == 1.5
    assert limited_plan.peak_limited is True
    assert limited_plan.skipped_noop is False

    # Sample rate resolution preserves 48k, clamps 96k for MP3
    assert resolve_effective_sample_rate(48000, "flac", None) == 48000
    assert resolve_effective_sample_rate(48000, "mp3", None) == 48000
    assert resolve_effective_sample_rate(96000, "mp3", None) == 48000
    assert resolve_effective_sample_rate(88200, "mp3", None) == 44100
    assert resolve_effective_sample_rate(48000, "flac", 44100) == 44100

    # Behavior summary warnings are non-empty when expected
    rg_warn = describe_export_behavior(
        ExportProfile(id="w1", name="w1", format="original", loudness="replaygain", target_lufs=-14.0)
    )
    assert rg_warn.will_reencode == "never"
    assert any("-18 LUFS" in w for w in rg_warn.warnings)

    orig_bake_warn = describe_export_behavior(
        ExportProfile(id="w2", name="w2", format="original", loudness="bake", target_lufs=-14.0)
    )
    assert orig_bake_warn.will_reencode == "always"
    assert any("MP3" in w for w in orig_bake_warn.warnings)


def test_full_metadata_loudness_lyrics_modes_and_incremental_export(tmp_path: Path):
    ffmpeg_exe = resolve_ffmpeg()
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    _gen_sine(ffmpeg_exe, src_dir / "Demo - Singer A;Singer B.flac", volume="0.1", sample_rate=48000)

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
            id="baked-linear-test",
            name="Baked Linear -14 LUFS",
            format="mp3-v0",
            loudness="bake",
            bake_mode="linear",
            target_lufs=-14.0,
            true_peak_db=-1.5,
            lyrics_mode="none",
        )
    )
    ws.upsert_profile(
        ExportProfile(
            id="baked-loudnorm-flac",
            name="Baked Loudnorm FLAC",
            format="original",
            loudness="bake",
            bake_mode="loudnorm",
            target_lufs=-14.0,
            true_peak_db=-1.5,
            sample_rate=None,
            lyrics_mode="none",
        )
    )

    # 1. Export MP3 with full ID3v2.4 + ReplayGain + embed & sidecar lyrics
    res1 = export_track(ws, tid, "album-tree")
    assert res1["status"] == "exported"
    assert res1["reencoded"] is True
    mp3_path = Path(res1["output"])
    assert mp3_path == out_custom / "Album Lead" / "Album One" / "03 - Demo.mp3"
    assert mp3_path.with_suffix(".lrc").is_file()

    audio = MP3(str(mp3_path))
    tags = ID3(str(mp3_path))
    assert audio.tags.version == (2, 4, 0)
    assert audio.info.sample_rate == 48000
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
    assert any(k.startswith("COMM") for k in tags)
    assert any(k.startswith("APIC") for k in tags)
    assert not any(k.startswith("SYLT") for k in tags)
    assert "TXXX:REPLAYGAIN_TRACK_GAIN" in tags
    assert tags["TXXX:REPLAYGAIN_REFERENCE_LOUDNESS"].text[0] == "-18.00 LUFS"
    uslt_key = next(k for k in tags if k.startswith("USLT"))
    assert "第一行" in tags[uslt_key].text

    # Record canonical source loudness at -18.0 LUFS
    src_meta_before_bake = ws.load_track_meta(tid)
    assert src_meta_before_bake.loudness is not None
    assert src_meta_before_bake.loudness.reference_lufs == -18.0
    original_src_gain = src_meta_before_bake.loudness.track_gain_db

    # 2. Unchanged export skips
    assert export_track(ws, tid, "album-tree")["status"] == "skipped"

    # 3. Metadata-only edit triggers retag without re-encoding
    meta.comment = "Updated note"
    ws.save_track_meta(meta)
    assert export_track(ws, tid, "album-tree")["status"] == "retagged"

    # 3b. Switching replaygain -> none -> replaygain uses retag fast path (never re-encodes)
    rg_prof = ws.get_profile("album-tree")
    ws.upsert_profile(rg_prof.model_copy(update={"loudness": "none"}))
    res_none = export_track(ws, tid, "album-tree")
    assert res_none["status"] == "retagged"
    assert "TXXX:REPLAYGAIN_TRACK_GAIN" not in ID3(res_none["output"])
    ws.upsert_profile(rg_prof)
    res_back_rg = export_track(ws, tid, "album-tree")
    assert res_back_rg["status"] == "retagged"
    assert "TXXX:REPLAYGAIN_TRACK_GAIN" in ID3(res_back_rg["output"])

    # 4. Original format + ReplayGain copies audio untouched and preserves 48 kHz FLAC
    res_flac = export_track(ws, tid, "lossless-rg")
    assert res_flac["status"] == "exported"
    assert res_flac["reencoded"] is False
    ftags = FLAC(res_flac["output"])
    assert ftags.info.sample_rate == 48000
    assert ftags.tags["tracknumber"] == ["3"]
    assert ftags.tags["tracktotal"] == ["10"]
    assert ftags.tags["genre"] == ["Pop", "Acoustic"]
    assert ftags.tags["comment"] == ["Updated note"]
    assert "replaygain_track_gain" in ftags.tags
    assert "lyrics" in ftags.tags
    assert len(ftags.pictures) == 1

    # 5. Linear bake -14 LUFS hits target cleanly, writes NO ReplayGain tags, and does NOT pollute meta.loudness
    res_bake = export_track(ws, tid, "baked-linear-test")
    assert res_bake["status"] == "exported"
    assert res_bake["reencoded"] is True
    assert "bake_plan" in res_bake
    baked_path = Path(res_bake["output"])
    assert not baked_path.with_suffix(".lrc").exists()
    btags = ID3(str(baked_path))
    assert not any(k.startswith("USLT") for k in btags)
    assert "TXXX:REPLAYGAIN_TRACK_GAIN" not in btags
    measured = measure_loudness_ebur128(baked_path, ffmpeg_exe, target_lufs=-18.0)
    assert abs(measured.integrated_lufs - (-14.0)) <= 1.5

    # meta.loudness must remain the unmodified source loudness at -18.0 LUFS
    src_meta_after_bake = ws.load_track_meta(tid)
    assert src_meta_after_bake.loudness is not None
    assert src_meta_after_bake.loudness.reference_lufs == -18.0
    assert src_meta_after_bake.loudness.track_gain_db == original_src_gain

    # Retagging lossless-rg after bake must still write the true source gain (not 0.00 dB)
    meta.comment = "After bake note"
    ws.save_track_meta(meta)
    retag_flac = export_track(ws, tid, "lossless-rg")
    assert retag_flac["status"] == "retagged"
    retagged_gain = FLAC(retag_flac["output"]).tags["replaygain_track_gain"][0]
    assert retagged_gain == f"{original_src_gain:+.2f} dB"

    # 6. Loudnorm bake on 48 kHz original FLAC preserves 48 kHz (never leaks 192 kHz or forces 44.1 kHz)
    res_ln = export_track(ws, tid, "baked-loudnorm-flac")
    assert res_ln["status"] == "exported"
    assert res_ln["reencoded"] is True
    ln_flac = FLAC(res_ln["output"])
    assert ln_flac.info.sample_rate == 48000
    assert "replaygain_track_gain" not in (ln_flac.tags or {})


def test_no_ffmpeg_scan_export_and_retag(tmp_path, monkeypatch):
    music = tmp_path / "music"
    music.mkdir()
    original = music / "tone.flac"
    _gen_sine(resolve_ffmpeg(), original)
    before = original.read_bytes()
    monkeypatch.setenv("PATH", "")
    ws = Workspace(tmp_path / "ws", cache_db=LocalCacheDB(tmp_path / "db.sqlite3"))
    src = ws.add_source("test", music)
    scan_source(ws, src.id)
    (tid,) = ws.list_track_ids()
    result = export_track(ws, tid, "original-copy")
    assert Path(result["output"]).is_file()
    meta = ws.load_track_meta(tid)
    meta.album = "Edited"
    ws.save_track_meta(meta)
    assert export_track(ws, tid, "original-copy")["status"] == "retagged"
    with pytest.raises(RuntimeError, match="FFmpeg not found"):
        export_track(ws, tid, "portable-mp3")
    assert original.read_bytes() == before


def test_export_ruby_mode_template_and_uslt_lang(tmp_path: Path):
    ffmpeg_exe = resolve_ffmpeg()
    music = tmp_path / "music"
    music.mkdir()
    _gen_sine(ffmpeg_exe, music / "spring.mp3", volume="0.1", sample_rate=44100)

    ws = Workspace(tmp_path / "ws", cache_db=LocalCacheDB(db_path=tmp_path / "db.sqlite3"))
    src = ws.add_source("JP", music)
    scan_source(ws, src.id)
    (tid,) = ws.list_track_ids()

    ws.save_lyrics(
        tid,
        LyricsDocument(
            lang="ja",
            lines=[
                LyricLine(
                    start_ms=1000,
                    text="春の風",
                    ruby="{春|はる}の{風|かぜ}",
                    translations={"zh": "春风"},
                )
            ],
        ),
    )
    prof = ExportProfile(
        id="namida-ruby",
        name="Namida Ruby",
        format="original",
        loudness="none",
        lyrics_mode="both",
        lyrics_layout="same_ts",
        lyrics_include_translation=True,
        lyrics_translation_lang="zh",
        lyrics_ruby_mode="inline",
        lyrics_ruby_template="{base}（{reading}）",
    )
    ws.upsert_profile(prof)

    res1 = export_track(ws, tid, "namida-ruby")
    assert res1["status"] == "exported"
    mp3_path = Path(res1["output"])
    lrc_text = mp3_path.with_suffix(".lrc").read_text(encoding="utf-8")
    assert "春（はる）の風（かぜ）" in lrc_text
    assert "春风" in lrc_text

    tags = ID3(str(mp3_path))
    uslt_key = next(k for k in tags if k.startswith("USLT"))
    assert tags[uslt_key].lang == "jpn"
    assert "春（はる）の風（かぜ）" in tags[uslt_key].text

    # Switching ruby mode triggers retag-only fast path
    ws.upsert_profile(prof.model_copy(update={"lyrics_ruby_mode": "separate_line"}))
    res2 = export_track(ws, tid, "namida-ruby")
    assert res2["status"] == "retagged"
    lrc_sep = mp3_path.with_suffix(".lrc").read_text(encoding="utf-8").splitlines()
    assert lrc_sep == [
        "[00:01.000]春の風",
        "[00:01.000]はるのかぜ",
        "[00:01.000]春风",
    ]

    # Switching to TTML writes .ttml sidecar, cleans stale .lrc, and uses retag fast path
    ws.upsert_profile(prof.model_copy(update={"lyrics_format": "ttml", "lyrics_ruby_mode": "inline"}))
    res3 = export_track(ws, tid, "namida-ruby")
    assert res3["status"] == "retagged"
    ttml_path = mp3_path.with_suffix(".ttml")
    assert ttml_path.is_file()
    assert not mp3_path.with_suffix(".lrc").exists()
    ttml_text = ttml_path.read_text(encoding="utf-8")
    assert 'tts:ruby="text">はる</span>' in ttml_text
    assert 'ttm:role="x-translation" xml:lang="zh">春风</span>' in ttml_text

    # Switching to ELRC writes .lrc and cleans stale .ttml
    ws.upsert_profile(prof.model_copy(update={"lyrics_format": "elrc", "lyrics_ruby_mode": "inline"}))
    res4 = export_track(ws, tid, "namida-ruby")
    assert res4["status"] == "retagged"
    assert mp3_path.with_suffix(".lrc").is_file()
    assert not ttml_path.exists()


def test_mp3_read_metadata_skips_empty_comm_uslt_apic_frames(tmp_path: Path):
    ffmpeg_exe = resolve_ffmpeg()
    mp3_path = tmp_path / "multi_frames.mp3"
    _gen_sine(ffmpeg_exe, mp3_path, dur=1.0)

    tags = ID3()
    tags.add(COMM(encoding=3, lang="eng", desc="iTunPGAP", text=[""]))
    tags.add(COMM(encoding=3, lang="eng", desc="note", text=["Actual comment"]))
    tags.add(USLT(encoding=3, lang="eng", desc="empty", text="   "))
    tags.add(USLT(encoding=3, lang="jpn", desc="lyrics", text="[00:01.00]Hello"))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="empty", data=b""))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="real", data=b"\x89PNG\r\n\x1a\n1234"))
    tags.save(str(mp3_path), v2_version=4)

    raw = MP3FormatHandler().read_metadata(mp3_path)
    assert raw.comment == "Actual comment"
    assert raw.embedded_lyrics == "[00:01.00]Hello"
    assert raw.cover_bytes == b"\x89PNG\r\n\x1a\n1234"
