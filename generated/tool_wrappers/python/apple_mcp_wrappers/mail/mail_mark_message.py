from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def mail_mark_message(
    client: MCPToolCaller,
    message_id: str,
    is_read: bool | None = None,
    is_flagged: bool | None = None
) -> Any:
    """Mark Message Read or Flagged

    Mark an email message as read or unread, set or clear its flag, or both. What you leave out stays as it is.

    Example:
        await mail_mark_message(client, message_id='example_message_id', is_read=False)
    """
    arguments = {
        "message_id": message_id,
        "is_read": is_read,
        "is_flagged": is_flagged,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "mail_mark_message", payload)
