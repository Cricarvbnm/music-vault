"""Lean AI-first JSON CLI package for music-vault (zero extra deps, zero Qt imports)."""

from __future__ import annotations

from pydantic import ValidationError

from . import export, library, scrape, sources, track
from .common import CliError, JsonArgumentParser, configure_utf8_stdio, emit_error, emit_json

__all__ = ["CliError", "main"]


def _build_parser() -> JsonArgumentParser:
    parser = JsonArgumentParser(
        prog="music-vault",
        description="AI-first JSON CLI for music-vault. Use `music-vault gui` to launch the desktop GUI.",
    )
    parser.add_argument("--workspace", help="Override workspace directory.")
    parser.add_argument("--cache-db", help="Override local SQLite cache DB path.")
    parser.add_argument("--sources-dir", help="Override external sources directory.")
    parser.add_argument("--proxy", help="Override HTTP/SOCKS proxy URL.")

    sub = parser.add_subparsers(dest="command")
    for mod in (library, track, sources, scrape, export):
        mod.register(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
        if not getattr(args, "command", None):
            parser.print_help()
            return 0
        handler = getattr(args, "handler")
        result = handler(args)
        if not getattr(args, "no_json", False):
            emit_json(result)
        return 0
    except CliError as exc:
        emit_error(exc.code, exc.message)
        return exc.exit_code
    except KeyError as exc:
        emit_error("NOT_FOUND", str(exc).strip("'\""))
        return 3
    except (ValidationError, ValueError) as exc:
        emit_error("VALIDATION_ERROR", str(exc))
        return 2
    except Exception as exc:
        emit_error("RUNTIME_ERROR", str(exc))
        return 1
