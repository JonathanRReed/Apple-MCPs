#!/usr/bin/env python3
"""Read a little from every Apple app through the real unified server. Run by hand before a release.

Prints app names, ok or an error code, counts and times, never content. It changes nothing.
An app without permission is skipped, because reading from it could make macOS ask.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from apple_agent_mcp import mac_checks

ROOT = str(Path(__file__).resolve().parents[1])
CALL_SECONDS = 30
TOTAL_SECONDS = 80
NOW = datetime.now().astimezone()
CALLS: dict[str, tuple[str, dict[str, Any]]] = {
    "Mail": ("mail_search_messages", {"query": "*", "limit": 5}),
    "Calendar": ("calendar_list_events", {"start_iso": NOW.isoformat(), "end_iso": (NOW + timedelta(days=7)).isoformat()}),
    "Reminders": ("reminders_list_lists", {}),
    "Contacts": ("contacts_list_contacts", {"limit": 5}),
    "Messages": ("messages_list_conversations", {"limit": 5}),
    "Notes": ("notes_list_notes", {"limit": 5, "text_limit": 0}),
    "Files": ("files_list_directory", {"path": ROOT}),
    "System": ("system_list_running_apps", {}),
    "Shortcuts": ("shortcuts_list_shortcuts", {}),
    "Maps": ("maps_search_places", {"query": "Apple Park, Cupertino", "limit": 1}),
}


def access(app: str) -> str:
    """Whether the app may be read, found out without a permission prompt."""
    if app in ("Mail", "Notes"):
        return mac_checks.automation(app)
    if app in ("Calendar", "Reminders", "Contacts"):
        return mac_checks.data_access(app)[0]
    if app == "Messages":
        return mac_checks.message_history()
    if app in ("Maps", "System"):  # Their helpers need no permission, so the server may build them.
        return "allowed" if mac_checks.command_line_tools() else "not_built"
    return "allowed"


async def call(client: Client, app: str, seconds: float) -> tuple[str, int]:
    tool, arguments = CALLS[app]
    try:
        async with asyncio.timeout(seconds):
            content = (await client.call_tool(tool, arguments)).structured_content or {}
    except TimeoutError:
        return "TIMEOUT", 0
    except Exception as error:
        return type(error).__name__, 0  # The message could hold content.
    answer = content.get("result", content)
    if "count" in answer:
        return "ok", int(answer["count"])
    return str((answer.get("error") or answer).get("error_code", "NO_ANSWER")), 0


async def main() -> int:
    deadline = time.monotonic() + TOTAL_SECONDS
    failed = False
    server = StdioServerParameters(
        command=str(Path(sys.executable).with_name("apple-tools-mcp")),
        env={"APPLE_FILES_MCP_ALLOWED_ROOTS": ROOT},
    )
    with open(os.devnull, "w") as quiet:  # The server's log could hold content too.
        async with Client(stdio_client(server, errlog=quiet), read_timeout_seconds=CALL_SECONDS) as client:
            for app in CALLS:
                if (state := access(app)) != "allowed":
                    print(f"{app:<10} skipped ({state})", flush=True)
                    continue
                started = time.monotonic()
                result, count = await call(client, app, min(CALL_SECONDS, max(1, deadline - started)))
                failed = failed or result != "ok"
                print(f"{app:<10} {result:<24} {count:>5} {(time.monotonic() - started) * 1000:>7.0f} ms", flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
