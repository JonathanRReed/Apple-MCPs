from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path

from apple_agent_mcp.models import AssistantActionRecord, AssistantPreferences


def _write_private(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Replace a state file with one that only its owner can read.

    Preferences and the action history can hold recipients, titles and message
    text, so they must not be readable by other accounts on the same Mac. The
    new content goes into a private temporary file that then takes the old
    file's place in one step. A file an earlier version left readable, or one
    another account owns, never receives it, and a crash can't leave half a file.
    """
    # A link the user pointed somewhere else is kept; the file it names is replaced.
    target = path.resolve() if path.is_symlink() else path
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding=encoding) as handle:
            handle.write(text)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


class StateStoreError(Exception):
    def __init__(self, error_code: str, message: str, suggestion: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.suggestion = suggestion


def load_preferences(path: Path) -> AssistantPreferences:
    if not path.exists():
        return AssistantPreferences()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StateStoreError(
            "STATE_READ_FAILED",
            f"Failed to read assistant preferences from '{path}'.",
            "Check filesystem permissions and retry.",
        ) from exc
    except json.JSONDecodeError as exc:
        raise StateStoreError(
            "STATE_INVALID_JSON",
            f"Assistant preferences file at '{path}' is invalid JSON: {exc.msg}.",
            "Fix or delete the preferences file, then retry.",
        ) from exc
    if not isinstance(payload, dict):
        raise StateStoreError(
            "STATE_INVALID_SHAPE",
            f"Assistant preferences file at '{path}' must contain a JSON object.",
            "Fix or delete the preferences file, then retry.",
        )
    try:
        return AssistantPreferences.model_validate(payload)
    except Exception as exc:
        raise StateStoreError(
            "STATE_INVALID_SHAPE",
            f"Assistant preferences file at '{path}' does not match the expected schema.",
            "Fix or delete the preferences file, then retry.",
        ) from exc


def save_preferences(path: Path, preferences: AssistantPreferences) -> AssistantPreferences:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_private(path, json.dumps(preferences.model_dump(), indent=2, sort_keys=True) + "\n")
    except OSError as exc:
        raise StateStoreError(
            "STATE_WRITE_FAILED",
            f"Failed to write assistant preferences to '{path}'.",
            "Check filesystem permissions and retry.",
        ) from exc
    return preferences


def load_action_history(path: Path) -> list[AssistantActionRecord]:
    try:
        if not path.exists():
            return []
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StateStoreError(
            "STATE_READ_FAILED",
            f"Failed to read assistant action history from '{path}'.",
            "Check filesystem permissions and retry.",
        ) from exc
    except json.JSONDecodeError as exc:
        raise StateStoreError(
            "STATE_INVALID_JSON",
            f"Assistant action history file at '{path}' is invalid JSON: {exc.msg}.",
            "Fix or delete the action history file, then retry.",
        ) from exc
    except (ValueError, RecursionError) as exc:
        # Not UTF-8, or JSON the parser refuses, such as extreme nesting or number size.
        raise StateStoreError(
            "STATE_INVALID_JSON",
            f"Assistant action history file at '{path}' can't be read as JSON text.",
            "Fix or delete the action history file, then retry.",
        ) from exc
    if not isinstance(payload, list):
        raise StateStoreError(
            "STATE_INVALID_SHAPE",
            f"Assistant action history file at '{path}' must contain a JSON array.",
            "Fix or delete the action history file, then retry.",
        )
    try:
        return [AssistantActionRecord.model_validate(item) for item in payload]
    except Exception as exc:
        raise StateStoreError(
            "STATE_INVALID_SHAPE",
            f"Assistant action history file at '{path}' does not match the expected schema.",
            "Fix or delete the action history file, then retry.",
        ) from exc


def save_action_history(path: Path, actions: list[AssistantActionRecord]) -> list[AssistantActionRecord]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_private(path, json.dumps([action.model_dump() for action in actions], indent=2, sort_keys=True) + "\n")
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        raise StateStoreError(
            "STATE_WRITE_FAILED",
            f"Failed to write assistant action history to '{path}'.",
            "Check filesystem permissions and retry.",
        ) from exc
    return actions
