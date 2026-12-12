from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def calendar_delete_event(
    client: MCPToolCaller,
    event_id: str,
    scope: str | None = None,
    occurrence_start_iso: str | None = None
) -> Any:
    """Delete Event

    Delete a calendar event by event_id. For a repeating event, pass scope. A native occurrence ID already selects the date. With an older series ID, also pass occurrence_start_iso for one occurrence or those following it. Without scope, the server asks the user when possible or returns RECURRING_EVENT_SCOPE_REQUIRED.

    Example:
        await calendar_delete_event(client, event_id='example_event_id', scope='occurrence')
    """
    arguments = {
        "event_id": event_id,
        "scope": scope,
        "occurrence_start_iso": occurrence_start_iso,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "calendar_delete_event", payload)
