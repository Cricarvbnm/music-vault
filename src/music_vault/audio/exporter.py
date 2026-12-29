"""Incremental export compiler: source -> audio processing -> tag/lyrics embedding."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from ..core.library import MusicLibrary
from ..core.models import BuildRecord, BuildState, ExportProfile, TrackMeta
from ..core.utils import sanitize_filename, utc_now_iso
from .ffmpeg_tools import measure_loudness_ebur128, process_audio_to_local, resolve_ffmpeg
from .lyrics import compile_lrc
from .tagger import write_tags


def _hash_dict(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _audio_hash(meta: TrackMeta, profile: ExportProfile) -> str:
    return _hash_dict(
        {
            "source_fast_sha256": meta.source.fast_sha256,
            "source_format": meta.source.format,
            "format": profile.format,
            "loudness": profile.loudness,
            "target_lufs": profile.target_lufs if profile.loudness == "bake" else None,
            "true_peak_db": profile.true_peak_db if profile.loudness == "bake" else None,
            "lra_target": profile.lra_target if profile.loudness == "bake" else None,
            "sample_rate": profile.sample_rate if (profile.loudness == "bake" or profile.format == "mp3-v0") else None,
        }
    )


def _tag_hash(meta: TrackMeta, lyrics_text: str | None, profile: ExportProfile) -> str:
    return _hash_dict(
        {
            "title": meta.title,
            "artists": meta.artists,
            "composers": meta.composers,
            "album": meta.album,
            "album_artists": meta.album_artists,
            "year": meta.year,
            "cover_hash": meta.cover_hash,
            "lyrics_text": lyrics_text or "",
            "include_composers_in_artists": profile.include_composers_in_artists,
            "loudness_mode": profile.loudness,
            "target_lufs": profile.target_lufs,
            "write_sidecar_lrc": profile.write_sidecar_lrc,
            "lyrics_template": profile.lyrics_template,
            "filename_template": profile.filename_template,
            "collection": meta.collection,
        }
    )


def render_output_rel_path(meta: TrackMeta, profile: ExportProfile) -> str:
    out_fmt = meta.source.format if profile.format == "passthrough" else "mp3"
    artists_str = "、".join(meta.artists) if meta.artists else "Unknown"
    stem = profile.filename_template.format(
        title=meta.title,
        artists=artists_str,
        album=meta.album or meta.title,
        year=meta.year,
    )
    safe_stem = sanitize_filename(stem)
    return f"exports/{profile.id}/{meta.collection}/{safe_stem}.{out_fmt}"


def build_track(
    library: MusicLibrary,
    track_id: str,
    profile_id: str = "default",
    force: bool = False,
    save_state: bool = True,
    state: BuildState | None = None,
) -> dict[str, Any]:
    """Compile a single track into exports/<profile>/<collection>/."""
    config = library.load_config()
    if profile_id not in config.profiles:
        raise KeyError(f"Export profile not found: {profile_id}")
    profile = config.profiles[profile_id]
    meta = library.load_track_meta(track_id)
    src_path = library.resolve_source_path(meta.source)
    if not src_path.is_file():
        raise FileNotFoundError(f"Source audio missing for {track_id}: {src_path}")

    doc = library.load_lyrics(track_id)
    lyrics_text = compile_lrc(doc, template=profile.lyrics_template) if doc.lines else None
    cover_bytes = library.load_cover_bytes(meta.cover_hash)

    a_hash = _audio_hash(meta, profile)
    t_hash = _tag_hash(meta, lyrics_text, profile)
    target_rel = render_output_rel_path(meta, profile)
    target_path = library.root / target_rel
    out_fmt = meta.source.format if profile.format == "passthrough" else "mp3"

    if state is None:
        state = library.load_build_state()
    rec_key = BuildState.key(profile_id, track_id)
    prev = state.records.get(rec_key)
    prev_path = (library.root / prev.output_rel_path) if prev else None

    # Skip if nothing changed and output still exists
    if (
        not force
        and prev is not None
        and prev.audio_hash == a_hash
        and prev.tag_hash == t_hash
        and prev.output_rel_path == target_rel
        and target_path.is_file()
    ):
        return {
            "track_id": track_id,
            "status": "skipped",
            "output": str(target_path),
            "title": meta.title,
        }

    target_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = resolve_ffmpeg(config.ffmpeg_path)

    # Retag-only fast path (NEVER re-encodes audio)
    if (
        not force
        and prev is not None
        and prev.audio_hash == a_hash
        and prev_path is not None
        and prev_path.is_file()
    ):
        with tempfile.TemporaryDirectory(prefix="mv_retag_") as tmpdir:
            tmp_audio = Path(tmpdir) / f"track.{out_fmt}"
            shutil.copy2(prev_path, tmp_audio)
            loudness = meta.loudness
            if profile.loudness == "replaygain" and (
                loudness is None or loudness.reference_lufs != profile.target_lufs
            ):
                loudness = measure_loudness_ebur128(tmp_audio, ffmpeg_exe, target_lufs=profile.target_lufs)
                meta.loudness = loudness
                library.save_track_meta(meta)
            write_tags(tmp_audio, out_fmt, meta, lyrics_text, cover_bytes, loudness, profile)
            shutil.copy2(tmp_audio, target_path)

        if prev_path != target_path and prev_path.exists():
            prev_path.unlink(missing_ok=True)
            prev_lrc = prev_path.with_suffix(".lrc")
            if prev_lrc.exists():
                prev_lrc.unlink(missing_ok=True)
        _sync_sidecar_lrc(target_path, lyrics_text, profile.write_sidecar_lrc)

        state.records[rec_key] = BuildRecord(
            profile_id=profile_id,
            track_id=track_id,
            output_rel_path=target_rel,
            audio_hash=a_hash,
            tag_hash=t_hash,
            built_at=utc_now_iso(),
        )
        if save_state:
            library.save_build_state(state)
        return {
            "track_id": track_id,
            "status": "retagged",
            "output": str(target_path),
            "title": meta.title,
        }

    # Full build path (still single-pass & staged locally)
    with tempfile.TemporaryDirectory(prefix="mv_build_") as tmpdir:
        tmp_out = Path(tmpdir) / f"out.{out_fmt}"
        _, loudness = process_audio_to_local(
            src_path=src_path,
            dst_local=tmp_out,
            src_fmt=meta.source.format,
            profile=profile,
            ffmpeg_exe=ffmpeg_exe,
        )
        if loudness is not None:
            meta.loudness = loudness
            library.save_track_meta(meta)
        write_tags(tmp_out, out_fmt, meta, lyrics_text, cover_bytes, loudness, profile)
        shutil.copy2(tmp_out, target_path)

    # Clean up stale previous file if renamed or moved between collections
    if prev_path is not None and prev_path != target_path and prev_path.exists():
        prev_path.unlink(missing_ok=True)
        prev_lrc = prev_path.with_suffix(".lrc")
        if prev_lrc.exists():
            prev_lrc.unlink(missing_ok=True)

    _sync_sidecar_lrc(target_path, lyrics_text, profile.write_sidecar_lrc)

    state.records[rec_key] = BuildRecord(
        profile_id=profile_id,
        track_id=track_id,
        output_rel_path=target_rel,
        audio_hash=a_hash,
        tag_hash=t_hash,
        built_at=utc_now_iso(),
    )
    if save_state:
        library.save_build_state(state)
    return {
        "track_id": track_id,
        "status": "built",
        "output": str(target_path),
        "title": meta.title,
        "loudness": loudness.model_dump() if loudness else None,
    }


def _sync_sidecar_lrc(audio_path: Path, lyrics_text: str | None, write_sidecar: bool) -> None:
    lrc_path = audio_path.with_suffix(".lrc")
    if write_sidecar and lyrics_text and lyrics_text.strip():
        lrc_path.write_text(lyrics_text, encoding="utf-8")
    elif not write_sidecar and lrc_path.exists():
        lrc_path.unlink(missing_ok=True)


def build_all(
    library: MusicLibrary,
    profile_id: str = "default",
    collection: str | None = None,
    force: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Build all matching tracks in the library incrementally."""
    state = library.load_build_state()
    track_ids = library.list_track_ids()
    selected: list[str] = []
    for tid in track_ids:
        if collection and collection != "all":
            try:
                if library.load_track_meta(tid).collection != collection:
                    continue
            except Exception:
                continue
        selected.append(tid)

    summary: dict[str, Any] = {
        "profile_id": profile_id,
        "built": 0,
        "retagged": 0,
        "skipped": 0,
        "errors": [],
    }
    total = len(selected)
    for idx, tid in enumerate(selected, start=1):
        if progress_cb:
            progress_cb(idx, total, tid)
        try:
            res = build_track(library, tid, profile_id=profile_id, force=force, save_state=False, state=state)
            summary[res["status"]] += 1
        except Exception as exc:
            summary["errors"].append({"track_id": tid, "error": str(exc)})

    library.save_build_state(state)
    return summary
