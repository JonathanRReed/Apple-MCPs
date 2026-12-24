"""Look at this Mac without opening an app or showing a permission prompt.

Only build_helper, open_with_apple_events, read_items and ask_signed_helper may change that, and only setup calls them.
"""

from __future__ import annotations

import ctypes
import importlib.metadata
import json
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from apple_calendar_mcp.calendar_bridge import CALENDAR_HELPER_BUNDLE
from apple_calendar_mcp.config import load_settings as calendar_settings
from apple_contacts_mcp.config import load_settings as contacts_settings
from apple_contacts_mcp.contacts_bridge import CONTACTS_HELPER_BUNDLE
from apple_maps_mcp.config import load_settings as maps_settings
from apple_mcp_common import signed_helper
from apple_mcp_common.apple_events import _responsible_app_name
from apple_mcp_common.native import ensure_helper_bundle, ensure_swift_helper, helper_bundle_executable, swift_helper_path
from apple_messages_mcp.config import load_settings as messages_settings
from apple_messages_mcp.messages_db_bridge import MessagesDBBridge
from apple_reminders_mcp.config import load_settings as reminders_settings
from apple_reminders_mcp.reminders_bridge import REMINDERS_HELPER_BUNDLE
from apple_system_mcp.config import load_settings as system_settings

STATUS_COMMANDS = {"Calendar": "calendar-access-status", "Reminders": "reminders-access-status", "Contacts": "permission_check"}
ACCESS_STATES = {
    "authorized": "allowed", "full_access": "allowed", "write_only": "limited", "denied": "denied",
    "restricted": "denied", "not_determined": "not_asked", "unknown": "not_asked",
}
BUNDLE_IDS = {"Mail": "com.apple.mail", "Notes": "com.apple.Notes", "Messages": "com.apple.MobileSMS"}
AUTOMATION_STATES = {0: "allowed", -1743: "denied", -1744: "not_asked", -600: "not_running"}


def macos_version() -> str:
    return platform.mac_ver()[0]


def python_version() -> str:
    return ".".join(map(str, sys.version_info[:3]))


def uv_version() -> str | None:
    if shutil.which("uvx") is None:
        return None
    try:
        output = subprocess.run(["uvx", "--version"], capture_output=True, text=True, check=False, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"\d+\.\d+\.\d+", output)
    return match[0] if match else None


def command_line_tools() -> bool:
    # Running swiftc or xcrun without the tools would open Apple's installer window.
    try:
        found = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, check=False, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    folder = Path(found.stdout.strip())
    compilers = (folder / "usr/bin/swiftc", folder / "Toolchains/XcodeDefault.xctoolchain/usr/bin/swiftc")
    return found.returncode == 0 and any(compiler.exists() for compiler in compilers)


def host_app() -> str | None:
    name = _responsible_app_name()
    return re.sub(r"[^\w .()+-]", "", name)[:60] if name else None


def package_versions() -> dict[str, str | None]:
    """This package and its sibling packages. None means not installed."""
    versions: dict[str, str | None] = {}
    try:
        names = [re.split(r"[^\w-]", requirement)[0] for requirement in importlib.metadata.requires("apple-tools-mcp") or []]
    except importlib.metadata.PackageNotFoundError:
        return {"apple-tools-mcp": None}
    for name in ["apple-tools-mcp", *(name for name in names if name.startswith("apple-"))]:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def helpers() -> dict[str, tuple[Path, Callable[[], Path]]]:
    """Where each app's helper belongs, and how to build it."""
    found: dict[str, tuple[Path, Callable[[], Path]]] = {}
    for app, settings, bundle in (
        ("Calendar", calendar_settings(), CALENDAR_HELPER_BUNDLE),
        ("Reminders", reminders_settings(), REMINDERS_HELPER_BUNDLE),
        ("Contacts", contacts_settings(), CONTACTS_HELPER_BUNDLE),
    ):
        source, folder = settings.helper_source, settings.helper_build_dir
        found[app] = helper_bundle_executable(source, folder, bundle), partial(ensure_helper_bundle, source, folder, bundle)
    maps, system = maps_settings(), system_settings()
    for app, source, binary in (
        ("Maps", maps.helper_source, maps.helper_binary),
        ("System", system.apps_helper_source, system.apps_helper_binary),
    ):
        found[app] = swift_helper_path(source, binary), partial(ensure_swift_helper, source, binary)
    return found


def _run_helper(app: str, *arguments: str) -> dict[str, Any]:
    """Run a helper that is already built. Any failure is an empty answer."""
    return _json_output([str(helpers()[app][0]), *arguments], timeout=60)


def _json_output(command: list[str], timeout: float) -> dict[str, Any]:
    try:
        output = subprocess.run(command, capture_output=True, check=False, timeout=timeout).stdout
        answer = json.loads(output)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}
    return answer if isinstance(answer, dict) else {}


def data_access(app: str) -> tuple[str, bool]:
    """Calendar, Reminders or Contacts: the state, and whether the helper itself holds the permission.

    The helpers use the host app's permission if it has one, and their own if not.
    """
    if not helpers()[app][0].is_file():
        return "not_built", False
    answer = _run_helper(app, STATUS_COMMANDS[app])
    return ACCESS_STATES.get(str(answer.get("status")), "unknown"), answer.get("helper_is_responsible") is True


def signed_helper_access(*arguments: str) -> dict[str, str] | None:
    """The signed helper's access to each app. None means not installed, and empty means it does not work."""
    path = signed_helper.executable()
    if path is None:
        return None
    answer = _json_output([str(path), *(arguments or ["--status"])], timeout=150)
    if answer.get("protocol_version") != signed_helper.PROTOCOL:
        return {}
    return {app: answer["access"].get(app, "unknown") for app in STATUS_COMMANDS}


def ask_signed_helper(app: str) -> str:
    """Make macOS ask for the signed helper's access, unless it was asked before."""
    return (signed_helper_access("--ask", app) or {}).get(app, "unknown")


def automation(app: str) -> str:
    """Whether the host app may control another app. macOS answers only while that app runs."""
    try:
        services = ctypes.CDLL("/System/Library/Frameworks/CoreServices.framework/CoreServices")
        bundle_id = BUNDLE_IDS[app].encode()
        target = ctypes.create_string_buffer(16)  # An AEDesc is 12 bytes, and only macOS looks inside.
        if services.AECreateDesc(int.from_bytes(b"bund", "big"), bundle_id, len(bundle_id), target) != 0:
            return "unknown"
        any_event = int.from_bytes(b"****", "big")
        never_ask = 0
        status = services.AEDeterminePermissionToAutomateTarget(target, any_event, any_event, never_ask)
        services.AEDisposeDesc(target)
    except (OSError, AttributeError):
        return "unknown"
    return AUTOMATION_STATES.get(status, "unknown")


def message_history() -> str:
    allowed, error = MessagesDBBridge(messages_settings().db_path).history_access_diagnostic()
    if allowed:
        return "allowed"
    return {"PERMISSION_DENIED": "denied", "DB_NOT_FOUND": "no_history"}.get(error.error_code if error else "", "unknown")


def open_with_apple_events(app: str) -> str:
    """Open an app and count its accounts, which makes macOS ask for Automation."""
    script = f'tell application "{app}" to count accounts'
    try:
        result = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, check=False, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return "allowed" if result.returncode == 0 else automation(app)


def read_items(app: str) -> int | None:
    """Read from an app, asking for permission if needed. Return only how many items came back."""
    if app == "Calendar":
        today = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        window = {"start": today.isoformat(), "end": (today + timedelta(days=1)).isoformat(), "limit": 100}
        answer = _run_helper(app, "list-calendar-events", json.dumps(window))
    elif app == "Reminders":
        answer = _run_helper(app, "list-reminder-lists")
    else:
        answer = _run_helper(app, "list_contacts", "1", "0")
    count = answer.get("total", answer.get("count"))
    return count if isinstance(count, int) else None
