"""CLI commands for gui, status, schema, config, and local folders."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from ..domain.models import ExportProfile, LyricsDocument, LyricsPatch, TrackMeta
from ..storage.paths import load_app_settings, save_app_settings
from ..storage.scanner import scan_all_sources, scan_source
from .common import (
    EDITABLE_META_SET,
    SCHEMA_TARGETS,
    CliError,
    effective_proxy,
    open_workspace,
)


def _cmd_gui(_args: argparse.Namespace) -> None:
    from ..ui.app import main as gui_main

    gui_main()


def _cmd_status(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=True)
    cfg = ws.load_config()
    counts = ws.ensure_cache().get_counts(ws.workspace_key)
    return {
        "workspace": str(ws.root),
        "proxy_url": effective_proxy(args),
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
                "lang": "Optional ISO 639-1/2 code (e.g. 'ja', 'zh', 'en'); mapped to ID3 USLT language on MP3 export.",
                "ruby_syntax": "Use {base|reading}, e.g. '{漢字|かんじ}の{歌|うた}'. strip_ruby(ruby) must strictly equal line.text.",
                "words": "Optional timed word spans for ELRC/TTML export; start_ms must be non-decreasing and ''.join(w.text) must equal line.text.",
            },
        }
    if args.target == "lyrics-patch":
        return {
            "target": "lyrics-patch",
            "schema": LyricsPatch.model_json_schema(),
            "notes": {
                "matching": "Locate each line by 0-based 'index' and/or 'start_ms'. Ambiguous duplicate start_ms must use 'index'.",
                "clear_semantics": "Omitted fields stay untouched. Pass ruby: null/'' to clear ruby, words: null/[] to clear word timings, translations: {'zh': null/''} to delete a language.",
            },
        }
    if args.target == "track-patch":
        full = TrackMeta.model_json_schema()
        props = {k: v for k, v in full.get("properties", {}).items() if k in EDITABLE_META_SET}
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
        "notes": {
            "lyrics_axes": (
                "Orthogonal options: lyrics_mode ('embed'|'sidecar'|'both'|'none'), "
                "lyrics_format ('lrc'|'elrc'|'ttml'), "
                "lyrics_layout ('same_ts'|'inline'), lyrics_include_translation (bool), "
                "lyrics_translation_lang (str), lyrics_ruby_mode ('none'|'inline'|'separate_line'|'reading_only'), "
                "lyrics_ruby_template (uses {base} and {reading}, default '{base}({reading})')."
            ),
        },
    }


def _cmd_config_show(args: argparse.Namespace) -> dict[str, Any]:
    settings = load_app_settings()
    ws = open_workspace(args, sync=False)
    cfg = ws.load_config()
    return {
        "workspace_dir": settings.workspace_dir,
        "effective_workspace_dir": str(ws.root),
        "proxy_url": settings.proxy_url,
        "workspace_name": cfg.name,
        "ffmpeg_path": cfg.ffmpeg_path,
    }


def _cmd_config_set(args: argparse.Namespace) -> dict[str, Any]:
    if (
        args.workspace
        and (args.workspace_dir is not None or args.proxy is not None)
        and not args.allow_global
    ):
        raise CliError(
            "VALIDATION_ERROR",
            "Refusing to modify global app settings (--workspace-dir / --proxy) while --workspace override is active; pass --global to confirm.",
            exit_code=2,
        )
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

    ws = open_workspace(args, sync=False)
    if args.ffmpeg is not None:
        cfg = ws.load_config()
        cfg.ffmpeg_path = args.ffmpeg.strip() or None
        ws.save_config(cfg)
    return _cmd_config_show(args)


def _cmd_folder_list(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=True)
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
    ws = open_workspace(args, sync=False)
    src = ws.add_source(name=args.name or "", path=path, recursive=bool(args.recursive))
    return src.model_dump()


def _cmd_folder_remove(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    if ws.get_source(args.folder_id) is None:
        raise CliError("NOT_FOUND", f"Folder not found: {args.folder_id}", exit_code=3)
    ws.remove_source(args.folder_id)
    return {"removed": args.folder_id}


def _cmd_folder_scan(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    if args.all:
        results = scan_all_sources(ws)
    elif args.folder_id:
        results = [scan_source(ws, args.folder_id)]
    else:
        raise CliError("USAGE_ERROR", "Provide a folder_id or pass --all.", exit_code=2)
    return {"results": [r.model_dump() for r in results]}


def register(sub: Any) -> None:
    p = sub.add_parser("gui", help="Launch the desktop GUI.")
    p.set_defaults(handler=_cmd_gui, no_json=True)

    p = sub.add_parser("status", help="Show workspace summary and track counts.")
    p.set_defaults(handler=_cmd_status)

    p = sub.add_parser("schema", help="Print JSON Schema for complex inputs.")
    p.add_argument("target", choices=SCHEMA_TARGETS)
    p.set_defaults(handler=_cmd_schema)

    p_cfg = sub.add_parser("config", help="View or update app/workspace configuration.")
    sub_cfg = p_cfg.add_subparsers(dest="subcommand", required=True)
    sub_cfg.add_parser("show", help="Show effective configuration.").set_defaults(handler=_cmd_config_show)
    p = sub_cfg.add_parser("set", help="Update configuration (pass '' to clear optional field).")
    p.add_argument("--workspace-dir", dest="workspace_dir")
    p.add_argument("--proxy")
    p.add_argument("--ffmpeg")
    p.add_argument(
        "--global",
        action="store_true",
        dest="allow_global",
        help="Allow modifying global user settings even when --workspace override is active.",
    )
    p.set_defaults(handler=_cmd_config_set)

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
