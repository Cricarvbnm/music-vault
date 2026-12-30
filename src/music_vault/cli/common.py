"""Shared CLI helpers, constants, error handling, and workspace/registry factories."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Never

from ..domain.models import TrackMeta
from ..sources.models import SourceExecutionTrace
from ..sources.registry import SourceRegistry
from ..storage.cache_db import LocalCacheDB
from ..storage.paths import load_app_settings
from ..storage.workspace import Workspace

EDITABLE_META_FIELDS = (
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
EDITABLE_META_SET = frozenset(EDITABLE_META_FIELDS)
SCRAPE_FIELDS_SET = frozenset(set(EDITABLE_META_FIELDS) - {"external_ids"} | {"cover"})
VIEW_CHOICES = ("all", "missing_cover", "missing_lyrics", "missing_source")
BATCH_VIEW_CHOICES = ("all", "missing_cover", "missing_lyrics")
SCHEMA_TARGETS = ("lyrics", "lyrics-patch", "track-patch", "export-profile")


class CliError(Exception):
    """Structured CLI error mapped to exit codes and stderr JSON."""

    def __init__(self, code: str, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise CliError("USAGE_ERROR", message, exit_code=2)


def configure_utf8_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except Exception:
                pass


def emit_json(data: Any) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def emit_error(code: str, message: str) -> None:
    payload = {"ok": False, "error": {"code": code, "message": message}}
    sys.stderr.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def read_json_arg(spec: str) -> Any:
    if spec == "-":
        raw = sys.stdin.read()
    else:
        path = Path(spec)
        if not path.is_file():
            raise CliError("VALIDATION_ERROR", f"JSON file not found: {spec}", exit_code=2)
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise CliError(
                "VALIDATION_ERROR", f"Failed to read JSON file {spec}: {exc}", exit_code=2
            ) from exc
    raw = raw.lstrip("\ufeff")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CliError("VALIDATION_ERROR", f"Invalid JSON: {exc}", exit_code=2) from exc


def parse_kv_pairs(items: list[str] | None) -> dict[str, str]:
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


def compact_trace(t: SourceExecutionTrace) -> dict[str, Any]:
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


def open_workspace(args: argparse.Namespace, sync: bool = False) -> Workspace:
    settings = load_app_settings()
    ws_dir = Path(args.workspace) if args.workspace else settings.effective_workspace_dir()
    cache_db = LocalCacheDB(Path(args.cache_db) if args.cache_db else None)
    ws = Workspace(ws_dir, cache_db=cache_db)
    if sync:
        ws.ensure_cache().sync_workspace(ws)
    return ws


def effective_proxy(args: argparse.Namespace) -> str:
    global_proxy = getattr(args, "global_proxy", None)
    if global_proxy is not None:
        return str(global_proxy).strip()
    return load_app_settings().proxy_url.strip()


def open_registry(args: argparse.Namespace) -> SourceRegistry:
    if args.sources_dir:
        sdir = Path(args.sources_dir)
        return SourceRegistry(sources_dir=sdir, secrets_path=sdir / "secrets.local.json")
    return SourceRegistry()


def load_track_or_404(ws: Workspace, track_id: str) -> TrackMeta:
    if not ws.track_meta_path(track_id).is_file():
        raise CliError("NOT_FOUND", f"Track not found: {track_id}", exit_code=3)
    return ws.load_track_meta(track_id)


def resolve_track_ids(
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
            load_track_or_404(ws, tid)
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
