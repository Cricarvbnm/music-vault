"""Source-agnostic incremental export compiler."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from ..domain.models import ExportProfile, ExportRecord, ExportState, TrackMeta
from ..domain.utils import sanitize_filename, utc_now_iso
from .ffmpeg_tools import measure_loudness_ebur128, process_audio_to_local, resolve_ffmpeg, resolve_output_format
from .formats import get_handler_by_format
from .lyrics import compile_lrc

if TYPE_CHECKING:
    from ..storage.workspace import Workspace


def _hash_obj(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _audio_hash(meta: TrackMeta, profile: ExportProfile) -> str:
    return _hash_obj(
        {
            "fast_sha256": meta.source.fast_sha256,
            "src_fmt": meta.source.format,
            "format": profile.format,
            "loudness": profile.loudness,
            "target_lufs": profile.target_lufs if profile.loudness == "bake" else None,
            "true_peak_db": profile.true_peak_db if profile.loudness == "bake" else None,
            "lra_target": profile.lra_target if profile.loudness == "bake" else None,
            "sample_rate": profile.sample_rate if (profile.loudness == "bake" or profile.format != "passthrough") else None,
        }
    )


def _tag_hash(meta: TrackMeta, source_name: str, lyrics_text: str | None, profile: ExportProfile) -> str:
    return _hash_obj(
        {
            "title": meta.title,
            "artists": meta.artists,
            "composers": meta.composers,
            "album": meta.album,
            "album_artists": meta.album_artists,
            "track_number": meta.track_number,
            "track_total": meta.track_total,
            "disc_number": meta.disc_number,
            "disc_total": meta.disc_total,
            "year": meta.year,
            "genres": meta.genres,
            "comment": meta.comment,
            "cover_hash": meta.cover_hash,
            "lyrics_text": lyrics_text or "",
            "source_name": source_name,
            "include_composers_in_artists": profile.include_composers_in_artists,
            "loudness": profile.loudness,
            "target_lufs": profile.target_lufs,
            "lyrics_mode": profile.lyrics_mode,
            "lyrics_template": profile.lyrics_template,
            "lyrics_translation_lang": profile.lyrics_translation_lang,
            "path_template": profile.path_template,
            "output_dir": profile.output_dir,
        }
    )


def format_export_rel_path(meta: TrackMeta, source_name: str, profile: ExportProfile) -> str:
    """Format a safe relative export path using the profile's path_template."""
    out_fmt = resolve_output_format(meta.source.format, profile)
    artists_str = ", ".join(meta.artists) if meta.artists else "Unknown Artist"
    album_artist_str = (
        meta.album_artists[0] if meta.album_artists else (meta.artists[0] if meta.artists else "Unknown Artist")
    )
    album_str = meta.album.strip() or "Single"
    track_num_str = f"{meta.track_number:02d}" if meta.track_number is not None else ""
    ctx = {
        "source": source_name or "Default",
        "title": meta.title or "Untitled",
        "artists": artists_str,
        "artist": artists_str,
        "album_artist": album_artist_str,
        "album": album_str,
        "track_number": track_num_str,
        "year": meta.year or "",
    }
    raw = profile.path_template.format(**ctx)
    # Sanitize each path segment individually while keeping directory separators
    parts = [sanitize_filename(seg) for seg in raw.replace("\\", "/").split("/") if seg.strip()]
    if not parts:
        parts = [sanitize_filename(meta.title or "untitled")]
    parts[-1] = f"{parts[-1]}.{out_fmt}"
    return "/".join(parts)


def render_export_path(
    meta: TrackMeta,
    source_name: str,
    profile: ExportProfile,
    workspace_root: Path,
) -> Path:
    base_dir = Path(profile.output_dir) if profile.output_dir.strip() else (workspace_root / "exports" / profile.id)
    rel = format_export_rel_path(meta, source_name, profile)
    return base_dir / Path(*rel.split("/"))


def _sync_sidecar_lrc(audio_path: Path, lyrics_text: str | None, lyrics_mode: str) -> None:
    lrc_path = audio_path.with_suffix(".lrc")
    if lyrics_mode in ("sidecar", "both") and lyrics_text and lyrics_text.strip():
        lrc_path.write_text(lyrics_text, encoding="utf-8")
    elif lyrics_mode in ("embed", "none") and lrc_path.exists():
        lrc_path.unlink(missing_ok=True)


def export_track(
    workspace: "Workspace",
    track_id: str,
    profile_id: str,
    force: bool = False,
    state: ExportState | None = None,
    save_state: bool = True,
) -> dict[str, Any]:
    """Export a single track using the selected ExportProfile."""
    cfg = workspace.load_config()
    profile = workspace.get_profile(profile_id)
    meta = workspace.load_track_meta(track_id)
    src_path = workspace.resolve_source_file(meta)
    if src_path is None or not src_path.is_file():
        raise FileNotFoundError(f"Source audio missing for track {track_id}")

    source_obj = workspace.get_source(meta.source.source_id)
    source_name = source_obj.name if source_obj else meta.source.source_id

    doc = workspace.load_lyrics(track_id)
    lyrics_text = (
        compile_lrc(
            doc,
            template=profile.lyrics_template,
            trans_lang=profile.lyrics_translation_lang,
        )
        if doc.lines
        else None
    )
    cover_bytes = workspace.load_cover_bytes(meta.cover_hash)

    a_hash = _audio_hash(meta, profile)
    t_hash = _tag_hash(meta, source_name, lyrics_text, profile)
    target_path = render_export_path(meta, source_name, profile, workspace.root)
    out_fmt = resolve_output_format(meta.source.format, profile)
    handler = get_handler_by_format(out_fmt)

    if state is None:
        state = workspace.load_export_state()
    rec_key = ExportState.key(profile_id, track_id)
    prev = state.records.get(rec_key)
    prev_path = Path(prev.output_path) if prev else None

    if (
        not force
        and prev is not None
        and prev.audio_hash == a_hash
        and prev.tag_hash == t_hash
        and prev_path == target_path
        and target_path.is_file()
    ):
        return {"track_id": track_id, "status": "skipped", "output": str(target_path), "title": meta.title}

    target_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = resolve_ffmpeg(cfg.ffmpeg_path)

    # Retag-only fast path (never re-encodes audio)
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
                workspace.save_track_meta(meta)
            handler.write_metadata(tmp_audio, meta, lyrics_text, cover_bytes, loudness, profile)
            shutil.copy2(tmp_audio, target_path)

        if prev_path != target_path and prev_path.exists():
            prev_path.unlink(missing_ok=True)
            prev_lrc = prev_path.with_suffix(".lrc")
            if prev_lrc.exists():
                prev_lrc.unlink(missing_ok=True)
        _sync_sidecar_lrc(target_path, lyrics_text, profile.lyrics_mode)

        state.records[rec_key] = ExportRecord(
            profile_id=profile_id,
            track_id=track_id,
            output_path=str(target_path),
            audio_hash=a_hash,
            tag_hash=t_hash,
            exported_at=utc_now_iso(),
        )
        if save_state:
            workspace.save_export_state(state)
        return {"track_id": track_id, "status": "retagged", "output": str(target_path), "title": meta.title}

    # Full build path (single-pass & locally staged)
    with tempfile.TemporaryDirectory(prefix="mv_export_") as tmpdir:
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
            workspace.save_track_meta(meta)
        handler.write_metadata(tmp_out, meta, lyrics_text, cover_bytes, loudness, profile)
        shutil.copy2(tmp_out, target_path)

    if prev_path is not None and prev_path != target_path and prev_path.exists():
        prev_path.unlink(missing_ok=True)
        prev_lrc = prev_path.with_suffix(".lrc")
        if prev_lrc.exists():
            prev_lrc.unlink(missing_ok=True)
    _sync_sidecar_lrc(target_path, lyrics_text, profile.lyrics_mode)

    state.records[rec_key] = ExportRecord(
        profile_id=profile_id,
        track_id=track_id,
        output_path=str(target_path),
        audio_hash=a_hash,
        tag_hash=t_hash,
        exported_at=utc_now_iso(),
    )
    if save_state:
        workspace.save_export_state(state)
    return {
        "track_id": track_id,
        "status": "exported",
        "output": str(target_path),
        "title": meta.title,
        "loudness": loudness.model_dump() if loudness else None,
    }


def export_tracks(
    workspace: "Workspace",
    track_ids: list[str],
    profile_id: str,
    force: bool = False,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Export an arbitrary list of tracks using the selected ExportProfile."""
    state = workspace.load_export_state()
    summary: dict[str, Any] = {
        "profile_id": profile_id,
        "exported": 0,
        "retagged": 0,
        "skipped": 0,
        "errors": [],
    }
    total = len(track_ids)
    for idx, tid in enumerate(track_ids, start=1):
        if progress_cb:
            progress_cb(idx, total, tid)
        try:
            res = export_track(workspace, tid, profile_id=profile_id, force=force, state=state, save_state=False)
            summary[res["status"]] += 1
        except Exception as exc:
            summary["errors"].append({"track_id": tid, "error": str(exc)})
    workspace.save_export_state(state)
    return summary
