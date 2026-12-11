from __future__ import annotations

import contextlib
import errno
import fcntl
import json
import os
import tempfile
import threading
from collections.abc import Generator
from pathlib import Path
from typing import Any

from apple_agent_mcp.models import AssistantActionRecord, AssistantPreferences

_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[Path, threading.RLock] = {}
_THREAD_HELD_DIRS = threading.local()

_SAFE_RESULT_KEYS = frozenset(
    {
        "ok",
        "channel",
        "target",
        "sent",
        "draft",
        "moved",
        "deleted",
        "created",
        "service",
        "from_account",
        "message_id",
        "target_mailbox",
        "target_account",
        "reminder_id",
        "list_id",
        "list_name",
        "note_id",
        "folder_id",
        "folder_name",
        "account_id",
        "account_name",
        "has_attachment",
        "has_attachments",
        "attachment_count",
        "recipient_count",
        "event_id",
        "calendar_id",
        "calendar_name",
        "contact_id",
        "action_id",
    }
)
_LEGACY_RESULT_CONTAINERS = ("payload", "reminder", "note")


def _lock_key(path: Path) -> Path:
    target = path.resolve() if path.is_symlink() else path
    try:
        return target.parent.resolve()
    except OSError:
        return target.parent


def _in_process_lock(directory: Path) -> threading.RLock:
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(directory)
        if lock is None:
            lock = threading.RLock()
            _PATH_LOCKS[directory] = lock
        return lock


def _held_dirs() -> dict[Path, int]:
    held = getattr(_THREAD_HELD_DIRS, "dirs", None)
    if held is None:
        held = {}
        _THREAD_HELD_DIRS.dirs = held
    return held


@contextlib.contextmanager
def locked_state_file(path: Path, *, create_parent: bool = True, shared: bool = False) -> Generator[None]:
    """Serialize access to a state file across threads and processes.

    Locks the target's parent directory rather than the file itself, so the lock
    survives atomic ``os.replace`` swaps and leaves no extra lock files behind.
    """
    target = path.resolve() if path.is_symlink() else path
    directory = target.parent
    if create_parent:
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StateStoreError(
                "STATE_WRITE_FAILED",
                f"Failed to prepare state directory for '{path}'.",
                "Check filesystem permissions and retry.",
            ) from exc
    key = _lock_key(path)
    held = _held_dirs()
    lock = _in_process_lock(key)
    with lock:
        depth = held.get(key, 0)
        if depth > 0:
            held[key] = depth + 1
            try:
                yield
            finally:
                held[key] = depth
            return

        dir_fd: int | None = None
        if directory.exists():
            try:
                dir_fd = os.open(directory, os.O_RDONLY)
            except OSError as exc:
                error_code = "STATE_READ_FAILED" if shared else "STATE_WRITE_FAILED"
                raise StateStoreError(
                    error_code,
                    f"Failed to lock state directory for '{path}'.",
                    "Check filesystem permissions and retry.",
                ) from exc
            try:
                fcntl.flock(dir_fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
            except OSError as exc:
                os.close(dir_fd)
                if exc.errno not in {errno.ENOTSUP, errno.EOPNOTSUPP}:
                    error_code = "STATE_READ_FAILED" if shared else "STATE_WRITE_FAILED"
                    raise StateStoreError(
                        error_code,
                        f"Failed to lock state directory for '{path}'.",
                        "Check filesystem permissions and retry.",
                    ) from exc
                dir_fd = None

        held[key] = 1
        try:
            yield
        finally:
            held.pop(key, None)
            if dir_fd is not None:
                with contextlib.suppress(OSError):
                    fcntl.flock(dir_fd, fcntl.LOCK_UN)
                with contextlib.suppress(OSError):
                    os.close(dir_fd)


def sanitize_action_result(result: dict[str, Any] | None) -> dict[str, Any]:
    """Keep only non-sensitive identifiers, targets, and outcomes in history."""
    if not isinstance(result, dict):
        return {}
    sanitized: dict[str, Any] = {}
    for key, value in result.items():
        if key in _SAFE_RESULT_KEYS and not isinstance(value, (dict, list)):
            sanitized[key] = value
    for container in _LEGACY_RESULT_CONTAINERS:
        nested = result.get(container)
        if isinstance(nested, dict):
            for key, value in nested.items():
                if key in _SAFE_RESULT_KEYS and not isinstance(value, (dict, list)) and key not in sanitized:
                    sanitized[key] = value
            if container == "payload":
                if "attachment_path" in nested and "has_attachment" not in sanitized:
                    sanitized["has_attachment"] = bool(nested.get("attachment_path"))
                if "attachments" in nested and "has_attachments" not in sanitized:
                    sanitized["has_attachments"] = bool(nested.get("attachments"))
    return sanitized


def sanitize_action_record(record: AssistantActionRecord) -> AssistantActionRecord:
    return record.model_copy(update={"result": sanitize_action_result(record.result)})


def _write_private(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Replace a state file with one that only its owner can read.

    Preferences and the action history can hold recipients and targets, so they
    must not be readable by other accounts on the same Mac. The new content goes
    into a mode-0600 temporary file, is fsynced, and takes the old file's place
    in one step. A file an earlier version left readable, or one another account
    owns, never receives it, and a crash can't leave half a file.
    """
    target = path.resolve() if path.is_symlink() else path
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding=encoding) as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        with contextlib.suppress(OSError):
            dir_fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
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
    with locked_state_file(path, create_parent=False, shared=True):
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
    with locked_state_file(path, create_parent=True, shared=False):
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
    with locked_state_file(path, create_parent=False, shared=True):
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
    sanitized_actions = [sanitize_action_record(action) for action in actions]
    with locked_state_file(path, create_parent=True, shared=False):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _write_private(path, json.dumps([action.model_dump() for action in sanitized_actions], indent=2, sort_keys=True) + "\n")
        except (OSError, TypeError, ValueError, RecursionError) as exc:
            raise StateStoreError(
                "STATE_WRITE_FAILED",
                f"Failed to write assistant action history to '{path}'.",
                "Check filesystem permissions and retry.",
            ) from exc
    return sanitized_actions
