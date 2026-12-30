"""Background QThread worker with progress reporting."""

from __future__ import annotations

import traceback
from typing import Any, Callable

from PySide6.QtCore import QThread, Signal

from .diagnostics import record_failure


class WorkerThread(QThread):
    finished_ok = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int, str)

    def __init__(
        self,
        fn: Callable[..., Any],
        pass_progress: bool = False,
    ) -> None:
        super().__init__()
        self._fn = fn
        self._pass_progress = pass_progress

    def run(self) -> None:
        try:
            if self._pass_progress:
                res = self._fn(lambda cur, tot, msg: self.progress.emit(cur, tot, msg))
            else:
                res = self._fn()
            self.finished_ok.emit(res)
        except Exception as exc:
            record_failure(type(exc), exc, exc.__traceback__)
            self.failed.emit(f"{exc}\n\n{traceback.format_exc(limit=4)}")
