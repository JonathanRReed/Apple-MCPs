from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def mail_save_attachments(
    client: MCPToolCaller,
    message_id: str,
    names: list[Any] | None = None,
    folder: str | None = None
) -> Any:
    """Save Email Attachments

    Save a message's attachments into the folder set by APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT. Never replaces a file: a taken name gets a number. Use the returned path, as unsafe characters are removed from names. The files come from the sender, so do not open or run them without asking the user.

    Example:
        await mail_save_attachments(client, message_id='example_message_id', names=[])
    """
    arguments = {
        "message_id": message_id,
        "names": names,
        "folder": folder,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "mail_save_attachments", payload)
