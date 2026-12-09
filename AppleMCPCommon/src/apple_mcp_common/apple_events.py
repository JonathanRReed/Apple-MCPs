"""Interpret Apple Event errors reported by osascript."""

import ctypes
import os
import re
import sys
from pathlib import Path
from typing import Literal, NamedTuple


class AppleEventFailure(NamedTuple):
    kind: Literal["automation_denied", "automation_consent_required", "timeout", "object_not_found", "privilege_violation"]
    suggestion: str


def _responsible_app_name() -> str | None:
    if sys.platform != "darwin":
        return None
    # Use the same responsibility lookup as the Swift helpers. The parent PID
    # can point to an intermediate launcher such as uv instead of the TCC host.
    try:
        system = ctypes.CDLL(None)
        responsible_pid = system.responsibility_get_pid_responsible_for_pid(os.getpid())
        buffer = ctypes.create_string_buffer(4096)
        if responsible_pid <= 0 or system.proc_pidpath(responsible_pid, buffer, len(buffer)) <= 0:
            return None
    except (OSError, AttributeError):
        return None
    bundle_path, separator, _ = os.fsdecode(buffer.value).rpartition(".app/")
    return Path(bundle_path).name if separator else None


def classify_apple_event_error(stderr: str, target: str, *, other_target: str | None = None) -> AppleEventFailure | None:
    match = re.search(r"\((-?[0-9]+)\)\s*\Z", stderr)
    if match is None:
        return None
    number = match[1]
    if number in {"-1743", "-1744"}:
        if other_target and other_target in stderr:
            target, other_target = other_target, target
        host = _responsible_app_name()
        path = f"System Settings > Privacy & Security > Automation > {host or 'the app running this server'}"
        suggestion = f"Open {path} > {target}. Turn on the switch for {target}."
        if other_target:
            suggestion += f" If the error names {other_target}, turn on its switch under the same host."
        if host is None:
            suggestion += " The app running this server could be Claude, Terminal, or your editor."
        if number == "-1743":
            return AppleEventFailure("automation_denied", f"macOS denied Automation access to {target}. {suggestion}")
        return AppleEventFailure(
            "automation_consent_required",
            f"macOS needs consent to control {target} and could not show the prompt. {suggestion} "
            "If the switch is missing, start the server from a desktop app such as Terminal while signed in to macOS and choose Allow when prompted.",
        )
    if number == "-1712":
        result_app = (other_target or "the affected app") if target == "System Events" else target
        return AppleEventFailure(
            "timeout",
            f"The Apple Event sent to {target} timed out. The action may still complete. "
            f"Do not assume it failed. Check the result in {result_app} before retrying.",
        )
    if number == "-1728":
        return AppleEventFailure(
            "object_not_found",
            f"The requested item was not found in {target}. List or search for it again and use its current name or ID.",
        )
    if number == "-10004":
        return AppleEventFailure(
            "privilege_violation",
            f"macOS reported a privilege violation in {target}. Check that your account can perform the action in {target}.",
        )
    return None
