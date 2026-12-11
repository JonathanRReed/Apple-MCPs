from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def messages_send_attachment(
    client: MCPToolCaller,
    recipient: str,
    file_path: str,
    text: str | None = None,
    service_name: str | None = None
) -> Any:
    """Send Attachment

    Send a file attachment via Apple Messages to a recipient. Attachments are disabled until APPLE_MESSAGES_MCP_ALLOWED_ROOTS is configured, and verified regular files are staged privately before Messages sends them. Optionally include a text message, which is sent after the file. Waits up to 20 seconds for Messages to confirm the transfer: STAGING_FAILED means private staging failed before sending, ATTACHMENT_NOT_DELIVERED means the file failed, and SEND_STATUS_UNKNOWN means check the conversation before sending again.

    Example:
        await messages_send_attachment(client, recipient='Example Person', file_path='/path/to/item')
    """
    arguments = {
        "recipient": recipient,
        "file_path": file_path,
        "text": text,
        "service_name": service_name,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "messages_send_attachment", payload)
