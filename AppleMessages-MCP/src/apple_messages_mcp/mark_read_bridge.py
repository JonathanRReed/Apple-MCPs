"""Mark a Messages conversation as read through a user-installed Shortcut.

On macOS 27, scripting Messages.app does not clear unread state in chat.db. The
Messages "Mark as Read" app intent does, and the supported way to call an app
intent from outside is a Shortcut. This bridge runs that Shortcut by name with
the conversation name on standard input, and never drives the Shortcuts UI.
"""

from __future__ import annotations

import subprocess

from apple_messages_mcp.config import MARK_READ_SHORTCUT_ENV_VAR

SETUP_HINT = (
    "Create the Shortcut described under 'Mark conversations as read' in the AppleMessages-MCP README, "
    f"or set {MARK_READ_SHORTCUT_ENV_VAR} to the name of yours."
)


class MarkReadBridgeError(Exception):
    def __init__(self, error_code: str, message: str, suggestion: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.suggestion = suggestion


class MarkReadBridge:
    def __init__(self, shortcut_name: str, shortcuts_command: str = "shortcuts", timeout_seconds: float = 30.0) -> None:
        self.shortcut_name = shortcut_name
        self.shortcuts_command = shortcuts_command
        self.timeout_seconds = timeout_seconds

    def ensure_installed(self) -> None:
        listing = self._run(["list"], input_text=None, timeout=10.0)
        if self.shortcut_name not in {line.strip() for line in listing.stdout.splitlines()}:
            raise MarkReadBridgeError(
                "SHORTCUT_MISSING",
                f"The Shortcut '{self.shortcut_name}' is not in the Shortcuts library.",
                SETUP_HINT,
            )

    def mark_read(self, conversation_name: str) -> None:
        # "--" ends option parsing, so a shortcut name starting with "-" stays positional.
        result = self._run(["run", "--", self.shortcut_name], input_text=conversation_name, timeout=self.timeout_seconds)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()[-300:]
            raise MarkReadBridgeError(
                "SHORTCUT_FAILED",
                f"The Shortcut '{self.shortcut_name}' failed" + (f": {detail}" if detail else "."),
                "Run the Shortcut by hand with the same conversation name to see what Messages reports.",
            )

    def _run(self, args: list[str], *, input_text: str | None, timeout: float) -> subprocess.CompletedProcess[str]:
        try:
            # subprocess.run kills only the process it started when the timeout expires.
            return subprocess.run(
                [self.shortcuts_command, *args],
                input=input_text,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise MarkReadBridgeError(
                "SHORTCUT_TIMEOUT",
                f"'{self.shortcuts_command} {args[0]}' did not finish within {timeout:g} seconds.",
                "Allow any Shortcuts privacy prompt. If it asks which conversation to use, rebuild it with Find Conversation and If as in the README.",
            ) from exc
        except OSError as exc:
            raise MarkReadBridgeError(
                "SHORTCUTS_CLI_NOT_FOUND",
                f"Could not run '{self.shortcuts_command}': {exc}.",
                "Marking conversations read needs macOS with the shortcuts command available.",
            ) from exc
