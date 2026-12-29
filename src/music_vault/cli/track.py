"""CLI commands for tracks, covers, and structured lyrics."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from ..audio.lyrics import compile_lrc, merge_lrc_translations, parse_lrc, read_text_with_fallback
from ..domain.models import LyricsDocument, TrackMeta
from ..storage.fs_utils import is_valid_image_bytes
from .common import (
    EDITABLE_META_FIELDS,
    EDITABLE_META_SET,
    VIEW_CHOICES,
    CliError,
    load_track_or_404,
    open_workspace,
    parse_kv_pairs,
    read_json_arg,
)


def _cmd_track_list(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=True)
    rows = ws.ensure_cache().query_tracks(
        ws.workspace_key,
        view=args.view,
        source_id=args.folder,
        search=args.query or "",
    )
    total = len(rows)
    offset = max(0, args.offset)
    if args.limit < 0:
        raise CliError("VALIDATION_ERROR", "--limit must be >= 0.", exit_code=2)
    page = rows[offset:] if args.limit == 0 else rows[offset : offset + args.limit]
    return {
        "total": total,
        "offset": offset,
        "limit": args.limit,
        "has_more": (offset + len(page)) < total,
        "count": len(page),
        "tracks": page,
    }


def _cmd_track_show(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    meta = load_track_or_404(ws, args.track_id)
    src_file = ws.resolve_source_file(meta)
    cover_path = ws.find_cover_path(meta.cover_hash)
    doc = ws.load_lyrics(args.track_id)
    trans_langs = sorted({k for ln in doc.lines for k in ln.translations})
    return {
        "meta": meta.model_dump(),
        "source_file": str(src_file) if src_file else None,
        "source_exists": bool(src_file and src_file.is_file()),
        "cover_path": str(cover_path) if cover_path else None,
        "lyrics_summary": {
            "line_count": len(doc.lines),
            "lang": doc.lang,
            "origin": doc.origin,
            "translation_langs": trans_langs,
            "has_ruby": any(bool(ln.ruby) for ln in doc.lines),
        },
    }


def _cmd_track_edit(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    meta = load_track_or_404(ws, args.track_id)
    data = meta.model_dump()

    if args.patch_json:
        patch = read_json_arg(args.patch_json)
        if not isinstance(patch, dict):
            raise CliError("VALIDATION_ERROR", "--patch-json must be a JSON object.", exit_code=2)
        unknown = sorted(set(patch.keys()) - EDITABLE_META_SET)
        if unknown:
            raise CliError(
                "VALIDATION_ERROR",
                f"Disallowed or unknown fields in --patch-json: {', '.join(unknown)}",
                exit_code=2,
            )
        for key, val in patch.items():
            data[key] = val

    for field_name in ("title", "album", "year", "comment", "track_number", "track_total", "disc_number", "disc_total"):
        val = getattr(args, field_name)
        if val is not None:
            data[field_name] = val

    for flag, field_name in (
        ("artist", "artists"),
        ("composer", "composers"),
        ("album_artist", "album_artists"),
        ("genre", "genres"),
    ):
        vals = getattr(args, flag)
        if vals is not None:
            data[field_name] = list(vals)

    if args.external_id is not None:
        ext_ids = dict(data.get("external_ids") or {})
        for k, v in parse_kv_pairs(args.external_id).items():
            if v == "":
                ext_ids.pop(k, None)
            else:
                ext_ids[k] = v
        data["external_ids"] = ext_ids

    updated = TrackMeta.model_validate(data)
    diff: dict[str, dict[str, Any]] = {}
    for field_name in EDITABLE_META_FIELDS:
        old_val = getattr(meta, field_name)
        new_val = getattr(updated, field_name)
        if old_val != new_val:
            diff[field_name] = {"before": old_val, "after": new_val}

    if not args.dry_run and diff:
        ws.save_track_meta(updated)
    return {
        "track_id": meta.track_id,
        "dry_run": bool(args.dry_run),
        "changed_fields": sorted(diff.keys()),
        "diff": diff,
        "meta": updated.model_dump(),
    }


def _cmd_track_cover(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    meta = load_track_or_404(ws, args.track_id)

    if args.set_path:
        path = Path(args.set_path)
        if not path.is_file():
            raise CliError("VALIDATION_ERROR", f"Cover image file not found: {args.set_path}", exit_code=2)
        raw = path.read_bytes()
        if not is_valid_image_bytes(raw):
            raise CliError("VALIDATION_ERROR", "File is not a valid JPEG, PNG, or WEBP image.", exit_code=2)
        cover_hash = meta.cover_hash
        if not args.dry_run:
            cover_hash = ws.store_cover(raw)
            meta.cover_hash = cover_hash
            ws.save_track_meta(meta)
        return {"track_id": meta.track_id, "dry_run": bool(args.dry_run), "action": "set", "cover_hash": cover_hash}

    if args.export_path:
        if not meta.cover_hash:
            raise CliError("NOT_FOUND", f"Track {meta.track_id} has no cover image.", exit_code=3)
        raw = ws.load_cover_bytes(meta.cover_hash)
        if raw is None:
            raise CliError("NOT_FOUND", f"Cover blob missing for hash {meta.cover_hash}.", exit_code=3)
        out_path = Path(args.export_path)
        if not args.dry_run:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(raw)
        return {
            "track_id": meta.track_id,
            "dry_run": bool(args.dry_run),
            "action": "export",
            "output": str(out_path.resolve()),
            "bytes": len(raw),
        }

    if not args.dry_run:
        meta.cover_hash = None
        ws.save_track_meta(meta)
    return {"track_id": meta.track_id, "dry_run": bool(args.dry_run), "action": "clear", "cover_hash": None}


def _cmd_track_lyrics_show(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    load_track_or_404(ws, args.track_id)
    return ws.load_lyrics(args.track_id).model_dump()


def _cmd_track_lyrics_set(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    load_track_or_404(ws, args.track_id)
    doc = LyricsDocument.model_validate(read_json_arg(args.json_file))
    if not args.dry_run:
        ws.save_lyrics(args.track_id, doc)
    return {"track_id": args.track_id, "dry_run": bool(args.dry_run), "line_count": len(doc.lines), "lyrics": doc.model_dump()}


def _cmd_track_lyrics_import(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    load_track_or_404(ws, args.track_id)
    lrc_path = Path(args.lrc_path)
    if not lrc_path.is_file():
        raise CliError("VALIDATION_ERROR", f"Lyrics file not found: {args.lrc_path}", exit_code=2)
    primary = read_text_with_fallback(lrc_path)
    trans_map: dict[str, str] = {}
    for lang, t_path_str in parse_kv_pairs(args.translation).items():
        t_path = Path(t_path_str)
        if not t_path.is_file():
            raise CliError("VALIDATION_ERROR", f"Translation file not found for {lang}: {t_path_str}", exit_code=2)
        trans_map[lang] = read_text_with_fallback(t_path)

    origin = args.origin if args.origin is not None else f"lrc:{lrc_path.name}"
    if trans_map:
        doc = merge_lrc_translations(primary, trans_map, lang=args.lang or "", origin=origin)
    else:
        doc = parse_lrc(primary, origin=origin)
        doc.lang = args.lang or ""
    if not args.dry_run:
        ws.save_lyrics(args.track_id, doc)
    return {"track_id": args.track_id, "dry_run": bool(args.dry_run), "line_count": len(doc.lines), "lyrics": doc.model_dump()}


def _cmd_track_lyrics_export(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    load_track_or_404(ws, args.track_id)
    doc = ws.load_lyrics(args.track_id)
    lrc = compile_lrc(doc, template=args.template, trans_lang=args.trans_lang or "", include_ruby=bool(args.ruby))
    return {"track_id": args.track_id, "lrc": lrc}


def _cmd_track_lyrics_clear(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    load_track_or_404(ws, args.track_id)
    if not args.dry_run:
        ws.save_lyrics(args.track_id, LyricsDocument())
    return {"track_id": args.track_id, "dry_run": bool(args.dry_run), "cleared": True}


def register(sub: Any) -> None:
    p_trk = sub.add_parser("track", help="Query and edit tracks, covers, and lyrics.")
    sub_trk = p_trk.add_subparsers(dest="subcommand", required=True)

    p = sub_trk.add_parser("list", help="List tracks with optional filters and pagination.")
    p.add_argument("--view", choices=VIEW_CHOICES, default="all")
    p.add_argument("--folder")
    p.add_argument("--query")
    p.add_argument("--limit", type=int, default=100, help="Max items (0 = all).")
    p.add_argument("--offset", type=int, default=0)
    p.set_defaults(handler=_cmd_track_list)

    p = sub_trk.add_parser("show", help="Show full metadata and lyrics summary for a track.")
    p.add_argument("track_id")
    p.set_defaults(handler=_cmd_track_show)

    p = sub_trk.add_parser(
        "edit",
        help="Edit metadata. List flags replace the whole list; pass '' or use --patch-json (run `schema track-patch`).",
    )
    p.add_argument("track_id")
    p.add_argument("--title")
    p.add_argument("--artist", action="append")
    p.add_argument("--composer", action="append")
    p.add_argument("--album")
    p.add_argument("--album-artist", action="append", dest="album_artist")
    p.add_argument("--track-number", type=int, dest="track_number")
    p.add_argument("--track-total", type=int, dest="track_total")
    p.add_argument("--disc-number", type=int, dest="disc_number")
    p.add_argument("--disc-total", type=int, dest="disc_total")
    p.add_argument("--year")
    p.add_argument("--genre", action="append")
    p.add_argument("--comment")
    p.add_argument("--external-id", action="append", dest="external_id", help="KEY=VALUE (empty value deletes key).")
    p.add_argument("--patch-json", dest="patch_json", help="JSON patch file path or '-' for stdin.")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_edit)

    p = sub_trk.add_parser("cover", help="Set, export, or clear a track cover image.")
    p.add_argument("track_id")
    grp = p.add_mutually_exclusive_group(required=True)
    grp.add_argument("--set", dest="set_path")
    grp.add_argument("--export", dest="export_path")
    grp.add_argument("--clear", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_cover)

    p_lyr = sub_trk.add_parser("lyrics", help="Inspect, import, set, export, or clear structured lyrics.")
    sub_lyr = p_lyr.add_subparsers(dest="lyrics_action", required=True)
    p = sub_lyr.add_parser("show", help="Show structured LyricsDocument JSON.")
    p.add_argument("track_id")
    p.set_defaults(handler=_cmd_track_lyrics_show)
    p = sub_lyr.add_parser("set", help="Write LyricsDocument JSON from file or '-' (run `schema lyrics`).")
    p.add_argument("track_id")
    p.add_argument("json_file")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_lyrics_set)
    p = sub_lyr.add_parser("import", help="Import LRC/plain text and optional LANG=PATH translations.")
    p.add_argument("track_id")
    p.add_argument("lrc_path")
    p.add_argument("--translation", action="append", help="LANG=PATH translation LRC file.")
    p.add_argument("--lang")
    p.add_argument("--origin")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_lyrics_import)
    p = sub_lyr.add_parser("export", help="Compile structured lyrics to LRC string.")
    p.add_argument("track_id")
    p.add_argument("--template", choices=("bilingual_same_ts", "original_only", "bilingual_inline"), default="bilingual_same_ts")
    p.add_argument("--trans-lang", dest="trans_lang")
    p.add_argument("--ruby", action="store_true")
    p.set_defaults(handler=_cmd_track_lyrics_export)
    p = sub_lyr.add_parser("clear", help="Clear lyrics for a track.")
    p.add_argument("track_id")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_lyrics_clear)
