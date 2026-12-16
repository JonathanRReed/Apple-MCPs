from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def apple_health(
    client: MCPToolCaller
) -> Any:
    """Apple server diagnostics

    Report server status and permissions across Apple MCP domains.

    Example:
        await apple_health(client)
    """
    arguments = {

    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "apple_health", payload)
