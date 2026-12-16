from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def apple_get_home(
    client: MCPToolCaller,
    section: str | None = None,
    limit: int | None = None,
    room: str | None = None
) -> Any:
    """Apple Home snapshot

    Read HomeKit rooms, accessories, light and sensor readings or scene names from a saved snapshot. Report captured_at. Data can be stale. No device control.

    Example:
        await apple_get_home(client, section='rooms', limit=1)
    """
    arguments = {
        "section": section,
        "limit": limit,
        "room": room,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "apple_get_home", payload)
