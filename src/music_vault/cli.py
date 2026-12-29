"""Lean AI-first JSON CLI for music-vault (zero extra deps, zero Qt imports)."""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .audio.exporter import export_tracks, render_export_path
from .audio.lyrics import compile_lrc, merge_lrc_translations, parse_lrc, read_text_with_fallback
from .domain.models import ExportProfile, LyricsDocument, TrackMeta
from .sources.matcher import (
    apply_batch_proposals,
    apply_metadata_fields,
    compute_metadata_diff,
    download_cover_bytes,
    fetch_lyrics_document,
    fetch_metadata_detail,
    merge_lyrics_translations_into_doc,
    prepare_batch_proposals,
    score_candidate,
    search_lyrics_multi,
    search_metadata_multi,
)
from .sources.models import InstalledSource, SearchQuery, SourceExecutionTrace
from .sources.registry import SourceRegistry
from .sources.runner import SourceRunner
from .storage.cache_db import LocalCacheDB
from .storage.paths import load_app_settings, save_app_settings
from .storage.scanner import scan_all_sources, scan_source
from .storage.workspace import Workspace

_EDITABLE_META_FIELDS = (
    "title",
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
    "external_ids",
)
_EDITABLE_META_SET = frozenset(_EDITABLE_META_FIELDS)
_SCRAPE_FIELDS_SET = frozenset(set(_EDITABLE_META_FIELDS) - {"external_ids"} | {"cover"})
_VIEW_CHOICES = ("all", "missing_cover", "missing_lyrics", "missing_source")
_BATCH_VIEW_CHOICES = ("all", "missing_cover", "missing_lyrics")
_SCHEMA_TARGETS = ("lyrics", "track-patch", "export-profile")


class CliError(Exception):
    """Structured CLI error mapped to exit codes and stderr JSON."""

    def __init__(self, code: str, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise CliError("USAGE_ERROR", message, exit_code=2)


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except Exception:
                pass


def _emit_json(data: Any) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _emit_error(code: str, message: str) -> None:
    payload = {"ok": False, "error": {"code": code, "message": message}}
    sys.stderr.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _read_json_arg(spec: str) -> Any:
    if spec == "-":
        raw = sys.stdin.read()
    else:
        path = Path(spec)
        if not path.is_file():
            raise CliError("VALIDATION_ERROR", f"JSON file not found: {spec}", exit_code=2)
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError("VALIDATION_ERROR", f"Failed to read JSON file {spec}: {exc}", exit_code=2) from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CliError("VALIDATION_ERROR", f"Invalid JSON: {exc}", exit_code=2) from exc


def _parse_kv_pairs(items: list[str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise CliError("VALIDATION_ERROR", f"Expected KEY=VALUE, got: {item!r}", exit_code=2)
        key, val = item.split("=", 1)
        key = key.strip()
        if not key:
            raise CliError("VALIDATION_ERROR", f"Empty key in KEY=VALUE pair: {item!r}", exit_code=2)
        result[key] = val
    return result


def _is_valid_image(data: bytes) -> bool:
    if len(data) < 12:
        return False
    return (
        data.startswith(b"\xff\xd8\xff")
        or data.startswith(b"\x89PNG\r\n\x1a\n")
        or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
    )


def _compact_trace(t: SourceExecutionTrace) -> dict[str, Any]:
    return {
        "source_id": t.source_id,
        "action": t.action,
        "ok": t.ok,
        "elapsed_ms": t.elapsed_ms,
        "result_count": len(t.result) if isinstance(t.result, list) else None,
        "error_code": t.error_code,
        "error_message": t.error_message,
        "stderr_logs": list(t.stderr_logs),
    }


def _open_workspace(args: argparse.Namespace, sync: bool = False) -> Workspace:
    settings = load_app_settings()
    ws_dir = Path(args.workspace) if args.workspace else settings.effective_workspace_dir()
    cache_db = LocalCacheDB(Path(args.cache_db) if args.cache_db else None)
    ws = Workspace(ws_dir, cache_db=cache_db)
    if sync:
        ws.ensure_cache().sync_workspace(ws)
    return ws


def _effective_proxy(args: argparse.Namespace) -> str:
    if args.proxy is not None:
        return args.proxy.strip()
    return load_app_settings().proxy_url.strip()


def _open_registry(args: argparse.Namespace) -> SourceRegistry:
    if args.sources_dir:
        sdir = Path(args.sources_dir)
        return SourceRegistry(sources_dir=sdir, secrets_path=sdir / "secrets.local.json")
    return SourceRegistry()


def _load_track_or_404(ws: Workspace, track_id: str) -> TrackMeta:
    if not ws.track_meta_path(track_id).is_file():
        raise CliError("NOT_FOUND", f"Track not found: {track_id}", exit_code=3)
    return ws.load_track_meta(track_id)


def _resolve_track_ids(
    ws: Workspace,
    explicit_ids: list[str],
    *,
    all_tracks: bool = False,
    folder_id: str | None = None,
    view: str = "all",
    exclude_missing: bool = False,
) -> list[str]:
    if explicit_ids:
        for tid in explicit_ids:
            _load_track_or_404(ws, tid)
        return list(dict.fromkeys(explicit_ids))
    if not (all_tracks or folder_id or view != "all"):
        raise CliError(
            "USAGE_ERROR",
            "Specify explicit track IDs or at least one selector (--all, --folder, or --view).",
            exit_code=2,
        )
    db = ws.ensure_cache()
    db.sync_workspace(ws)
    rows = db.query_tracks(ws.workspace_key, view=view, source_id=folder_id)
    if exclude_missing:
        rows = [r for r in rows if not r.get("is_missing")]
    return [str(r["track_id"]) for r in rows]


def _serialize_source(registry: SourceRegistry, src: InstalledSource) -> dict[str, Any]:
    effective = registry.get_effective_settings(src.manifest.id)
    settings_info: list[dict[str, Any]] = []
    for sdef in src.manifest.settings:
        item: dict[str, Any] = {
            "key": sdef.key,
            "label": sdef.label,
            "type": sdef.type,
            "is_secret": sdef.is_secret,
        }
        val = effective.get(sdef.key)
        if sdef.is_secret:
            item["configured"] = bool(val)
        else:
            item["value"] = val
            item["default"] = sdef.default
        if sdef.options:
            item["options"] = list(sdef.options)
        settings_info.append(item)
    return {
        "id": src.manifest.id,
        "name": src.manifest.name,
        "version": src.manifest.version,
        "capabilities": list(src.manifest.capabilities),
        "builtin": src.builtin,
        "linked": src.linked,
        "enabled": src.enabled,
        "priority": src.priority,
        "source_dir": str(src.source_dir),
        "supports_detail": src.manifest.supports_detail,
        "settings": settings_info,
    }


def _coerce_setting_value(sdef_type: str, raw: Any) -> Any:
    if isinstance(raw, str):
        if sdef_type in ("bool", "boolean"):
            low = raw.strip().lower()
            if low in ("true", "1", "yes", "on"):
                return True
            if low in ("false", "0", "no", "off"):
                return False
            raise CliError("VALIDATION_ERROR", f"Invalid boolean value: {raw!r}", exit_code=2)
        if sdef_type == "number":
            txt = raw.strip()
            try:
                return float(txt) if "." in txt else int(txt)
            except ValueError as exc:
                raise CliError("VALIDATION_ERROR", f"Invalid number value: {raw!r}", exit_code=2) from exc
    return raw


# ---- Command Handlers ----
def _cmd_gui(_args: argparse.Namespace) -> None:
    from .ui.app import main as gui_main

    gui_main()


def _cmd_status(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=True)
    cfg = ws.load_config()
    counts = ws.ensure_cache().get_counts(ws.workspace_key)
    return {
        "workspace": str(ws.root),
        "proxy_url": _effective_proxy(args),
        "folders_count": len(cfg.sources),
        "export_profiles": [{"id": p.id, "name": p.name} for p in cfg.export_profiles],
        "counts": counts,
    }


def _cmd_schema(args: argparse.Namespace) -> dict[str, Any]:
    if args.target == "lyrics":
        return {
            "target": "lyrics",
            "schema": LyricsDocument.model_json_schema(),
            "notes": {
                "ruby_syntax": "Use {base|reading}, e.g. '{漢字|かんじ}の{歌|うた}'. strip_ruby(ruby) must strictly equal line.text.",
            },
        }
    if args.target == "track-patch":
        full = TrackMeta.model_json_schema()
        props = {k: v for k, v in full.get("properties", {}).items() if k in _EDITABLE_META_SET}
        patch_schema: dict[str, Any] = {
            "type": "object",
            "properties": props,
            "additionalProperties": False,
        }
        if "$defs" in full:
            patch_schema["$defs"] = full["$defs"]
        return {
            "target": "track-patch",
            "schema": patch_schema,
            "notes": {
                "clear_semantics": "Pass '' for strings, null for nullable integers, [] for lists. List values replace the full list.",
            },
        }
    return {
        "target": "export-profile",
        "schema": ExportProfile.model_json_schema(),
    }


def _cmd_config_show(args: argparse.Namespace) -> dict[str, Any]:
    settings = load_app_settings()
    ws = _open_workspace(args, sync=False)
    cfg = ws.load_config()
    return {
        "workspace_dir": settings.workspace_dir,
        "effective_workspace_dir": str(ws.root),
        "proxy_url": settings.proxy_url,
        "workspace_name": cfg.name,
        "ffmpeg_path": cfg.ffmpeg_path,
    }


def _cmd_config_set(args: argparse.Namespace) -> dict[str, Any]:
    settings = load_app_settings()
    changed_app = False
    if args.workspace_dir is not None:
        settings.workspace_dir = args.workspace_dir.strip() or None
        changed_app = True
    if args.proxy is not None:
        settings.proxy_url = args.proxy.strip()
        changed_app = True
    if changed_app:
        save_app_settings(settings)

    ws = _open_workspace(args, sync=False)
    if args.ffmpeg is not None:
        cfg = ws.load_config()
        cfg.ffmpeg_path = args.ffmpeg.strip() or None
        ws.save_config(cfg)
    return _cmd_config_show(args)


def _cmd_folder_list(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=True)
    by_source = ws.ensure_cache().get_counts(ws.workspace_key)["by_source"]
    folders = []
    for s in ws.load_config().sources:
        d = s.model_dump()
        d["track_count"] = int(by_source.get(s.id, 0))
        folders.append(d)
    return {"folders": folders}


def _cmd_folder_add(args: argparse.Namespace) -> dict[str, Any]:
    path = Path(args.path)
    if not path.is_dir():
        raise CliError("VALIDATION_ERROR", f"Directory does not exist: {args.path}", exit_code=2)
    ws = _open_workspace(args, sync=False)
    src = ws.add_source(name=args.name or "", path=path, recursive=bool(args.recursive))
    return src.model_dump()


def _cmd_folder_remove(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    if ws.get_source(args.folder_id) is None:
        raise CliError("NOT_FOUND", f"Folder not found: {args.folder_id}", exit_code=3)
    ws.remove_source(args.folder_id)
    return {"removed": args.folder_id}


def _cmd_folder_scan(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    if args.all:
        results = scan_all_sources(ws)
    elif args.folder_id:
        results = [scan_source(ws, args.folder_id)]
    else:
        raise CliError("USAGE_ERROR", "Provide a folder_id or pass --all.", exit_code=2)
    return {"results": [r.model_dump() for r in results]}


def _cmd_track_list(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=True)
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
    ws = _open_workspace(args, sync=False)
    meta = _load_track_or_404(ws, args.track_id)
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
    ws = _open_workspace(args, sync=False)
    meta = _load_track_or_404(ws, args.track_id)
    data = meta.model_dump()

    if args.patch_json:
        patch = _read_json_arg(args.patch_json)
        if not isinstance(patch, dict):
            raise CliError("VALIDATION_ERROR", "--patch-json must be a JSON object.", exit_code=2)
        unknown = sorted(set(patch.keys()) - _EDITABLE_META_SET)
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
        for k, v in _parse_kv_pairs(args.external_id).items():
            if v == "":
                ext_ids.pop(k, None)
            else:
                ext_ids[k] = v
        data["external_ids"] = ext_ids

    updated = TrackMeta.model_validate(data)
    diff: dict[str, dict[str, Any]] = {}
    for field_name in _EDITABLE_META_FIELDS:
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
    ws = _open_workspace(args, sync=False)
    meta = _load_track_or_404(ws, args.track_id)

    if args.set_path:
        path = Path(args.set_path)
        if not path.is_file():
            raise CliError("VALIDATION_ERROR", f"Cover image file not found: {args.set_path}", exit_code=2)
        raw = path.read_bytes()
        if not _is_valid_image(raw):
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
    ws = _open_workspace(args, sync=False)
    _load_track_or_404(ws, args.track_id)
    return ws.load_lyrics(args.track_id).model_dump()


def _cmd_track_lyrics_set(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    _load_track_or_404(ws, args.track_id)
    doc = LyricsDocument.model_validate(_read_json_arg(args.json_file))
    if not args.dry_run:
        ws.save_lyrics(args.track_id, doc)
    return {"track_id": args.track_id, "dry_run": bool(args.dry_run), "line_count": len(doc.lines), "lyrics": doc.model_dump()}


def _cmd_track_lyrics_import(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    _load_track_or_404(ws, args.track_id)
    lrc_path = Path(args.lrc_path)
    if not lrc_path.is_file():
        raise CliError("VALIDATION_ERROR", f"Lyrics file not found: {args.lrc_path}", exit_code=2)
    primary = read_text_with_fallback(lrc_path)
    trans_map: dict[str, str] = {}
    for lang, t_path_str in _parse_kv_pairs(args.translation).items():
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
    ws = _open_workspace(args, sync=False)
    _load_track_or_404(ws, args.track_id)
    doc = ws.load_lyrics(args.track_id)
    lrc = compile_lrc(doc, template=args.template, trans_lang=args.trans_lang or "", include_ruby=bool(args.ruby))
    return {"track_id": args.track_id, "lrc": lrc}


def _cmd_track_lyrics_clear(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    _load_track_or_404(ws, args.track_id)
    if not args.dry_run:
        ws.save_lyrics(args.track_id, LyricsDocument())
    return {"track_id": args.track_id, "dry_run": bool(args.dry_run), "cleared": True}


def _cmd_source_list(args: argparse.Namespace) -> dict[str, Any]:
    registry = _open_registry(args)
    sources = registry.list_sources(capability=args.capability, enabled_only=bool(args.enabled_only))
    return {"sources": [_serialize_source(registry, s) for s in sources]}


def _cmd_source_toggle(args: argparse.Namespace, enabled: bool) -> dict[str, Any]:
    registry = _open_registry(args)
    if registry.get_source(args.source_id) is None:
        raise CliError("NOT_FOUND", f"Source not found: {args.source_id}", exit_code=3)
    registry.set_enabled(args.source_id, enabled)
    src = registry.get_source(args.source_id)
    assert src is not None
    return _serialize_source(registry, src)


def _cmd_source_add(args: argparse.Namespace) -> dict[str, Any]:
    registry = _open_registry(args)
    src = registry.import_source_dir(Path(args.dir), link_only=bool(args.link))
    return _serialize_source(registry, src)


def _cmd_source_remove(args: argparse.Namespace) -> dict[str, Any]:
    registry = _open_registry(args)
    if registry.get_source(args.source_id) is None:
        raise CliError("NOT_FOUND", f"Source not found: {args.source_id}", exit_code=3)
    registry.remove_source(args.source_id)
    return {"removed": args.source_id}


def _cmd_source_config(args: argparse.Namespace) -> dict[str, Any]:
    registry = _open_registry(args)
    src = registry.get_source(args.source_id)
    if src is None:
        raise CliError("NOT_FOUND", f"Source not found: {args.source_id}", exit_code=3)
    sdefs = {s.key: s for s in src.manifest.settings}
    updates: dict[str, Any] = {}
    if args.from_json:
        obj = _read_json_arg(args.from_json)
        if not isinstance(obj, dict):
            raise CliError("VALIDATION_ERROR", "--from-json must be a JSON object.", exit_code=2)
        updates.update(obj)
    if args.set_kv:
        updates.update(_parse_kv_pairs(args.set_kv))
    if updates:
        coerced: dict[str, Any] = {}
        for k, v in updates.items():
            sdef = sdefs.get(k)
            coerced[k] = _coerce_setting_value(sdef.type, v) if sdef else v
        registry.save_source_settings(args.source_id, coerced)
    refreshed = registry.get_source(args.source_id)
    assert refreshed is not None
    return _serialize_source(registry, refreshed)


def _cmd_source_test(args: argparse.Namespace) -> dict[str, Any]:
    registry = _open_registry(args)
    src = registry.get_source(args.source_id)
    if src is None:
        raise CliError("NOT_FOUND", f"Source not found: {args.source_id}", exit_code=3)
    action = "searchMetadata" if args.metadata else "searchLyrics"
    query = SearchQuery(
        title=args.title,
        artist=args.artist or "",
        artists=[args.artist] if args.artist else [],
        album=args.album or "",
        keyword=" ".join(p for p in (args.title, args.artist or "") if p).strip(),
    )
    settings = registry.get_effective_settings(src.manifest.id)
    with SourceRunner(proxy_url=_effective_proxy(args)) as runner:
        trace = runner.invoke(src, action, query.to_protocol_dict(), settings=settings)
    return trace.model_dump()


def _parse_fields_arg(raw: str | None) -> set[str] | None:
    if raw is None:
        return None
    fields = {part.strip() for part in raw.split(",") if part.strip()}
    if not fields:
        raise CliError("VALIDATION_ERROR", "--fields cannot be empty.", exit_code=2)
    unknown = sorted(fields - _SCRAPE_FIELDS_SET)
    if unknown:
        raise CliError("VALIDATION_ERROR", f"Unknown fields in --fields: {', '.join(unknown)}", exit_code=2)
    return fields


def _cmd_scrape_metadata(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    meta = _load_track_or_404(ws, args.track_id)
    registry = _open_registry(args)
    proxy = _effective_proxy(args)
    requested_fields = _parse_fields_arg(args.fields)

    title = (args.title if args.title is not None else meta.title).strip()
    artist = (args.artist or "").strip()
    album = (args.album or "").strip()
    query = SearchQuery(
        title=title,
        artist=artist,
        artists=[artist] if artist else [],
        album=album,
        duration_ms=meta.source.duration_ms,
        keyword=" ".join(p for p in (title, artist) if p).strip(),
    )

    with SourceRunner(proxy_url=proxy) as runner:
        cands, traces = search_metadata_multi(registry, runner, query, source_ids=args.source)
        if not artist and meta.artists:
            rank_q = SearchQuery(
                title=title,
                artist=meta.artists[0],
                artists=list(meta.artists),
                album=album,
                duration_ms=meta.source.duration_ms,
                keyword=title,
            )
            for c in cands:
                c.score = score_candidate(rank_q, c.title, c.artists, c.album, c.duration_ms)
            cands.sort(key=lambda c: c.score, reverse=True)

        if not args.apply:
            shown = cands[: max(0, args.limit)]
            return {
                "track_id": meta.track_id,
                "applied": False,
                "candidates": [
                    {
                        "index": i,
                        **c.model_dump(),
                        "diff": [dataclasses.asdict(d) for d in compute_metadata_diff(meta, c)],
                    }
                    for i, c in enumerate(shown, start=1)
                ],
                "traces": [_compact_trace(t) for t in traces],
            }

        if args.pick < 1 or args.pick > len(cands):
            raise CliError("NOT_FOUND", f"Candidate index {args.pick} out of range (found {len(cands)}).", exit_code=3)
        chosen, detail_trace = fetch_metadata_detail(registry, runner, cands[args.pick - 1])
        if detail_trace is not None:
            traces.append(detail_trace)

    diffs = compute_metadata_diff(meta, chosen)
    if requested_fields is not None:
        selected = {d.field for d in diffs if d.field in requested_fields and d.has_candidate_value}
    elif args.overwrite:
        selected = {d.field for d in diffs if d.has_candidate_value}
    else:
        selected = {d.field for d in diffs if d.default_checked}

    cover_bytes: bytes | None = None
    if "cover" in selected and chosen.cover_url:
        cover_bytes = download_cover_bytes(chosen.cover_url, headers=chosen.cover_headers, proxy_url=proxy)
    updated = apply_metadata_fields(ws, meta, chosen, selected, cover_bytes=cover_bytes)
    return {
        "track_id": meta.track_id,
        "applied": True,
        "picked": args.pick,
        "applied_fields": sorted(selected),
        "meta": updated.model_dump(),
        "traces": [_compact_trace(t) for t in traces],
    }


def _cmd_scrape_lyrics(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    meta = _load_track_or_404(ws, args.track_id)
    registry = _open_registry(args)
    proxy = _effective_proxy(args)

    title = (args.title if args.title is not None else meta.title).strip()
    artist = (args.artist or "").strip()
    album = (args.album or "").strip()
    query = SearchQuery(
        title=title,
        artist=artist,
        artists=[artist] if artist else [],
        album=album,
        duration_ms=meta.source.duration_ms,
        keyword=" ".join(p for p in (title, artist) if p).strip(),
    )

    with SourceRunner(proxy_url=proxy) as runner:
        cands, traces = search_lyrics_multi(registry, runner, query, source_ids=args.source)
        if not artist and meta.artists:
            rank_q = SearchQuery(
                title=title,
                artist=meta.artists[0],
                artists=list(meta.artists),
                album=album,
                duration_ms=meta.source.duration_ms,
                keyword=title,
            )
            for c in cands:
                c.score = score_candidate(rank_q, c.title, c.artists, c.album, c.duration_ms)
            cands.sort(key=lambda c: (c.score, 1 if c.has_synced else 0), reverse=True)

        if not args.apply:
            shown = cands[: max(0, args.limit)]
            return {
                "track_id": meta.track_id,
                "applied": False,
                "candidates": [{"index": i, **c.model_dump()} for i, c in enumerate(shown, start=1)],
                "traces": [_compact_trace(t) for t in traces],
            }

        if args.pick < 1 or args.pick > len(cands):
            raise CliError("NOT_FOUND", f"Lyrics candidate index {args.pick} out of range (found {len(cands)}).", exit_code=3)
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
    return {
        "track_id": meta.track_id,
        "applied": True,
        "picked": args.pick,
        "line_count": len(doc.lines),
        "lyrics": doc.model_dump(),
        "traces": [_compact_trace(t) for t in traces],
    }


def _cmd_scrape_batch(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    track_ids = _resolve_track_ids(
        ws,
        args.track_ids,
        all_tracks=args.all,
        folder_id=args.folder,
        view=args.view,
    )
    registry = _open_registry(args)
    proxy = _effective_proxy(args)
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

    err_traces = [_compact_trace(t) for t in traces if not t.ok]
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
        out["traces"] = [_compact_trace(t) for t in traces]
    if apply_summary is not None:
        out["apply_summary"] = apply_summary
    return out


def _cmd_export_profiles(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    if args.save_json:
        profile = ExportProfile.model_validate(_read_json_arg(args.save_json))
        ws.upsert_profile(profile)
    if args.delete:
        ws.delete_profile(args.delete)
    return {"profiles": [p.model_dump() for p in ws.load_config().export_profiles]}


def _cmd_export_run(args: argparse.Namespace) -> dict[str, Any]:
    ws = _open_workspace(args, sync=False)
    profile = ws.get_profile(args.profile)
    track_ids = _resolve_track_ids(
        ws,
        args.track_ids,
        all_tracks=args.all,
        folder_id=args.folder,
        view=args.view,
        exclude_missing=not bool(args.track_ids),
    )
    if args.dry_run:
        cfg = ws.load_config()
        source_names = {s.id: s.name for s in cfg.sources}
        actions = []
        for tid in track_ids:
            meta = _load_track_or_404(ws, tid)
            src_name = source_names.get(meta.source.source_id, meta.source.source_id)
            out_path = render_export_path(meta, src_name, profile, ws.root)
            actions.append({"track_id": tid, "title": meta.title, "output": str(out_path.resolve())})
        return {"profile_id": profile.id, "dry_run": True, "count": len(actions), "actions": actions}
    return export_tracks(ws, track_ids, profile_id=profile.id, force=bool(args.force))


def _build_parser() -> _JsonArgumentParser:
    parser = _JsonArgumentParser(
        prog="music-vault",
        description="AI-first JSON CLI for music-vault. Use `music-vault gui` to launch the desktop GUI.",
    )
    parser.add_argument("--workspace", help="Override workspace directory.")
    parser.add_argument("--cache-db", help="Override local SQLite cache DB path.")
    parser.add_argument("--sources-dir", help="Override external sources directory.")
    parser.add_argument("--proxy", help="Override HTTP/SOCKS proxy URL.")

    sub = parser.add_subparsers(dest="command")

    # gui / status / schema
    p = sub.add_parser("gui", help="Launch the desktop GUI.")
    p.set_defaults(handler=_cmd_gui, no_json=True)

    p = sub.add_parser("status", help="Show workspace summary and track counts.")
    p.set_defaults(handler=_cmd_status)

    p = sub.add_parser("schema", help="Print JSON Schema for complex inputs.")
    p.add_argument("target", choices=_SCHEMA_TARGETS)
    p.set_defaults(handler=_cmd_schema)

    # config
    p_cfg = sub.add_parser("config", help="View or update app/workspace configuration.")
    sub_cfg = p_cfg.add_subparsers(dest="subcommand", required=True)
    sub_cfg.add_parser("show", help="Show effective configuration.").set_defaults(handler=_cmd_config_show)
    p = sub_cfg.add_parser("set", help="Update configuration (pass '' to clear optional field).")
    p.add_argument("--workspace-dir", dest="workspace_dir")
    p.add_argument("--proxy")
    p.add_argument("--ffmpeg")
    p.set_defaults(handler=_cmd_config_set)

    # folder (local read-only directory sources)
    p_fld = sub.add_parser("folder", help="Manage read-only local music directories.")
    sub_fld = p_fld.add_subparsers(dest="subcommand", required=True)
    sub_fld.add_parser("list", help="List configured folders.").set_defaults(handler=_cmd_folder_list)
    p = sub_fld.add_parser("add", help="Add a read-only music directory.")
    p.add_argument("path")
    p.add_argument("--name")
    p.add_argument("--recursive", action="store_true")
    p.set_defaults(handler=_cmd_folder_add)
    p = sub_fld.add_parser("remove", help="Remove a folder configuration (keeps track metadata).")
    p.add_argument("folder_id")
    p.set_defaults(handler=_cmd_folder_remove)
    p = sub_fld.add_parser("scan", help="Synchronously scan folder(s) into the workspace.")
    p.add_argument("folder_id", nargs="?")
    p.add_argument("--all", action="store_true")
    p.set_defaults(handler=_cmd_folder_scan)

    # track
    p_trk = sub.add_parser("track", help="Query and edit tracks, covers, and lyrics.")
    sub_trk = p_trk.add_subparsers(dest="subcommand", required=True)

    p = sub_trk.add_parser("list", help="List tracks with optional filters and pagination.")
    p.add_argument("--view", choices=_VIEW_CHOICES, default="all")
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

    # source (online scraper plugins)
    p_src = sub.add_parser("source", help="Manage online scraper plugins (source.json).")
    sub_src = p_src.add_subparsers(dest="subcommand", required=True)
    p = sub_src.add_parser("list", help="List installed sources (secret values masked).")
    p.add_argument("--capability", choices=("metadata", "lyrics"))
    p.add_argument("--enabled-only", action="store_true")
    p.set_defaults(handler=_cmd_source_list)
    p = sub_src.add_parser("enable", help="Enable a source.")
    p.add_argument("source_id")
    p.set_defaults(handler=lambda a: _cmd_source_toggle(a, True))
    p = sub_src.add_parser("disable", help="Disable a source.")
    p.add_argument("source_id")
    p.set_defaults(handler=lambda a: _cmd_source_toggle(a, False))
    p = sub_src.add_parser("add", help="Import or link a local source directory.")
    p.add_argument("dir")
    p.add_argument("--link", action="store_true")
    p.set_defaults(handler=_cmd_source_add)
    p = sub_src.add_parser("remove", help="Remove an external source.")
    p.add_argument("source_id")
    p.set_defaults(handler=_cmd_source_remove)
    p = sub_src.add_parser("config", help="View or update source settings (secrets masked).")
    p.add_argument("source_id")
    p.add_argument("--set", action="append", dest="set_kv", help="KEY=VALUE")
    p.add_argument("--from-json", dest="from_json")
    p.set_defaults(handler=_cmd_source_config)
    p = sub_src.add_parser("test", help="Run a diagnostic query against one source.")
    p.add_argument("source_id")
    grp = p.add_mutually_exclusive_group(required=True)
    grp.add_argument("--metadata", action="store_true")
    grp.add_argument("--lyrics", action="store_true")
    p.add_argument("--title", required=True)
    p.add_argument("--artist")
    p.add_argument("--album")
    p.set_defaults(handler=_cmd_source_test)

    # scrape
    p_scr = sub.add_parser("scrape", help="Online scraping (read-only preview by default; pass --apply to write).")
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
    p.add_argument("--merge-translations", action="store_true")
    p.add_argument("--overwrite", action="store_true")
    p.set_defaults(handler=_cmd_scrape_lyrics)

    p = sub_scr.add_parser("batch", help="Safe fill-empty-only batch scraping preview/apply.")
    p.add_argument("track_ids", nargs="*")
    p.add_argument("--all", action="store_true")
    p.add_argument("--folder")
    p.add_argument("--view", choices=_BATCH_VIEW_CHOICES, default="all")
    p.add_argument("--no-metadata", action="store_true")
    p.add_argument("--no-cover", action="store_true")
    p.add_argument("--no-lyrics", action="store_true")
    p.add_argument("--min-confidence", type=float, default=0.65)
    p.add_argument("--include-traces", action="store_true")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(handler=_cmd_scrape_batch)

    # export
    p_exp = sub.add_parser("export", help="Manage export profiles and run incremental exports.")
    sub_exp = p_exp.add_subparsers(dest="subcommand", required=True)
    p = sub_exp.add_parser("profiles", help="List, upsert, or delete export profiles.")
    p.add_argument("--save-json", dest="save_json", help="ExportProfile JSON file or '-' (run `schema export-profile`).")
    p.add_argument("--delete")
    p.set_defaults(handler=_cmd_export_profiles)
    p = sub_exp.add_parser("run", help="Export tracks incrementally using an export profile.")
    p.add_argument("--profile", required=True)
    p.add_argument("track_ids", nargs="*")
    p.add_argument("--all", action="store_true")
    p.add_argument("--folder")
    p.add_argument("--view", choices=_BATCH_VIEW_CHOICES, default="all")
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_export_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdio()
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
        if not getattr(args, "command", None):
            parser.print_help()
            return 0
        handler = getattr(args, "handler")
        result = handler(args)
        if not getattr(args, "no_json", False):
            _emit_json(result)
        return 0
    except CliError as exc:
        _emit_error(exc.code, exc.message)
        return exc.exit_code
    except KeyError as exc:
        _emit_error("NOT_FOUND", str(exc).strip("'\""))
        return 3
    except (ValidationError, ValueError) as exc:
        _emit_error("VALIDATION_ERROR", str(exc))
        return 2
    except Exception as exc:
        _emit_error("RUNTIME_ERROR", str(exc))
        return 1
