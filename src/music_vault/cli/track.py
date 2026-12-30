"""CLI commands for tracks, covers, and structured lyrics."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from ..audio.ffmpeg_tools import measure_loudness_ebur128, resolve_ffmpeg
from ..audio.loudness import REPLAYGAIN_STANDARD_LUFS, retarget_loudness_info
from ..audio.lyrics import compile_lyrics, merge_lrc_translations, parse_lrc, read_text_with_fallback
from ..domain.models import LyricLine, LyricsDocument, LyricsPatch, TrackMeta
from ..domain.utils import DEFAULT_RUBY_TEMPLATE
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

_TRACK_LIST_FIELDS = frozenset(
    {
        "track_id",
        "source_id",
        "title",
        "artists",
        "composers",
        "album",
        "genres",
        "year",
        "source_format",
        "duration_ms",
        "cover_hash",
        "has_cover",
        "has_lyrics",
        "has_ruby",
        "is_missing",
    }
)
_MISSING_FIELD_CHOICES = frozenset(
    {"album", "year", "genres", "composers", "artists", "cover", "lyrics", "ruby"}
)
_SORT_CHOICES = ("title", "duration", "year", "album", "format")


def _parse_csv_arg(raw_items: list[str] | str | None, allowed: frozenset[str], flag_name: str) -> list[str]:
    if not raw_items:
        return []
    parts_src = [raw_items] if isinstance(raw_items, str) else raw_items
    values: list[str] = []
    for raw in parts_src:
        for item in raw.split(","):
            val = item.strip()
            if val:
                values.append(val)
    if not values:
        raise CliError("VALIDATION_ERROR", f"{flag_name} cannot be empty.", exit_code=2)
    unknown = sorted(set(values) - allowed)
    if unknown:
        raise CliError(
            "VALIDATION_ERROR", f"Unknown values in {flag_name}: {', '.join(unknown)}", exit_code=2
        )
    return list(dict.fromkeys(values))


def _row_missing_field(row: dict[str, Any], field_name: str) -> bool:
    if field_name == "cover":
        return not bool(row.get("has_cover"))
    if field_name == "lyrics":
        return not bool(row.get("has_lyrics"))
    if field_name == "ruby":
        return not bool(row.get("has_ruby"))
    val = row.get(field_name)
    if isinstance(val, list):
        return len(val) == 0
    return not str(val or "").strip()


def _cmd_track_list(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=True)
    missing_fields = _parse_csv_arg(args.missing_field, _MISSING_FIELD_CHOICES, "--missing-field")
    selected_fields = _parse_csv_arg(args.fields, _TRACK_LIST_FIELDS, "--fields")

    rows = ws.ensure_cache().query_tracks(
        ws.workspace_key,
        view=args.view,
        source_id=args.folder,
        search=args.query or "",
    )
    if args.format:
        fmt = args.format.lower()
        rows = [r for r in rows if str(r.get("source_format") or "").lower() == fmt]
    if missing_fields:
        rows = [r for r in rows if all(_row_missing_field(r, f) for f in missing_fields)]

    sort_key_map = {
        "title": lambda r: (str(r.get("title") or "").lower(), str(r.get("track_id") or "")),
        "duration": lambda r: (int(r.get("duration_ms") or 0), str(r.get("track_id") or "")),
        "year": lambda r: (str(r.get("year") or ""), str(r.get("title") or "").lower()),
        "album": lambda r: (str(r.get("album") or "").lower(), str(r.get("title") or "").lower()),
        "format": lambda r: (str(r.get("source_format") or "").lower(), str(r.get("title") or "").lower()),
    }
    rows.sort(key=sort_key_map[args.sort], reverse=bool(args.desc))

    total = len(rows)
    offset = max(0, args.offset)
    if args.limit < 0:
        raise CliError("VALIDATION_ERROR", "--limit must be >= 0.", exit_code=2)
    page = rows[offset:] if args.limit == 0 else rows[offset : offset + args.limit]
    if selected_fields:
        page = [{k: r[k] for k in selected_fields} for r in page]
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

    for field_name in (
        "title",
        "album",
        "year",
        "comment",
        "track_number",
        "track_total",
        "disc_number",
        "disc_total",
    ):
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
        return {
            "track_id": meta.track_id,
            "dry_run": bool(args.dry_run),
            "action": "set",
            "cover_hash": cover_hash,
        }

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
    return {
        "track_id": args.track_id,
        "dry_run": bool(args.dry_run),
        "line_count": len(doc.lines),
        "lyrics": doc.model_dump(),
    }


def _cmd_track_lyrics_patch(args: argparse.Namespace) -> dict[str, Any]:
    if not args.json_file and args.lang is None and args.origin is None:
        raise CliError(
            "USAGE_ERROR",
            "Provide a patch JSON file (or '-') or at least one of --lang / --origin.",
            exit_code=2,
        )
    ws = open_workspace(args, sync=False)
    load_track_or_404(ws, args.track_id)
    doc = ws.load_lyrics(args.track_id)

    patch = LyricsPatch.model_validate(read_json_arg(args.json_file)) if args.json_file else LyricsPatch()
    changed_fields: list[str] = []
    if args.lang is not None:
        new_lang = args.lang.strip()
        if new_lang != doc.lang:
            doc.lang = new_lang
            changed_fields.append("lang")
    elif "lang" in patch.model_fields_set and patch.lang is not None:
        new_lang = patch.lang.strip()
        if new_lang != doc.lang:
            doc.lang = new_lang
            changed_fields.append("lang")

    if args.origin is not None:
        new_origin = args.origin.strip()
        if new_origin != doc.origin:
            doc.origin = new_origin
            changed_fields.append("origin")
    elif "origin" in patch.model_fields_set and patch.origin is not None:
        new_origin = patch.origin.strip()
        if new_origin != doc.origin:
            doc.origin = new_origin
            changed_fields.append("origin")

    lines = list(doc.lines)
    patched_lines = 0
    needs_sort = False
    for lp in patch.lines:
        if lp.index is None and lp.start_ms is None:
            raise CliError(
                "VALIDATION_ERROR",
                "Each line patch must specify 'index' and/or 'start_ms'.",
                exit_code=2,
            )
        if lp.index is not None:
            if lp.index < 0 or lp.index >= len(lines):
                raise CliError(
                    "NOT_FOUND",
                    f"Lyric line index out of range: {lp.index} (line_count={len(lines)})",
                    exit_code=3,
                )
            target_idx = lp.index
            if lp.start_ms is not None and lines[target_idx].start_ms != lp.start_ms:
                raise CliError(
                    "VALIDATION_ERROR",
                    f"Line patch mismatch: index {lp.index} has start_ms={lines[target_idx].start_ms}, not {lp.start_ms}.",
                    exit_code=2,
                )
        else:
            matches = [i for i, ln in enumerate(lines) if ln.start_ms == lp.start_ms]
            if not matches:
                raise CliError(
                    "NOT_FOUND",
                    f"No lyric line found with start_ms={lp.start_ms}.",
                    exit_code=3,
                )
            if len(matches) > 1:
                raise CliError(
                    "VALIDATION_ERROR",
                    f"Ambiguous start_ms={lp.start_ms} matches {len(matches)} lines; specify 'index' instead.",
                    exit_code=2,
                )
            target_idx = matches[0]

        line_data = lines[target_idx].model_dump()
        fields = lp.model_fields_set
        line_changed = False
        if (
            "new_start_ms" in fields
            and lp.new_start_ms is not None
            and lp.new_start_ms != line_data["start_ms"]
        ):
            line_data["start_ms"] = lp.new_start_ms
            needs_sort = True
            line_changed = True
        if "end_ms" in fields:
            line_data["end_ms"] = lp.end_ms
            line_changed = True
        if "text" in fields and lp.text is not None:
            line_data["text"] = lp.text
            line_changed = True
        if "ruby" in fields:
            line_data["ruby"] = None if (lp.ruby is None or lp.ruby == "") else lp.ruby
            line_changed = True
        if "words" in fields:
            line_data["words"] = [w.model_dump() for w in (lp.words or [])]
            line_changed = True
        if "translations" in fields and lp.translations is not None:
            tr = dict(line_data.get("translations") or {})
            for k, v in lp.translations.items():
                if v is None or v == "":
                    tr.pop(k, None)
                else:
                    tr[k] = v
            line_data["translations"] = tr
            line_changed = True

        lines[target_idx] = LyricLine.model_validate(line_data)
        if line_changed:
            patched_lines += 1

    if needs_sort:
        lines.sort(key=lambda x: x.start_ms)
    updated = LyricsDocument.model_validate(
        {
            "schema_version": doc.schema_version,
            "lang": doc.lang,
            "origin": doc.origin,
            "lines": [ln.model_dump() for ln in lines],
        }
    )
    if patched_lines > 0 and "lines" not in changed_fields:
        changed_fields.append("lines")
    if not args.dry_run and changed_fields:
        ws.save_lyrics(args.track_id, updated)
    return {
        "track_id": args.track_id,
        "dry_run": bool(args.dry_run),
        "patched_lines": patched_lines,
        "changed_fields": changed_fields,
        "line_count": len(updated.lines),
        "lyrics": updated.model_dump(),
    }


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
            raise CliError(
                "VALIDATION_ERROR", f"Translation file not found for {lang}: {t_path_str}", exit_code=2
            )
        trans_map[lang] = read_text_with_fallback(t_path)

    origin = args.origin if args.origin is not None else f"lrc:{lrc_path.name}"
    if trans_map:
        doc = merge_lrc_translations(primary, trans_map, lang=args.lang or "", origin=origin)
    else:
        doc = parse_lrc(primary, origin=origin)
        doc.lang = args.lang or ""
    if not args.dry_run:
        ws.save_lyrics(args.track_id, doc)
    return {
        "track_id": args.track_id,
        "dry_run": bool(args.dry_run),
        "line_count": len(doc.lines),
        "lyrics": doc.model_dump(),
    }


def _cmd_track_lyrics_export(args: argparse.Namespace) -> dict[str, Any]:
    eff_ruby_mode = args.ruby_mode or ("inline" if args.ruby_template is not None else "none")
    eff_ruby_template = args.ruby_template if args.ruby_template is not None else DEFAULT_RUBY_TEMPLATE

    ws = open_workspace(args, sync=False)
    meta = load_track_or_404(ws, args.track_id)
    doc = ws.load_lyrics(args.track_id)
    compiled = compile_lyrics(
        doc,
        fmt=args.format,
        layout=args.layout,
        include_translation=not bool(args.no_translation),
        trans_lang=args.trans_lang or "",
        ruby_mode=eff_ruby_mode,
        ruby_template=eff_ruby_template,
        duration_ms=meta.source.duration_ms,
    )
    return {"track_id": args.track_id, "format": args.format, "content": compiled, "lrc": compiled}


def _cmd_track_delete(args: argparse.Namespace) -> dict[str, Any]:
    if not (args.track_ids or args.orphaned or args.missing_source):
        raise CliError(
            "USAGE_ERROR",
            "Specify explicit track IDs or at least one selector (--orphaned, --missing-source).",
            exit_code=2,
        )
    ws = open_workspace(args, sync=True)
    targets: list[str] = []
    for tid in args.track_ids:
        load_track_or_404(ws, tid)
        targets.append(tid)
    if args.orphaned:
        known_sources = {s.id for s in ws.load_config().sources}
        rows = ws.ensure_cache().query_tracks(ws.workspace_key, view="all")
        targets.extend(str(r["track_id"]) for r in rows if r["source_id"] not in known_sources)
    if args.missing_source:
        rows = ws.ensure_cache().query_tracks(ws.workspace_key, view="missing_source")
        targets.extend(str(r["track_id"]) for r in rows)
    targets = list(dict.fromkeys(targets))

    if not args.dry_run and targets:
        deleted_set = set(targets)
        for tid in targets:
            ws.delete_track_record(tid)
        state = ws.load_export_state()
        pruned_records = {k: v for k, v in state.records.items() if v.track_id not in deleted_set}
        if len(pruned_records) != len(state.records):
            state.records = pruned_records
            ws.save_export_state(state)
    return {"dry_run": bool(args.dry_run), "count": len(targets), "deleted": targets}


def _cmd_track_loudness(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    meta = load_track_or_404(ws, args.track_id)
    cached = False
    base_loudness = meta.loudness
    if (
        base_loudness is not None
        and base_loudness.reference_lufs == REPLAYGAIN_STANDARD_LUFS
        and not args.recompute
    ):
        cached = True
    else:
        src_path = ws.resolve_source_file(meta)
        if src_path is None or not src_path.is_file():
            raise CliError("NOT_FOUND", f"Source audio missing for track: {args.track_id}", exit_code=3)
        cfg = ws.load_config()
        ffmpeg_exe = resolve_ffmpeg(cfg.ffmpeg_path)
        base_loudness = measure_loudness_ebur128(src_path, ffmpeg_exe, target_lufs=REPLAYGAIN_STANDARD_LUFS)
        if not args.dry_run:
            meta.loudness = base_loudness
            ws.save_track_meta(meta)
    targeted = retarget_loudness_info(base_loudness, args.target_lufs)
    return {
        "track_id": meta.track_id,
        "cached": cached,
        "dry_run": bool(args.dry_run),
        "target_lufs": args.target_lufs,
        "loudness": targeted.model_dump(),
    }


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
    p.add_argument("--format", choices=("mp3", "flac"))
    p.add_argument(
        "--missing-field",
        action="append",
        dest="missing_field",
        help="Filter missing fields (comma-separated or repeatable).",
    )
    p.add_argument("--sort", choices=_SORT_CHOICES, default="title")
    p.add_argument("--desc", action="store_true")
    p.add_argument("--fields", help="Comma-separated track fields to project.")
    p.add_argument("--limit", type=int, default=100, help="Max items (0 = all).")
    p.add_argument("--offset", type=int, default=0)
    p.set_defaults(handler=_cmd_track_list)

    p = sub_trk.add_parser(
        "delete", help="Delete track metadata record(s) from workspace ONLY (never touches source files)."
    )
    p.add_argument("track_ids", nargs="*")
    p.add_argument(
        "--orphaned", action="store_true", help="Delete tracks whose source_id is not in configured folders."
    )
    p.add_argument(
        "--missing-source",
        action="store_true",
        dest="missing_source",
        help="Delete tracks marked missing_source.",
    )
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_delete)

    p = sub_trk.add_parser("loudness", help="Measure (or return cached) EBU R128 loudness for a track.")
    p.add_argument("track_id")
    p.add_argument("--target-lufs", type=float, default=-18.0, dest="target_lufs")
    p.add_argument("--recompute", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_loudness)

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
    p.add_argument(
        "--external-id", action="append", dest="external_id", help="KEY=VALUE (empty value deletes key)."
    )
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
    p = sub_lyr.add_parser(
        "patch",
        help="Incrementally patch lyrics metadata or lines (run `schema lyrics-patch`).",
    )
    p.add_argument("track_id")
    p.add_argument("json_file", nargs="?", help="LyricsPatch JSON file path or '-' for stdin.")
    p.add_argument("--lang", help="Override lyrics document language code (e.g. ja, zh, en).")
    p.add_argument("--origin", help="Override lyrics origin label.")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_lyrics_patch)
    p = sub_lyr.add_parser("import", help="Import LRC/plain text and optional LANG=PATH translations.")
    p.add_argument("track_id")
    p.add_argument("lrc_path")
    p.add_argument("--translation", action="append", help="LANG=PATH translation LRC file.")
    p.add_argument("--lang")
    p.add_argument("--origin")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_lyrics_import)
    p = sub_lyr.add_parser("export", help="Compile structured lyrics to LRC, ELRC, or TTML string.")
    p.add_argument("track_id")
    p.add_argument(
        "--format",
        choices=("lrc", "elrc", "ttml"),
        default="lrc",
        help="Output lyrics format: lrc (default), elrc (word timestamps), or ttml (XML ruby/word timing).",
    )
    p.add_argument(
        "--layout",
        choices=("same_ts", "inline"),
        default="same_ts",
        help="Multi-layer layout: same_ts (default) or inline (' / ' separated).",
    )
    p.add_argument(
        "--no-translation",
        action="store_true",
        dest="no_translation",
        help="Exclude translation lines from exported LRC.",
    )
    p.add_argument(
        "--trans-lang",
        dest="trans_lang",
        help="Preferred translation language code (e.g. zh, en).",
    )
    p.add_argument(
        "--ruby-mode",
        choices=("none", "inline", "separate_line", "reading_only"),
        default=None,
        dest="ruby_mode",
        help="Ruby rendering mode: none (default), inline, separate_line, or reading_only.",
    )
    p.add_argument(
        "--ruby-template",
        dest="ruby_template",
        default=None,
        help="Inline ruby format template using {base} and {reading}, e.g. '{base}[{reading}]'.",
    )
    p.set_defaults(handler=_cmd_track_lyrics_export)
    p = sub_lyr.add_parser("clear", help="Clear lyrics for a track.")
    p.add_argument("track_id")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_track_lyrics_clear)
