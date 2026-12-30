"""CLI commands for export profiles and incremental exports."""

from __future__ import annotations

import argparse
from typing import Any

from ..audio.exporter import export_tracks, render_export_path
from ..domain.models import ExportProfile
from .common import (
    BATCH_VIEW_CHOICES,
    load_track_or_404,
    open_workspace,
    read_json_arg,
    resolve_track_ids,
)


def _cmd_export_profiles(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    if args.save_json:
        profile = ExportProfile.model_validate(read_json_arg(args.save_json))
        ws.upsert_profile(profile)
    if args.delete:
        ws.delete_profile(args.delete)
    return {"profiles": [p.model_dump() for p in ws.load_config().export_profiles]}


def _cmd_export_run(args: argparse.Namespace) -> dict[str, Any]:
    ws = open_workspace(args, sync=False)
    profile = ws.get_profile(args.profile)
    track_ids = resolve_track_ids(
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
            meta = load_track_or_404(ws, tid)
            src_name = source_names.get(meta.source.source_id, meta.source.source_id)
            out_path = render_export_path(meta, src_name, profile, ws.root)
            actions.append({"track_id": tid, "title": meta.title, "output": str(out_path.resolve())})
        return {"profile_id": profile.id, "dry_run": True, "count": len(actions), "actions": actions}
    return export_tracks(ws, track_ids, profile_id=profile.id, force=bool(args.force))


def register(sub: Any) -> None:
    p_exp = sub.add_parser("export", help="Manage export profiles and run incremental exports.")
    sub_exp = p_exp.add_subparsers(dest="subcommand", required=True)
    p = sub_exp.add_parser("profiles", help="List, upsert, or delete export profiles.")
    p.add_argument(
        "--save-json", dest="save_json", help="ExportProfile JSON file or '-' (run `schema export-profile`)."
    )
    p.add_argument("--delete")
    p.set_defaults(handler=_cmd_export_profiles)
    p = sub_exp.add_parser("run", help="Export tracks incrementally using an export profile.")
    p.add_argument("--profile", required=True)
    p.add_argument("track_ids", nargs="*")
    p.add_argument("--all", action="store_true")
    p.add_argument("--folder")
    p.add_argument("--view", choices=BATCH_VIEW_CHOICES, default="all")
    p.add_argument("--force", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(handler=_cmd_export_run)
