"""Read-only directory source scanner with content-fingerprint relinking and missing protection."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

from ..audio.formats import get_handler_by_ext, supported_extensions
from ..audio.lyrics import parse_lrc, read_text_with_fallback
from ..domain.models import ScanResult, TrackMeta, TrackSourceRef
from ..domain.utils import generate_id, split_multi_value, utc_now_iso
from .fs_utils import compute_fast_sha256
from .workspace import Workspace

_LOCKS_GUARD = threading.Lock()
_WORKSPACE_LOCKS: dict[str, threading.Lock] = {}


def _get_workspace_lock(workspace: Workspace) -> threading.Lock:
    key = workspace.workspace_key
    with _LOCKS_GUARD:
        lock = _WORKSPACE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _WORKSPACE_LOCKS[key] = lock
        return lock


def _meta_richness(meta: TrackMeta, has_lyrics: bool) -> tuple:
    non_empty = sum(
        1
        for val in (
            meta.artists,
            meta.composers,
            meta.album,
            meta.album_artists,
            meta.track_number,
            meta.track_total,
            meta.disc_number,
            meta.disc_total,
            meta.year,
            meta.genres,
            meta.comment,
        )
        if val
    )
    return (
        not meta.source.missing,
        has_lyrics,
        bool(meta.cover_hash),
        bool(meta.loudness),
        non_empty,
        meta.updated_at or "",
    )


def _merge_missing_into_canonical(
    workspace: Workspace,
    canonical: TrackMeta,
    canonical_has_lyrics: bool,
    dup: TrackMeta,
) -> bool:
    """Copy any non-empty fields/cover/loudness/lyrics from dup if canonical lacks them."""
    changed = False
    for field in (
        "artists",
        "composers",
        "album",
        "album_artists",
        "track_number",
        "track_total",
        "disc_number",
        "disc_total",
        "year",
        "genres",
        "comment",
        "cover_hash",
        "loudness",
    ):
        cur_val = getattr(canonical, field)
        dup_val = getattr(dup, field)
        if not cur_val and dup_val:
            setattr(canonical, field, dup_val)
            changed = True
    if not canonical_has_lyrics:
        try:
            dup_lyr = workspace.load_lyrics(dup.track_id)
        except Exception:
            dup_lyr = None
        if dup_lyr is not None and dup_lyr.lines:
            workspace.save_lyrics(canonical.track_id, dup_lyr, update_cache=False)
            canonical_has_lyrics = True
            changed = True
    if changed:
        workspace.save_track_meta(canonical, update_cache=False)
    return canonical_has_lyrics


def _dedupe_source_rel_paths(
    workspace: Workspace,
    source_id: str,
    tracks: list[TrackMeta],
) -> tuple[dict[str, TrackMeta], set[str]]:
    """Collapse duplicate records sharing the exact same (source_id, rel_path)."""
    groups: dict[str, list[TrackMeta]] = {}
    for meta in tracks:
        if meta.source.source_id == source_id:
            groups.setdefault(meta.source.rel_path, []).append(meta)

    by_rel: dict[str, TrackMeta] = {}
    removed_ids: set[str] = set()
    for rel_path, group in groups.items():
        if len(group) == 1:
            by_rel[rel_path] = group[0]
            continue

        scored: list[tuple[tuple, bool, TrackMeta]] = []
        for meta in group:
            has_lyr = False
            try:
                has_lyr = bool(workspace.load_lyrics(meta.track_id).lines)
            except Exception:
                has_lyr = False
            scored.append((_meta_richness(meta, has_lyr), has_lyr, meta))
        scored.sort(key=lambda item: item[0], reverse=True)

        _, canonical_has_lyr, canonical = scored[0]
        for _, _dup_has_lyr, dup in scored[1:]:
            canonical_has_lyr = _merge_missing_into_canonical(
                workspace, canonical, canonical_has_lyr, dup
            )
            workspace.delete_track_record(dup.track_id)
            removed_ids.add(dup.track_id)
        by_rel[rel_path] = canonical

    return by_rel, removed_ids


def _parse_filename_fallback(stem: str) -> tuple[str, list[str]]:
    clean = stem.strip()
    if " - " in clean:
        title_part, artist_part = clean.rsplit(" - ", 1)
        return title_part.strip() or clean, split_multi_value(artist_part)
    return clean, []


def scan_source(
    workspace: Workspace,
    source_id: str,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> ScanResult:
    """Scan a single DirectorySource read-only and reconcile with workspace tracks."""
    with _get_workspace_lock(workspace):
        return _scan_source_locked(workspace, source_id, progress_cb=progress_cb)


def _scan_source_locked(
    workspace: Workspace,
    source_id: str,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> ScanResult:
    source = workspace.get_source(source_id)
    if source is None:
        raise KeyError(f"Directory source not found: {source_id}")

    root = Path(source.path)
    result = ScanResult(source_id=source.id, source_name=source.name)
    if not root.is_dir():
        result.errors.append({"file": str(root), "error": "Directory does not exist or is unreachable"})
        return result

    exts = supported_extensions()
    iterator = root.rglob("*") if source.recursive else root.iterdir()
    files = sorted(f for f in iterator if f.is_file() and f.suffix.lower() in exts)

    # Index existing workspace records and collapse any exact (source_id, rel_path) duplicates
    all_tracks: list[TrackMeta] = []
    for tid in workspace.list_track_ids():
        try:
            all_tracks.append(workspace.load_track_meta(tid))
        except Exception:
            continue

    by_rel_in_source, removed_ids = _dedupe_source_rel_paths(workspace, source.id, all_tracks)
    by_sha: dict[str, list[TrackMeta]] = {}
    for meta in all_tracks:
        if meta.track_id in removed_ids:
            continue
        by_sha.setdefault(meta.source.fast_sha256, []).append(meta)

    matched_track_ids: set[str] = set()
    total = len(files)

    for idx, f in enumerate(files, start=1):
        rel_path = f.relative_to(root).as_posix()
        if progress_cb:
            progress_cb(idx, total, rel_path)
        try:
            fast_sha = compute_fast_sha256(f)
            existing = by_rel_in_source.get(rel_path)

            if existing is not None and existing.source.fast_sha256 == fast_sha:
                matched_track_ids.add(existing.track_id)
                if existing.source.missing:
                    existing.source.missing = False
                    workspace.save_track_meta(existing, update_cache=False)
                    result.relinked += 1
                else:
                    result.unchanged += 1
                continue

            # Relink renamed/moved file by content fingerprint without overwriting user edits
            relink_target: TrackMeta | None = None
            for cand in by_sha.get(fast_sha, []):
                if cand.track_id in matched_track_ids:
                    continue
                if cand.source.source_id == source.id or cand.source.missing:
                    relink_target = cand
                    break

            if relink_target is not None:
                relink_target.source.source_id = source.id
                relink_target.source.rel_path = rel_path
                relink_target.source.size_bytes = f.stat().st_size
                relink_target.source.missing = False
                workspace.save_track_meta(relink_target, update_cache=False)
                matched_track_ids.add(relink_target.track_id)
                result.relinked += 1
                continue

            # Brand-new track
            handler = get_handler_by_ext(f.suffix.lower())
            if handler is None:
                continue
            raw = handler.read_metadata(f)
            fallback_title, fallback_artists = _parse_filename_fallback(f.stem)
            cover_hash = workspace.store_cover(raw.cover_bytes) if raw.cover_bytes else None

            track_id = generate_id("trk")
            meta = TrackMeta(
                track_id=track_id,
                title=raw.title or fallback_title,
                artists=raw.artists or fallback_artists,
                composers=raw.composers,
                album=raw.album,
                album_artists=raw.album_artists,
                track_number=raw.track_number,
                track_total=raw.track_total,
                disc_number=raw.disc_number,
                disc_total=raw.disc_total,
                year=raw.year,
                genres=raw.genres,
                comment=raw.comment,
                cover_hash=cover_hash,
                source=TrackSourceRef(
                    source_id=source.id,
                    rel_path=rel_path,
                    format=handler.format_name,
                    size_bytes=f.stat().st_size,
                    fast_sha256=fast_sha,
                    duration_ms=raw.duration_ms,
                    bitrate=raw.bitrate,
                    sample_rate=raw.sample_rate,
                    missing=False,
                ),
            )
            workspace.save_track_meta(meta, update_cache=False)
            by_sha.setdefault(fast_sha, []).append(meta)
            matched_track_ids.add(track_id)
            result.added += 1

            # Import sibling .lrc first, else embedded lyrics if present
            sibling_lrc = f.with_suffix(".lrc")
            if sibling_lrc.is_file():
                doc = parse_lrc(read_text_with_fallback(sibling_lrc), origin=f"lrc:{sibling_lrc.name}")
                if doc.lines:
                    workspace.save_lyrics(track_id, doc, update_cache=False)
                    result.lyrics_imported += 1
            elif raw.embedded_lyrics and raw.embedded_lyrics.strip():
                doc = parse_lrc(raw.embedded_lyrics, origin="embedded")
                if doc.lines:
                    workspace.save_lyrics(track_id, doc, update_cache=False)
                    result.lyrics_imported += 1
        except Exception as exc:
            result.errors.append({"file": str(f), "error": str(exc)})

    # Mark missing files in this source WITHOUT deleting metadata or lyrics
    for rel, meta in by_rel_in_source.items():
        if meta.track_id not in matched_track_ids:
            if not meta.source.missing:
                meta.source.missing = True
                workspace.save_track_meta(meta, update_cache=False)
            result.missing += 1

    source.last_scanned_at = utc_now_iso()
    workspace.update_source(source)
    workspace.ensure_cache().sync_workspace(workspace)
    return result


def scan_all_sources(
    workspace: Workspace,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> list[ScanResult]:
    results: list[ScanResult] = []
    for src in workspace.load_config().sources:
        if not src.enabled:
            continue
        results.append(scan_source(workspace, src.id, progress_cb=progress_cb))
    return results
