from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def apple_control_music(
    client: MCPToolCaller,
    action: str
) -> Any:
    """Apple Music playback

    Control the current Music queue. Requires APPLE_MUSIC_MODE=playback. May launch Music and start audio.

    Example:
        await apple_control_music(client, action='pause')
    """
    arguments = {
        "action": action,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "apple_control_music", payload)
