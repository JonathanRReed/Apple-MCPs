from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def mail_get_message(
    client: MCPToolCaller,
    message_id: str,
    body_offset: int | None = None
) -> Any:
    """Get Email

    Fetch one Apple Mail message by message_id, with its attachment names, types and sizes. A body longer than 50,000 characters comes in parts: see body_truncated.

    Example:
        await mail_get_message(client, message_id='example_message_id', body_offset=1)
    """
    arguments = {
        "message_id": message_id,
        "body_offset": body_offset,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "mail_get_message", payload)
