"""Reads Calendar, Reminders and Contacts through the optional signed helper.

Off unless APPLE_MCP_SIGNED_HELPER is on and the apple-mcp-helper package is installed. The
helper is one process that lives as long as this server. ``read`` returns None whenever the
helper has no answer, and the caller then uses the helper it always used. Nothing here can
show a permission prompt: only `apple-tools-mcp setup` asks for this helper's access.
"""

import atexit
import importlib.util
import json
import os
import selectors
import subprocess
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from apple_mcp_common.native import NativeHelperError

SWITCH = "APPLE_MCP_SIGNED_HELPER"
PACKAGE = "apple-mcp-helper"
PROTOCOL = 1  # protocolVersion in Helper.swift
APPS = {
    "list-calendar-calendars": "Calendar",
    "list-calendar-events": "Calendar",
    "get-calendar-event": "Calendar",
    "get-calendar-events": "Calendar",
    "list-reminder-lists": "Reminders",
    "list-reminders": "Reminders",
    "get-reminder": "Reminders",
    "list_contacts": "Contacts",
    "search_contacts": "Contacts",
    "lookup_handles": "Contacts",
    "get_contact": "Contacts",
}
READ_SECONDS = 20
RETRY_SECONDS = 60
_WHOLE_HELPER = "helper"
_PROBLEMS = {
    "not_installed": f"the {PACKAGE} package is not installed next to this server",
    "wrong_version": f"the installed {PACKAGE} does not match this server. Update both",
    "not_started": "it did not start",
    "stopped": "it stopped while answering",
    "timeout": "it took too long to answer",
    "busy": "it is busy with another read",
    "not_asked": f"it has not been given access. In Terminal, run `uvx --with {PACKAGE} apple-tools-mcp setup --signed-helper`",
    "denied": "its access is turned off. Turn on 'Apple MCP Helper' in System Settings > Privacy & Security",
    "limited": "it can add events but not read them. Give 'Apple MCP Helper' full access in System Settings > Privacy & Security > Calendars",
}


class _NoAnswer(Exception):
    def __init__(self, problem: str) -> None:
        super().__init__(problem)
        self.problem = problem


def enabled(env: Mapping[str, Any] = os.environ) -> bool:
    return str(env.get(SWITCH, "")).strip().lower() in {"1", "true", "yes", "on"}


def executable() -> Path | None:
    """The installed helper, or None. Finding it does not start it."""
    package = importlib.util.find_spec("apple_mcp_helper")
    if package is None or package.origin is None:
        return None
    path = Path(package.origin).with_name("Apple MCP Helper.app") / "Contents/MacOS/apple-mcp-helper"
    return path if path.is_file() else None


class SignedHelper:
    """One helper process, started on the first read. It exits when its stdin closes, so it cannot outlive this one."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._buffer = b""
        self._last_id = 0
        self._crashed = False
        # Replaced after every write. A process started before the last write is never asked again.
        self._era = self._process_era = object()
        self._paused: dict[str, tuple[str, float]] = {}

    def read(self, command: str, *args: str, timeout: float) -> dict[str, Any] | None:
        """The helper's answer, or None to use today's helper. Raises NativeHelperError for an answer like REMINDER_NOT_FOUND."""
        app = APPS[command]
        if self._problem(app):
            return None
        deadline = time.monotonic() + min(timeout, READ_SECONDS)
        if not self._lock.acquire(timeout=min(timeout, READ_SECONDS)):
            return None
        try:
            answer = self._ask(command, args, deadline)
            if answer.get("refused") == "access":
                # Start again before the next try, in case macOS remembers the old state for this process.
                access = self._ask("status", (), deadline)["result"]["access"][app]
                self._pause(app, "not_started" if access == "allowed" else access)
                self._era = object()
        except _NoAnswer as error:
            self._stop()
            # Try again at once after one crash. Wait after a second one, or after anything that will not fix itself.
            if error.problem != "stopped" or self._crashed:
                self._pause(_WHOLE_HELPER, error.problem)
            self._crashed = error.problem == "stopped"
            return None
        finally:
            self._lock.release()
        self._crashed = False
        if error := answer.get("error"):
            raise NativeHelperError(error["error_code"], error["message"], error.get("suggestion"))
        return answer.get("result")

    def wrote(self) -> None:
        """Call after any change to the three apps, so that no later read comes from before it."""
        self._era = object()

    def check(self, app: str) -> str | None:
        """What keeps the helper from reading an app right now, or None. Forgets earlier problems first."""
        if not self._lock.acquire(timeout=READ_SECONDS):
            return "busy"
        try:
            self._paused.clear()
            self._era = object()
            access = self._ask("status", (), time.monotonic() + READ_SECONDS)["result"]["access"][app]
            if access != "allowed":
                self._pause(app, access)
        except _NoAnswer as error:
            self._stop()
            self._pause(_WHOLE_HELPER, error.problem)
        finally:
            self._lock.release()
        return self._problem(app)

    def answers(self, app: str) -> bool:
        return self._process is not None and self._problem(app) is None

    def close(self) -> None:
        # Without the lock, because another thread may hold it while the helper hangs.
        if (process := self._process) is not None:
            process.kill()

    def _problem(self, app: str) -> str | None:
        for name in (_WHOLE_HELPER, app):
            problem, until = self._paused.get(name, ("", 0.0))
            if time.monotonic() < until:
                return problem
        return None

    def _pause(self, name: str, problem: str) -> None:
        self._paused[name] = (problem, time.monotonic() + RETRY_SECONDS)

    def _ask(self, command: str, args: tuple[str, ...], deadline: float) -> dict[str, Any]:
        if self._process is None or self._process.poll() is not None or self._process_era is not self._era:
            self._start(deadline)
        return self._exchange(command, args, deadline)

    def _start(self, deadline: float) -> None:
        self._stop()
        path = executable()
        if path is None:
            raise _NoAnswer("not_installed")
        self._process_era = self._era
        try:
            self._process = subprocess.Popen([str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            status = self._exchange("status", (), deadline)
        except (OSError, _NoAnswer) as error:
            raise _NoAnswer("not_started") from error
        if status.get("result", {}).get("protocol_version") != PROTOCOL:
            raise _NoAnswer("wrong_version")

    def _exchange(self, command: str, args: tuple[str, ...], deadline: float) -> dict[str, Any]:
        process = self._process
        assert process is not None and process.stdin is not None and process.stdout is not None
        self._last_id += 1
        request = json.dumps({"id": self._last_id, "command": command, "args": args}).encode() + b"\n"
        try:
            process.stdin.write(request)
            process.stdin.flush()
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while b"\n" not in self._buffer:
                    if not selector.select(max(0.0, deadline - time.monotonic())):
                        raise _NoAnswer("timeout")
                    chunk = os.read(process.stdout.fileno(), 1 << 20)
                    if not chunk:
                        raise _NoAnswer("stopped")
                    self._buffer += chunk
            line, _, self._buffer = self._buffer.partition(b"\n")
            answer = json.loads(line)
        except (OSError, ValueError) as error:
            raise _NoAnswer("stopped") from error
        if not isinstance(answer, dict) or answer.get("id") != self._last_id:
            raise _NoAnswer("stopped")
        return answer

    def _stop(self) -> None:
        process, self._process, self._buffer = self._process, None, b""
        if process is not None:
            process.kill()
            process.communicate()


_helper = SignedHelper()
atexit.register(_helper.close)


def read(command: str, *args: str, timeout: float = READ_SECONDS) -> dict[str, Any] | None:
    """Answer a read command, or return None to use today's helper."""
    return _helper.read(command, *args, timeout=timeout) if command in APPS and enabled() else None


def wrote() -> None:
    _helper.wrote()


def answers(app: str) -> bool:
    """Whether reads of an app come from the signed helper now."""
    return enabled() and _helper.answers(app)


def health(app: str) -> str | None:
    """One sentence for the health tool, or None when the switch is off."""
    if not enabled():
        return None
    if problem := _helper.check(app):
        return f"Not in use, because {_PROBLEMS.get(problem, problem)}. The built-in helper answers instead."
    return f"In use for reading {app}. Changes go through the built-in helper."
