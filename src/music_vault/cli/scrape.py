"""CLI commands for online metadata, lyrics, and safe batch scraping."""

from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
from typing import Any

from ..domain.utils import generate_id, utc_now_iso
from ..sources.matcher import (
    apply_batch_proposals,
    apply_metadata_fields,
    compute_metadata_diff,
    download_cover_bytes,
    fetch_lyrics_document,
    fetch_metadata_detail,
    merge_lyrics_translations_into_doc,
    prepare_batch_proposals,
    search_lyrics_for_track,
    search_metadata_for_track,
    select_metadata_diff_fields,
)
from ..sources.models import LyricsCandidate, MetadataCandidate, SourceExecutionTrace
from ..sources.runner import SourceRunner
from ..storage.fs_utils import atomic_write_text
from ..storage.workspace import Workspace
from .common import (
    BATCH_VIEW_CHOICES,
    SCRAPE_FIELDS_SET,
    CliError,
    compact_trace,
    effective_proxy,
    load_track_or_404,
    open_registry,
    open_workspace,
    resolve_track_ids,
)

_MAX_SCRAPE_CACHE_ENTRIES = 20


def _scrape_cache_path(ws: Workspace) -> Path:
    return ws.ensure_cache().db_path.parent / "cli_scrape_cache.json"


def _save_scrape_cache(
    ws: Workspace,
    kind: str,
    track_id: str,
    candidates: list[MetadataCandidate] | list[LyricsCandidate],
) -> str:
    cache_path = _scrape_cache_path(ws)
    entries: list[dict[str, Any]] = []
    if cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("entries"), list):
                entries = [e for e in loaded["entries"] if isinstance(e, dict)]
        except Exception:
            entries = []
    search_id = generate_id("srch", 8)
    entries.append(
        {
            "search_id": search_id,
            "kind": kind,
            "track_id": track_id,
            "created_at": utc_now_iso(),
            "candidates": [c.model_dump() for c in candidates],
        }
    )
    entries = entries[-_MAX_SCRAPE_CACHE_ENTRIES:]
    atomic_write_text(cache_path, json.dumps({"entries": entries}, ensure_ascii=False, indent=2) + "\n")
    return search_id


def _load_scrape_cache_entry(
    ws: Workspace,
    search_id: str,
    kind: str,
    track_id: str,
) -> list[Any]:
    cache_path = _scrape_cache_path(ws)
    if not cache_path.is_file():
        raise CliError("NOT_FOUND", f"Scrape search_id not found: {search_id}", exit_code=3)
    try:
        loaded = json.loads(cache_path.read_text(encoding="utf-8"))
        entries = loaded.get("entries") if isinstance(loaded, dict) else None
    except Exception as exc:
        raise CliError("NOT_FOUND", f"Scrape cache unreadable: {exc}", exit_code=3) from exc
    if not isinstance(entries, list):
        raise CliError("NOT_FOUND", f"Scrape search_id not found: {search_id}", exit_code=3)
    model_cls = MetadataCandidate if kind == "metadata" else LyricsCandidate
    for entry in reversed(entries):
        if not isinstance(entry, dict):
            continue
        if (
            entry.get("search_id") == search_id
            and entry.get("kind") == kind
            and entry.get("track_id") == track_id
        ):
            raw_cands = entry.get("candidates")
            if not isinstance(raw_cands, list):
                raise CliError(
                    "NOT_FOUND", f"Cached candidates missing for search_id: {search_id}", exit_code=3
                )
            return [model_cls.model_validate(item) for item in raw_cands]
    raise CliError(
        "NOT_FOUND", f"Scrape search_id not found for {kind} on {track_id}: {search_id}", exit_code=3
    )


def _extract_lyrics_preview(extra: dict[str, Any], max_lines: int = 3, max_chars: int = 240) -> str:
    raw = ""
    for key in ("syncedLyrics", "lrc", "plainLyrics", "plain"):
        val = extra.get(key)
        if isinstance(val, str) and val.strip():
            raw = val
            break
    if not raw:
        return ""
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()][:max_lines]
    preview = "\n".join(lines)
    if len(preview) > max_chars:
        preview = preview[:max_chars].rstrip() + "..."
    return preview


def _parse_fields_arg(raw: str | None) -> set[str] | None:
    if raw is None:
        return None
    fields = {part.strip() for part in raw.split(",") if part.strip()}
    if not fields:
        raise CliError("VALIDATION_ERROR", "--fields cannot be empty.", exit_code=2)
    unknown = sorted(fields - SCRAPE_FIELDS_SET)
    if unknown:
        raise CliError("VALIDATION_ERROR", f"Unknown fields in --fields: {', '.join(unknown)}", exit_code=2)
    return fields


def _cmd_scrape_metadata(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    meta = load_track_or_404(ws, args.track_id)
    registry = open_registry(args)
    proxy = effective_proxy(args)
    requested_fields = _parse_fields_arg(args.fields)

    traces: list[SourceExecutionTrace] = []
    if args.apply and args.search_id:
        cands = _load_scrape_cache_entry(ws, args.search_id, "metadata", meta.track_id)
        if args.pick < 1 or args.pick > len(cands):
            raise CliError(
                "NOT_FOUND", f"Candidate index {args.pick} out of range (found {len(cands)}).", exit_code=3
            )
        with SourceRunner(proxy_url=proxy) as runner:
            chosen, detail_trace = fetch_metadata_detail(registry, runner, cands[args.pick - 1])
            if detail_trace is not None:
                traces.append(detail_trace)
    else:
        with SourceRunner(proxy_url=proxy) as runner:
            cands, traces = search_metadata_for_track(
                registry,
                runner,
                meta,
                title=args.title,
                artist=args.artist,
                album=args.album or "",
                source_ids=args.source,
            )
            if not args.apply:
                search_id = _save_scrape_cache(ws, "metadata", meta.track_id, cands)
                shown = cands[: max(0, args.limit)]
                out_cands: list[dict[str, Any]] = []
                for i, c in enumerate(shown, start=1):
                    dumped = c.model_dump()
                    diffs = compute_metadata_diff(meta, c)
                    if not args.verbose:
                        dumped.pop("extra", None)
                        diff_list = [dataclasses.asdict(d) for d in diffs if d.is_different]
                    else:
                        diff_list = [dataclasses.asdict(d) for d in diffs]
                    out_cands.append({"index": i, **dumped, "diff": diff_list})
                return {
                    "track_id": meta.track_id,
                    "search_id": search_id,
                    "applied": False,
                    "candidates": out_cands,
                    "traces": [compact_trace(t) for t in traces],
                }

            if args.pick < 1 or args.pick > len(cands):
                raise CliError(
                    "NOT_FOUND",
                    f"Candidate index {args.pick} out of range (found {len(cands)}).",
                    exit_code=3,
                )
            chosen, detail_trace = fetch_metadata_detail(registry, runner, cands[args.pick - 1])
            if detail_trace is not None:
                traces.append(detail_trace)

    diffs = compute_metadata_diff(meta, chosen)
    selected = select_metadata_diff_fields(diffs, fields=requested_fields, overwrite=bool(args.overwrite))
    cover_bytes: bytes | None = None
    if "cover" in selected and chosen.cover_url:
        cover_bytes = download_cover_bytes(chosen.cover_url, headers=chosen.cover_headers, proxy_url=proxy)
    updated = apply_metadata_fields(ws, meta, chosen, selected, cover_bytes=cover_bytes)
    result: dict[str, Any] = {
        "track_id": meta.track_id,
        "applied": True,
        "picked": args.pick,
        "applied_fields": sorted(selected),
        "meta": updated.model_dump(),
        "traces": [compact_trace(t) for t in traces],
    }
    if args.search_id:
        result["search_id"] = args.search_id
    return result


def _cmd_scrape_lyrics(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    meta = load_track_or_404(ws, args.track_id)
    registry = open_registry(args)
    proxy = effective_proxy(args)

    traces: list[SourceExecutionTrace] = []
    if args.apply and args.search_id:
        cands = _load_scrape_cache_entry(ws, args.search_id, "lyrics", meta.track_id)
        if args.pick < 1 or args.pick > len(cands):
            raise CliError(
                "NOT_FOUND",
                f"Lyrics candidate index {args.pick} out of range (found {len(cands)}).",
                exit_code=3,
            )
        with SourceRunner(proxy_url=proxy) as runner:
            incoming, ltrace = fetch_lyrics_document(registry, runner, cands[args.pick - 1])
            traces.append(ltrace)
    else:
        with SourceRunner(proxy_url=proxy) as runner:
            cands, traces = search_lyrics_for_track(
                registry,
                runner,
                meta,
                title=args.title,
                artist=args.artist,
                album=args.album or "",
                source_ids=args.source,
            )
            if not args.apply:
                search_id = _save_scrape_cache(ws, "lyrics", meta.track_id, cands)
                shown = cands[: max(0, args.limit)]
                out_cands = []
                for i, c in enumerate(shown, start=1):
                    dumped = c.model_dump()
                    if not args.verbose:
                        preview = _extract_lyrics_preview(c.extra)
                        dumped.pop("extra", None)
                        if preview:
                            dumped["lyrics_preview"] = preview
                    out_cands.append({"index": i, **dumped})
                return {
                    "track_id": meta.track_id,
                    "search_id": search_id,
                    "applied": False,
                    "candidates": out_cands,
                    "traces": [compact_trace(t) for t in traces],
                }

            if args.pick < 1 or args.pick > len(cands):
                raise CliError(
                    "NOT_FOUND",
                    f"Lyrics candidate index {args.pick} out of range (found {len(cands)}).",
                    exit_code=3,
                )
            incoming, ltrace = fetch_lyrics_document(registry, runner, cands[args.pick - 1])
            traces.append(ltrace)

    if not incoming.lines:
        raise CliError("NOT_FOUND", "Selected lyrics candidate returned empty lyrics.", exit_code=3)
    existing = ws.load_lyrics(meta.track_id)
    if args.merge_translations:
        doc = merge_lyrics_translations_into_doc(existing, incoming)
    elif existing.lines and not args.overwrite:
        raise CliError(
            "VALIDATION_ERROR",
            "Track already has lyrics; pass --overwrite or --merge-translations.",
            exit_code=2,
        )
    else:
        doc = incoming
    ws.save_lyrics(meta.track_id, doc)
    result: dict[str, Any] = {
        "track_id": meta.track_id,
        "applied": True,
        "picked": args.pick,
        "line_count": len(doc.lines),
        "lyrics": doc.model_dump(),
        "traces": [compact_trace(t) for t in traces],
    }
    if args.search_id:
        result["search_id"] = args.search_id
    return result


def _cmd_scrape_batch(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    track_ids = resolve_track_ids(
        ws,
        args.track_ids,
        all_tracks=args.all,
        folder_id=args.folder,
        view=args.view,
    )
    registry = open_registry(args)
    proxy = effective_proxy(args)
    traces: list[SourceExecutionTrace] = []
    with SourceRunner(proxy_url=proxy) as runner:
        proposals = prepare_batch_proposals(
            ws,
            registry,
            runner,
            track_ids,
            fill_metadata=not args.no_metadata,
            fill_cover=not args.no_cover,
            fill_lyrics=not args.no_lyrics,
            min_confidence=args.min_confidence,
            traces_out=traces,
        )

    apply_summary = None
    if args.apply:
        apply_summary = apply_batch_proposals(ws, proposals, proxy_url=proxy)

    err_traces = [compact_trace(t) for t in traces if not t.ok]
    out: dict[str, Any] = {
        "applied": bool(args.apply),
        "track_count": len(track_ids),
        "proposals": [
            {
                "track_id": p.track_id,
                "title": p.title,
                "checked": p.checked,
                "confidence": p.confidence,
                "source_id": p.source_id,
                "lyrics_source_id": p.lyrics_source_id,
                "meta_fields_to_fill": list(p.meta_fields_to_fill),
                "fill_cover": p.fill_cover,
                "lyrics_line_count": len(p.lyrics_doc.lines) if p.lyrics_doc else 0,
                "summary": p.summary_text(),
                "note": p.note,
            }
            for p in proposals
        ],
        "trace_count": len(traces),
        "error_count": len(err_traces),
    }
    if err_traces:
        out["error_traces"] = err_traces
    if args.include_traces:
        out["traces"] = [compact_trace(t) for t in traces]
    if apply_summary is not None:
        out["apply_summary"] = apply_summary
    return out


def register(sub: Any) -> None:
    p_scr = sub.add_parser(
        "scrape", help="Online scraping (read-only preview by default; pass --apply to write)."
    )
    sub_scr = p_scr.add_subparsers(dest="subcommand", required=True)
    p = sub_scr.add_parser("metadata", help="Search/apply metadata and cover for one track.")
    p.add_argument("track_id")
    p.add_argument("--title")
    p.add_argument("--artist")
    p.add_argument("--album")
    p.add_argument("--source", action="append")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--pick", type=int, default=1, help="1-based candidate index.")
    p.add_argument(
        "--search-id", dest="search_id", help="Apply a candidate from a previous preview search_id."
    )
    p.add_argument(
        "--verbose", action="store_true", help="Include raw extra payloads and unchanged diff fields."
    )
    p.add_argument("--fields", help="Comma-separated fields to apply (e.g. album,cover).")
    p.add_argument("--overwrite", action="store_true")
    p.set_defaults(handler=_cmd_scrape_metadata)

    p = sub_scr.add_parser("lyrics", help="Search/apply lyrics for one track.")
    p.add_argument("track_id")
    p.add_argument("--title")
    p.add_argument("--artist")
    p.add_argument("--album")
    p.add_argument("--source", action="append")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--pick", type=int, default=1, help="1-based candidate index.")
    p.add_argument(
        "--search-id", dest="search_id", help="Apply a candidate from a previous preview search_id."
    )
    p.add_argument("--verbose", action="store_true", help="Include raw extra payloads in preview output.")
    p.add_argument("--merge-translations", action="store_true")
    p.add_argument("--overwrite", action="store_true")
    p.set_defaults(handler=_cmd_scrape_lyrics)

    p = sub_scr.add_parser("batch", help="Safe fill-empty-only batch scraping preview/apply.")
    p.add_argument("track_ids", nargs="*")
    p.add_argument("--all", action="store_true")
    p.add_argument("--folder")
    p.add_argument("--view", choices=BATCH_VIEW_CHOICES, default="all")
    p.add_argument("--no-metadata", action="store_true")
    p.add_argument("--no-cover", action="store_true")
    p.add_argument("--no-lyrics", action="store_true")
    p.add_argument("--min-confidence", type=float, default=0.65)
    p.add_argument("--include-traces", action="store_true")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(handler=_cmd_scrape_batch)
