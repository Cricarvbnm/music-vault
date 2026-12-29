"""Lean AI-first JSON CLI package for music-vault (zero extra deps, zero Qt imports)."""

from __future__ import annotations

import sys

from pydantic import ValidationError

from . import export, library, scrape, sources, track
from .common import CliError, JsonArgumentParser, configure_utf8_stdio, emit_error, emit_json

__all__ = ["CliError", "main"]

_HOISTED_VALUE_FLAGS = ("--workspace", "--cache-db", "--sources-dir")


def _hoist_global_options(argv: list[str]) -> list[str]:
    """Move override flags before the subcommand so callers can place them anywhere."""
    hoisted: list[str] = []
    rest: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--":
            rest.extend(argv[i:])
            break
        if tok in _HOISTED_VALUE_FLAGS and i + 1 < len(argv):
            hoisted.extend([tok, argv[i + 1]])
            i += 2
            continue
        if any(tok.startswith(f"{flag}=") for flag in _HOISTED_VALUE_FLAGS):
            hoisted.append(tok)
            i += 1
            continue
        rest.append(tok)
        i += 1
    return hoisted + rest


def _build_parser() -> JsonArgumentParser:
    parser = JsonArgumentParser(
        prog="music-vault",
        description="AI-first JSON CLI for music-vault. Use `music-vault gui` to launch the desktop GUI.",
    )
    parser.add_argument("--workspace", help="Override workspace directory.")
    parser.add_argument("--cache-db", help="Override local SQLite cache DB path.")
    parser.add_argument("--sources-dir", help="Override external sources directory.")
    parser.add_argument("--proxy", dest="global_proxy", help="Override HTTP/SOCKS proxy URL.")

    sub = parser.add_subparsers(dest="command")
    for mod in (library, track, sources, scrape, export):
        mod.register(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    parser = _build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        args = parser.parse_args(_hoist_global_options(raw_argv))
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
