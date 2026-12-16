from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def apple_get_music(
    client: MCPToolCaller,
    action: str | None = None,
    limit: int | None = None,
    query: str | None = None
) -> Any:
    """Apple Music library

    Read now playing, search library tracks, list playlists or browse one playlist. Requires APPLE_MUSIC_MODE=read or playback. May launch Music.

    Example:
        await apple_get_music(client, action='status', limit=1)
    """
    arguments = {
        "action": action,
        "limit": limit,
        "query": query,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "apple_get_music", payload)
