"""CLI commands for online scraper plugins (source.json)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from ..sources.models import InstalledSource, SearchQuery
from ..sources.registry import SourceRegistry
from ..sources.runner import SourceRunner
from .common import (
    CliError,
    effective_proxy,
    open_registry,
    parse_kv_pairs,
    read_json_arg,
)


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


def _cmd_source_list(args: argparse.Namespace) -> dict[str, Any]:
    registry = open_registry(args)
    sources = registry.list_sources(capability=args.capability, enabled_only=bool(args.enabled_only))
    return {"sources": [_serialize_source(registry, s) for s in sources]}


def _cmd_source_toggle(args: argparse.Namespace, enabled: bool) -> dict[str, Any]:
    registry = open_registry(args)
    if registry.get_source(args.source_id) is None:
        raise CliError("NOT_FOUND", f"Source not found: {args.source_id}", exit_code=3)
    registry.set_enabled(args.source_id, enabled)
    src = registry.get_source(args.source_id)
    assert src is not None
    return _serialize_source(registry, src)


def _cmd_source_add(args: argparse.Namespace) -> dict[str, Any]:
    registry = open_registry(args)
    src = registry.import_source_dir(Path(args.dir), link_only=bool(args.link))
    return _serialize_source(registry, src)


def _cmd_source_remove(args: argparse.Namespace) -> dict[str, Any]:
    registry = open_registry(args)
    if registry.get_source(args.source_id) is None:
        raise CliError("NOT_FOUND", f"Source not found: {args.source_id}", exit_code=3)
    registry.remove_source(args.source_id)
    return {"removed": args.source_id}


def _cmd_source_config(args: argparse.Namespace) -> dict[str, Any]:
    registry = open_registry(args)
    src = registry.get_source(args.source_id)
    if src is None:
        raise CliError("NOT_FOUND", f"Source not found: {args.source_id}", exit_code=3)
    sdefs = {s.key: s for s in src.manifest.settings}
    updates: dict[str, Any] = {}
    if args.from_json:
        obj = read_json_arg(args.from_json)
        if not isinstance(obj, dict):
            raise CliError("VALIDATION_ERROR", "--from-json must be a JSON object.", exit_code=2)
        updates.update(obj)
    if args.set_kv:
        updates.update(parse_kv_pairs(args.set_kv))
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
    registry = open_registry(args)
    src = registry.get_source(args.source_id)
    if src is None:
        raise CliError("NOT_FOUND", f"Source not found: {args.source_id}", exit_code=3)
    action = "searchMetadata" if args.metadata else "searchLyrics"
    query = SearchQuery(
        title=args.title,
        artist=args.artist or "",
        artists=[args.artist] if args.artist else [],
        album=args.album or "",
        duration_ms=args.duration_ms,
        keyword=" ".join(p for p in (args.title, args.artist or "") if p).strip(),
    )
    settings = registry.get_effective_settings(src.manifest.id)
    with SourceRunner(proxy_url=effective_proxy(args)) as runner:
        trace = runner.invoke(src, action, query.to_protocol_dict(), settings=settings)
    dumped = trace.model_dump()
    if args.compact and isinstance(dumped.get("result"), list):
        dumped["result"] = [
            {k: v for k, v in item.items() if k != "extra"} if isinstance(item, dict) else item
            for item in dumped["result"]
        ]
    return dumped


def register(sub: Any) -> None:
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
    p.add_argument("--duration-ms", type=int, dest="duration_ms")
    p.add_argument("--compact", action="store_true", help="Strip raw extra payloads from result items.")
    p.set_defaults(handler=_cmd_source_test)
