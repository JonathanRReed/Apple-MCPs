from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def apple_search_photos(
    client: MCPToolCaller,
    action: str | None = None,
    limit: int | None = None,
    query: str | None = None
) -> Any:
    """Apple Photos

    Search Photos by text or date, list albums, or read album metadata. No image data or GPS. Requires APPLE_PHOTOS_ENABLED=1. May launch Photos.

    Example:
        await apple_search_photos(client, action='albums', limit=1)
    """
    arguments = {
        "action": action,
        "limit": limit,
        "query": query,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "apple_search_photos", payload)
