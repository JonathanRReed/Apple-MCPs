from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def contacts_get_contact(
    client: MCPToolCaller,
    contact_id: str,
    include_note: bool | None = None
) -> Any:
    """Get Contact

    Fetch full details for an Apple Contacts record by contact_id.

    Example:
        await contacts_get_contact(client, contact_id='example_contact_id', include_note=False)
    """
    arguments = {
        "contact_id": contact_id,
        "include_note": include_note,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "contacts_get_contact", payload)
