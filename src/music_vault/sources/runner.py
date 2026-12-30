"""Unified subprocess JSON Lines executor for built-in and external sources."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from typing import Any

from music_vault import __version__

from .models import InstalledSource, SourceExecutionTrace

APP_USER_AGENT = f"music-vault/{__version__} (https://github.com/Cricarvbnm/music-vault)"


class _PersistentProcess:
    """Manages a single source subprocess with continuous stderr draining."""

    def __init__(self, proc: subprocess.Popen[str]) -> None:
        self.proc = proc
        self.lock = threading.Lock()
        self.stderr_lock = threading.Condition()
        self.stderr_lines: deque[str] = deque(maxlen=500)
        self._stderr_total = 0
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()

    def _drain_stderr(self) -> None:
        if self.proc.stderr is None:
            return
        try:
            for raw in self.proc.stderr:
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                with self.stderr_lock:
                    self.stderr_lines.append(line)
                    self._stderr_total += 1
                    self.stderr_lock.notify_all()
        except Exception:
            pass

    def stderr_mark(self) -> int:
        with self.stderr_lock:
            return self._stderr_total

    def stderr_since(self, mark: int, *, wait: bool = False) -> list[str]:
        with self.stderr_lock:
            # stdout and stderr drain independently. Bound the wait for quiet sources.
            if wait:
                self.stderr_lock.wait_for(lambda: self._stderr_total > mark, timeout=0.02)
            delta = self._stderr_total - mark
            if delta <= 0:
                return []
            if delta >= len(self.stderr_lines):
                return list(self.stderr_lines)
            return list(self.stderr_lines)[-delta:]

    def is_alive(self) -> bool:
        return self.proc.poll() is None

    def terminate_safely(self) -> None:
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
        except Exception:
            pass
        if self.proc.poll() is None:
            try:
                self.proc.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                try:
                    self.proc.kill()
                    self.proc.wait(timeout=2.0)
                except Exception:
                    pass
        if self._stderr_thread.is_alive():
            self._stderr_thread.join(timeout=0.2)

    def kill_immediately(self) -> None:
        try:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=2.0)
        except Exception:
            pass
        if self._stderr_thread.is_alive():
            self._stderr_thread.join(timeout=0.2)


class SourceRunner:
    """Executes source actions via JSON Lines over stdin/stdout with process isolation."""

    def __init__(self, proxy_url: str = "", user_agent: str = APP_USER_AGENT) -> None:
        self.proxy_url = proxy_url.strip()
        self.user_agent = user_agent
        self._sessions: dict[str, _PersistentProcess] = {}
        self._sessions_lock = threading.Lock()
        self._rate_locks: dict[str, threading.Lock] = {}
        self._last_call_ts: dict[str, float] = {}

    def __enter__(self) -> SourceRunner:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close_all()

    def _build_command(self, installed: InstalledSource) -> list[str]:
        src_dir = str(installed.source_dir)
        expanded: list[str] = []
        for part in installed.manifest.command:
            expanded.append(part.replace("{python}", sys.executable).replace("{source_dir}", src_dir))
        return expanded

    def _build_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if self.proxy_url:
            env["HTTP_PROXY"] = self.proxy_url
            env["HTTPS_PROXY"] = self.proxy_url
            env["ALL_PROXY"] = self.proxy_url
            env["http_proxy"] = self.proxy_url
            env["https_proxy"] = self.proxy_url
            env["all_proxy"] = self.proxy_url
        return env

    def _spawn(self, installed: InstalledSource) -> _PersistentProcess:
        cmd = self._build_command(installed)
        kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "cwd": str(installed.source_dir),
            "env": self._build_env(),
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        proc = subprocess.Popen(cmd, **kwargs)
        return _PersistentProcess(proc)

    def _get_or_spawn_persistent(self, installed: InstalledSource) -> _PersistentProcess:
        sid = installed.manifest.id
        with self._sessions_lock:
            existing = self._sessions.get(sid)
            if existing is not None and existing.is_alive():
                return existing
            if existing is not None:
                existing.kill_immediately()
            session = self._spawn(installed)
            self._sessions[sid] = session
            return session

    def _discard_session(self, sid: str, session: _PersistentProcess) -> None:
        with self._sessions_lock:
            if self._sessions.get(sid) is session:
                self._sessions.pop(sid, None)
        session.kill_immediately()

    def _wait_rate_limit(
        self,
        source_id: str,
        rate_limit_ms: int,
        cancel_event: threading.Event | None,
    ) -> bool:
        if rate_limit_ms <= 0:
            return True
        with self._sessions_lock:
            lock = self._rate_locks.setdefault(source_id, threading.Lock())
        with lock:
            last = self._last_call_ts.get(source_id, 0.0)
            now = time.monotonic()
            remaining = (rate_limit_ms / 1000.0) - (now - last)
            while remaining > 0:
                if cancel_event is not None and cancel_event.is_set():
                    return False
                step = min(remaining, 0.05)
                time.sleep(step)
                remaining -= step
            self._last_call_ts[source_id] = time.monotonic()
        return True

    def _read_line_with_timeout(
        self,
        session: _PersistentProcess,
        timeout_sec: float,
        cancel_event: threading.Event | None,
    ) -> tuple[str | None, str]:
        """Return (line, status) where status is 'ok', 'eof', 'timeout', or 'cancelled'."""
        box: dict[str, str | None] = {"line": None}
        done = threading.Event()

        def _reader() -> None:
            try:
                assert session.proc.stdout is not None
                box["line"] = session.proc.stdout.readline()
            except Exception:
                box["line"] = ""
            finally:
                done.set()

        t = threading.Thread(target=_reader, daemon=True)
        t.start()
        deadline = time.monotonic() + max(0.1, timeout_sec)
        while not done.is_set():
            if cancel_event is not None and cancel_event.is_set():
                return None, "cancelled"
            if time.monotonic() >= deadline:
                return None, "timeout"
            done.wait(timeout=0.05)

        line = box.get("line")
        if not line:
            return None, "eof"
        return line, "ok"

    @staticmethod
    def _error_trace(
        source_id: str,
        action: str,
        elapsed_ms: int,
        error_code: str,
        error_message: str,
        stderr_logs: list[str] | None = None,
    ) -> SourceExecutionTrace:
        return SourceExecutionTrace(
            source_id=source_id,
            action=action,
            ok=False,
            elapsed_ms=elapsed_ms,
            error_code=error_code,
            error_message=error_message,
            stderr_logs=stderr_logs or [],
        )

    def _abort_session(
        self,
        source_id: str,
        session: _PersistentProcess,
        *,
        persistent: bool,
        graceful: bool = False,
    ) -> None:
        if persistent:
            self._discard_session(source_id, session)
        elif graceful:
            session.terminate_safely()
        else:
            session.kill_immediately()

    def _exchange_line(
        self,
        source_id: str,
        action: str,
        session: _PersistentProcess,
        raw_req: str,
        *,
        persistent: bool,
        eff_timeout: float,
        started: float,
        cancel_event: threading.Event | None,
    ) -> tuple[str | None, list[str], int, SourceExecutionTrace | None]:
        with session.lock:
            stderr_mark = session.stderr_mark()
            try:
                assert session.proc.stdin is not None
                session.proc.stdin.write(raw_req)
                session.proc.stdin.flush()
            except Exception as exc:
                logs = session.stderr_since(stderr_mark)
                self._abort_session(source_id, session, persistent=persistent)
                elapsed_ms = int((time.monotonic() - started) * 1000)
                return (
                    None,
                    logs,
                    elapsed_ms,
                    self._error_trace(source_id, action, elapsed_ms, "WRITE_ERROR", str(exc), logs),
                )

            line, status = self._read_line_with_timeout(session, eff_timeout, cancel_event)
            elapsed_ms = int((time.monotonic() - started) * 1000)

            if status in ("timeout", "cancelled", "eof") or line is None:
                self._abort_session(source_id, session, persistent=persistent, graceful=(status == "eof"))
                logs = session.stderr_since(stderr_mark)
                err_map = {
                    "timeout": ("TIMEOUT", f"Source '{source_id}' timed out after {eff_timeout:.1f}s."),
                    "cancelled": ("CANCELLED", "Operation cancelled."),
                    "eof": ("EOF", "Source exited without returning a JSON response line."),
                }
                code, msg = err_map.get(
                    status, ("EOF", "Source exited without returning a JSON response line.")
                )
                return (
                    None,
                    logs,
                    elapsed_ms,
                    self._error_trace(source_id, action, elapsed_ms, code, msg, logs),
                )

            # For one-shot sources, close cleanly after receiving response
            if not persistent:
                session.terminate_safely()
            logs = session.stderr_since(stderr_mark, wait=persistent)
            return line, logs, elapsed_ms, None

    def _parse_response(
        self,
        source_id: str,
        action: str,
        line: str,
        elapsed_ms: int,
        logs: list[str],
        *,
        persistent: bool,
        session: _PersistentProcess,
    ) -> SourceExecutionTrace:
        try:
            resp = json.loads(line.strip())
        except Exception as exc:
            if persistent:
                self._discard_session(source_id, session)
            return self._error_trace(
                source_id,
                action,
                elapsed_ms,
                "INVALID_JSON",
                f"Invalid JSON response: {exc} | raw={line[:200]!r}",
                logs,
            )

        if not isinstance(resp, dict):
            return self._error_trace(
                source_id, action, elapsed_ms, "INVALID_PROTOCOL", "Response must be a JSON object.", logs
            )

        if resp.get("ok"):
            return SourceExecutionTrace(
                source_id=source_id,
                action=action,
                ok=True,
                elapsed_ms=elapsed_ms,
                result=resp.get("result"),
                stderr_logs=logs,
            )

        err = resp.get("error") or {}
        if isinstance(err, str):
            err_code, err_msg = "SOURCE_ERROR", err
        else:
            err_code = str(err.get("code") or "SOURCE_ERROR")
            err_msg = str(err.get("message") or "Unknown source error")
        return self._error_trace(source_id, action, elapsed_ms, err_code, err_msg, logs)

    def invoke(
        self,
        installed: InstalledSource,
        action: str,
        payload: dict[str, Any],
        settings: dict[str, Any] | None = None,
        timeout_sec: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> SourceExecutionTrace:
        """Invoke a single JSON Lines action on the source subprocess."""
        sid = installed.manifest.id
        started = time.monotonic()
        eff_timeout = float(timeout_sec if timeout_sec is not None else installed.manifest.timeout_sec)

        if cancel_event is not None and cancel_event.is_set():
            return self._error_trace(sid, action, 0, "CANCELLED", "Operation cancelled before start.")

        if not self._wait_rate_limit(sid, installed.manifest.rate_limit_ms, cancel_event):
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return self._error_trace(
                sid, action, elapsed_ms, "CANCELLED", "Operation cancelled during rate-limit wait."
            )

        persistent = installed.manifest.persistent
        try:
            session = self._get_or_spawn_persistent(installed) if persistent else self._spawn(installed)
        except Exception as exc:
            elapsed_ms = int((time.monotonic() - started) * 1000)
            return self._error_trace(sid, action, elapsed_ms, "SPAWN_ERROR", str(exc))

        req_obj = {
            "id": f"req_{uuid.uuid4().hex[:8]}",
            "action": action,
            "payload": payload,
            "settings": dict(settings or {}),
            "context": {
                "proxyUrl": self.proxy_url,
                "userAgent": self.user_agent,
            },
        }
        raw_req = json.dumps(req_obj, ensure_ascii=False) + "\n"

        line, logs, elapsed_ms, err_trace = self._exchange_line(
            sid,
            action,
            session,
            raw_req,
            persistent=persistent,
            eff_timeout=eff_timeout,
            started=started,
            cancel_event=cancel_event,
        )
        if err_trace is not None or line is None:
            return err_trace or self._error_trace(sid, action, elapsed_ms, "EOF", "Empty response.", logs)

        return self._parse_response(
            sid, action, line, elapsed_ms, logs, persistent=persistent, session=session
        )

    def close_source(self, source_id: str) -> None:
        with self._sessions_lock:
            session = self._sessions.pop(source_id, None)
        if session is not None:
            session.terminate_safely()

    def close_all(self) -> None:
        with self._sessions_lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.terminate_safely()
