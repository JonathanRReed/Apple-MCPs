from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def mail_search_messages(
    client: MCPToolCaller,
    query: str,
    mailbox: str | None = None,
    unread_only: bool | None = None,
    limit: int | None = None,
    account: str | None = None,
    sender: str | None = None,
    recipient: str | None = None,
    since: str | None = None,
    before: str | None = None
) -> Any:
    """Search Mail

    Search Apple Mail and return the newest matches first, merged across accounts. All filters must match. Omit mailbox to search every account's inbox. Message bodies are not searched. If partial is true, messages can be missing: not_searched says where and what to do.

    Example:
        await mail_search_messages(client, query='find apple', mailbox='example_mailbox')
    """
    arguments = {
        "query": query,
        "mailbox": mailbox,
        "unread_only": unread_only,
        "limit": limit,
        "account": account,
        "sender": sender,
        "recipient": recipient,
        "since": since,
        "before": before,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "mail_search_messages", payload)
