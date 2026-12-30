"""Local crash log for unhandled GUI exceptions."""

import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType

from .. import __version__
from ..storage.paths import get_local_cache_dir


def record_failure(
    kind: type[BaseException], exc: BaseException | None, tb: TracebackType | None
) -> Path | None:
    try:
        directory = get_local_cache_dir() / "logs"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / "errors.log"
        if path.exists() and path.stat().st_size >= 256 * 1024:
            path.replace(directory / "errors.previous.log")
        with path.open("a", encoding="utf-8") as log:
            print(f"--- {datetime.now(UTC).isoformat()} | {__version__} | {sys.platform} ---", file=log)
            if exc is not None:
                log.writelines(traceback.format_exception(kind, exc, tb))
            else:
                print(kind.__name__, file=log)
        return path
    except OSError:
        return None
