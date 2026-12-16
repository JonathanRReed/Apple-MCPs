from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def messages_mark_conversation_read(
    client: MCPToolCaller,
    chat_id: str,
    conversation_name: str | None = None
) -> Any:
    """Mark Conversation Read

    Mark an Apple Messages conversation as read by running the user's Mark as Read Shortcut, then confirm in chat.db that no unread incoming messages remain. Needs macOS 27, the Shortcut described in the README, and Full Disk Access. Returns SHORTCUT_MISSING when the Shortcut isn't installed. marked_read is false when Messages still shows unread messages, usually because conversation_name didn't match the name Messages shows. Asks first when APPLE_MESSAGES_MCP_CONFIRM_SENDS is on.

    Example:
        await messages_mark_conversation_read(client, chat_id='example_chat_id', conversation_name='example_conversation_name')
    """
    arguments = {
        "chat_id": chat_id,
        "conversation_name": conversation_name,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "messages_mark_conversation_read", payload)
