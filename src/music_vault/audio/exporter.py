"""Source-agnostic incremental export compiler."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..domain.models import ExportProfile, ExportRecord, ExportState, LoudnessInfo, TrackMeta
from ..domain.utils import sanitize_filename, utc_now_iso
from .ffmpeg_tools import (
    AudioProcessResult,
    measure_loudness_ebur128,
    process_audio_to_local,
    resolve_ffmpeg,
    resolve_output_format,
)
from .formats import AudioFormatHandler, get_handler_by_format
from .loudness import REPLAYGAIN_STANDARD_LUFS, retarget_loudness_info
from .lyrics import compile_lyrics

if TYPE_CHECKING:
    from ..storage.workspace import Workspace


def _hash_obj(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _audio_hash(meta: TrackMeta, profile: ExportProfile) -> str:
    is_bake = profile.loudness == "bake"
    return _hash_obj(
        {
            "fast_sha256": meta.source.fast_sha256,
            "src_fmt": meta.source.format,
            "src_sample_rate": meta.source.sample_rate,
            "format": profile.format,
            "audio_loudness_mode": "bake" if is_bake else "unmodified",
            "bake_mode": profile.bake_mode if is_bake else None,
            "target_lufs": profile.target_lufs if is_bake else None,
            "true_peak_db": profile.true_peak_db if is_bake else None,
            "lra_target": profile.lra_target if (is_bake and profile.bake_mode == "loudnorm") else None,
            "sample_rate": profile.sample_rate if (is_bake or profile.format != "original") else None,
        }
    )


def _tag_hash(
    meta: TrackMeta,
    source_name: str,
    lyrics_text: str | None,
    profile: ExportProfile,
    lyrics_lang: str = "",
) -> str:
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
            "lyrics_lang": lyrics_lang,
            "source_name": source_name,
            "include_composers_in_artists": profile.include_composers_in_artists,
            "loudness": profile.loudness,
            "target_lufs": profile.target_lufs if profile.loudness == "replaygain" else None,
            "lyrics_mode": profile.lyrics_mode,
            "lyrics_format": profile.lyrics_format,
            "lyrics_layout": profile.lyrics_layout,
            "lyrics_include_translation": profile.lyrics_include_translation,
            "lyrics_translation_lang": profile.lyrics_translation_lang,
            "lyrics_ruby_mode": profile.lyrics_ruby_mode,
            "lyrics_ruby_template": profile.lyrics_ruby_template,
            "path_template": profile.path_template,
            "output_dir": profile.output_dir,
        }
    )


def format_export_rel_path(meta: TrackMeta, source_name: str, profile: ExportProfile) -> str:
    """Format a safe relative export path using the profile's path_template."""
    out_fmt = resolve_output_format(meta.source.format, profile)
    artists_str = ", ".join(meta.artists) if meta.artists else "Unknown Artist"
    album_artist_str = (
        meta.album_artists[0]
        if meta.album_artists
        else (meta.artists[0] if meta.artists else "Unknown Artist")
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
    base_dir = (
        Path(profile.output_dir) if profile.output_dir.strip() else (workspace_root / "exports" / profile.id)
    )
    rel = format_export_rel_path(meta, source_name, profile)
    return base_dir / Path(*rel.split("/"))


def _sync_sidecar_lyrics(
    audio_path: Path, lyrics_text: str | None, lyrics_mode: str, lyrics_format: str
) -> None:
    lrc_path = audio_path.with_suffix(".lrc")
    ttml_path = audio_path.with_suffix(".ttml")
    target_path = ttml_path if lyrics_format == "ttml" else lrc_path
    stale_path = lrc_path if lyrics_format == "ttml" else ttml_path
    if lyrics_mode in ("sidecar", "both") and lyrics_text and lyrics_text.strip():
        target_path.write_text(lyrics_text, encoding="utf-8")
        if stale_path.exists():
            stale_path.unlink(missing_ok=True)
    elif lyrics_mode in ("embed", "none"):
        for p in (lrc_path, ttml_path):
            if p.exists():
                p.unlink(missing_ok=True)


def _cleanup_sidecars(audio_path: Path) -> None:
    for ext in (".lrc", ".ttml"):
        sidecar = audio_path.with_suffix(ext)
        if sidecar.exists():
            sidecar.unlink(missing_ok=True)


def _ensure_retag_loudness(
    workspace: Workspace,
    meta: TrackMeta,
    src_path: Path,
    profile: ExportProfile,
    ffmpeg_path: str | None,
) -> LoudnessInfo | None:
    if profile.loudness != "replaygain":
        return None
    if meta.loudness is None or meta.loudness.reference_lufs != REPLAYGAIN_STANDARD_LUFS:
        meta.loudness = measure_loudness_ebur128(
            src_path,
            resolve_ffmpeg(ffmpeg_path),
            target_lufs=REPLAYGAIN_STANDARD_LUFS,
        )
        workspace.save_track_meta(meta)
    return retarget_loudness_info(meta.loudness, profile.target_lufs)


def _finalize_export_output(
    workspace: Workspace,
    state: ExportState,
    *,
    profile: ExportProfile,
    track_id: str,
    target_path: Path,
    prev_path: Path | None,
    audio_hash: str,
    tag_hash: str,
    lyrics_text: str | None,
    save_state: bool,
) -> None:
    if prev_path is not None and prev_path != target_path and prev_path.exists():
        prev_path.unlink(missing_ok=True)
        _cleanup_sidecars(prev_path)
    _sync_sidecar_lyrics(target_path, lyrics_text, profile.lyrics_mode, profile.lyrics_format)

    rec_key = ExportState.key(profile.id, track_id)
    state.records[rec_key] = ExportRecord(
        profile_id=profile.id,
        track_id=track_id,
        output_path=str(target_path),
        audio_hash=audio_hash,
        tag_hash=tag_hash,
        exported_at=utc_now_iso(),
    )
    if save_state:
        workspace.save_export_state(state)


def _run_retag_fast_path(
    workspace: Workspace,
    *,
    handler: AudioFormatHandler,
    out_fmt: str,
    prev_path: Path,
    target_path: Path,
    src_path: Path,
    meta: TrackMeta,
    lyrics_text: str | None,
    lyrics_lang: str,
    cover_bytes: bytes | None,
    profile: ExportProfile,
    ffmpeg_path: str | None,
) -> None:
    with tempfile.TemporaryDirectory(prefix="mv_retag_") as tmpdir:
        tmp_audio = Path(tmpdir) / f"track.{out_fmt}"
        shutil.copy2(prev_path, tmp_audio)
        tag_loudness = _ensure_retag_loudness(workspace, meta, src_path, profile, ffmpeg_path)
        handler.write_metadata(
            tmp_audio, meta, lyrics_text, cover_bytes, tag_loudness, profile, lyrics_lang=lyrics_lang
        )
        shutil.copy2(tmp_audio, target_path)


def _run_full_build_path(
    workspace: Workspace,
    *,
    handler: AudioFormatHandler,
    out_fmt: str,
    src_path: Path,
    target_path: Path,
    meta: TrackMeta,
    lyrics_text: str | None,
    lyrics_lang: str,
    cover_bytes: bytes | None,
    profile: ExportProfile,
    ffmpeg_path: str | None,
) -> AudioProcessResult:
    with tempfile.TemporaryDirectory(prefix="mv_export_") as tmpdir:
        tmp_out = Path(tmpdir) / f"out.{out_fmt}"
        proc_res = process_audio_to_local(
            src_path=src_path,
            dst_local=tmp_out,
            src_fmt=meta.source.format,
            profile=profile,
            ffmpeg_path=ffmpeg_path,
            cached_source_loudness=meta.loudness,
            src_sample_rate=meta.source.sample_rate,
        )
        if proc_res.source_loudness is not None and (
            meta.loudness is None or meta.loudness.reference_lufs != REPLAYGAIN_STANDARD_LUFS
        ):
            meta.loudness = proc_res.source_loudness
            workspace.save_track_meta(meta)
        handler.write_metadata(
            tmp_out,
            meta,
            lyrics_text,
            cover_bytes,
            proc_res.export_loudness,
            profile,
            lyrics_lang=lyrics_lang,
        )
        shutil.copy2(tmp_out, target_path)
    return proc_res


def export_track(
    workspace: Workspace,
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
        compile_lyrics(
            doc,
            fmt=profile.lyrics_format,
            layout=profile.lyrics_layout,
            include_translation=profile.lyrics_include_translation,
            trans_lang=profile.lyrics_translation_lang,
            ruby_mode=profile.lyrics_ruby_mode,
            ruby_template=profile.lyrics_ruby_template,
            duration_ms=meta.source.duration_ms,
        )
        if doc.lines
        else None
    )
    cover_bytes = workspace.load_cover_bytes(meta.cover_hash)

    a_hash = _audio_hash(meta, profile)
    t_hash = _tag_hash(meta, source_name, lyrics_text, profile, lyrics_lang=doc.lang)
    target_path = render_export_path(meta, source_name, profile, workspace.root)
    out_fmt = resolve_output_format(meta.source.format, profile)
    handler = get_handler_by_format(out_fmt)

    if state is None:
        state = workspace.load_export_state()
    prev = state.records.get(ExportState.key(profile_id, track_id))
    prev_path = Path(prev.output_path) if prev else None
    audio_unchanged = not force and prev is not None and prev.audio_hash == a_hash

    if (
        audio_unchanged
        and prev is not None
        and prev.tag_hash == t_hash
        and prev_path == target_path
        and target_path.is_file()
    ):
        return {"track_id": track_id, "status": "skipped", "output": str(target_path), "title": meta.title}

    target_path.parent.mkdir(parents=True, exist_ok=True)

    # Retag-only fast path (never re-encodes audio)
    if audio_unchanged and prev_path is not None and prev_path.is_file():
        _run_retag_fast_path(
            workspace,
            handler=handler,
            out_fmt=out_fmt,
            prev_path=prev_path,
            target_path=target_path,
            src_path=src_path,
            meta=meta,
            lyrics_text=lyrics_text,
            lyrics_lang=doc.lang,
            cover_bytes=cover_bytes,
            profile=profile,
            ffmpeg_path=cfg.ffmpeg_path,
        )
        _finalize_export_output(
            workspace,
            state,
            profile=profile,
            track_id=track_id,
            target_path=target_path,
            prev_path=prev_path,
            audio_hash=a_hash,
            tag_hash=t_hash,
            lyrics_text=lyrics_text,
            save_state=save_state,
        )
        return {"track_id": track_id, "status": "retagged", "output": str(target_path), "title": meta.title}

    # Full build path (single-pass & locally staged)
    proc_res = _run_full_build_path(
        workspace,
        handler=handler,
        out_fmt=out_fmt,
        src_path=src_path,
        target_path=target_path,
        meta=meta,
        lyrics_text=lyrics_text,
        lyrics_lang=doc.lang,
        cover_bytes=cover_bytes,
        profile=profile,
        ffmpeg_path=cfg.ffmpeg_path,
    )
    _finalize_export_output(
        workspace,
        state,
        profile=profile,
        track_id=track_id,
        target_path=target_path,
        prev_path=prev_path,
        audio_hash=a_hash,
        tag_hash=t_hash,
        lyrics_text=lyrics_text,
        save_state=save_state,
    )
    result: dict[str, Any] = {
        "track_id": track_id,
        "status": "exported",
        "output": str(target_path),
        "title": meta.title,
        "reencoded": proc_res.reencoded,
        "loudness": proc_res.export_loudness.model_dump() if proc_res.export_loudness else None,
    }
    if proc_res.bake_plan is not None:
        result["bake_plan"] = proc_res.bake_plan.to_dict()
    return result


def export_tracks(
    workspace: Workspace,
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
        "items": [],
    }
    total = len(track_ids)
    for idx, tid in enumerate(track_ids, start=1):
        if progress_cb:
            progress_cb(idx, total, tid)
        try:
            res = export_track(
                workspace, tid, profile_id=profile_id, force=force, state=state, save_state=False
            )
            summary[res["status"]] += 1
            summary["items"].append(res)
        except Exception as exc:
            summary["errors"].append({"track_id": tid, "error": str(exc)})
    workspace.save_export_state(state)
    return summary
