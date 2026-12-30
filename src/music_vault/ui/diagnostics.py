"""Local diagnostics log for unhandled GUI exceptions and operational errors."""

import sys
import traceback
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType

from .. import __version__
from ..storage.paths import get_local_cache_dir

_MAX_LOG_BYTES = 256 * 1024


def _prepare_log_path() -> Path:
    directory = get_local_cache_dir() / "logs"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "errors.log"
    if path.exists() and path.stat().st_size >= _MAX_LOG_BYTES:
        path.replace(directory / "errors.previous.log")
    return path


def record_failure(
    kind: type[BaseException], exc: BaseException | None, tb: TracebackType | None
) -> Path | None:
    try:
        path = _prepare_log_path()
        with path.open("a", encoding="utf-8") as log:
            print(f"--- {datetime.now(UTC).isoformat()} | {__version__} | {sys.platform} ---", file=log)
            if exc is not None:
                log.writelines(traceback.format_exception(kind, exc, tb))
            else:
                print(kind.__name__, file=log)
        return path
    except OSError:
        return None


def record_errors(
    category: str,
    entries: Sequence[tuple[str, str]],
    summary: str = "",
) -> Path | None:
    """Append structured operational errors (scan, export, scrape) to errors.log."""
    if not entries:
        return None
    try:
        path = _prepare_log_path()
        suffix = f" {summary}" if summary else ""
        with path.open("a", encoding="utf-8") as log:
            print(
                f"--- {datetime.now(UTC).isoformat()} | {__version__} | {sys.platform} | [{category}]{suffix} ---",
                file=log,
            )
            for target, message in entries:
                print(f"{target}: {message}", file=log)
        return path
    except OSError:
        return None
