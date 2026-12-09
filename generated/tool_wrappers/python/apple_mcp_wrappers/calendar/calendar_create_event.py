from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def calendar_create_event(
    client: MCPToolCaller,
    title: str,
    start_iso: str,
    end_iso: str,
    calendar_id: str,
    notes: str | None = None,
    location: str | None = None,
    all_day: bool | None = None,
    recurrence: dict[str, Any] | None = None,
    alarms: list[Any] | None = None
) -> Any:
    """Create Event

    Create a new event in a specific Apple Calendar calendar. Use the exact calendar_id returned by calendar_list_calendars. With native access, a unique calendar name resolves to its native calendar; duplicate names return AMBIGUOUS_CALENDAR. Optional alarms: list of {minutes_before: N} or {absolute_iso: ISO datetime}. Automation can add initial display alerts only when no inherited alerts need removal; full alarm editing requires native EventKit access.

    Example:
        await calendar_create_event(client, title='example_title', start_iso='2026-04-07T18:00:00Z', end_iso='2026-04-07T19:00:00Z', calendar_id='example_calendar_id')
    """
    arguments = {
        "title": title,
        "start_iso": start_iso,
        "end_iso": end_iso,
        "calendar_id": calendar_id,
        "notes": notes,
        "location": location,
        "all_day": all_day,
        "recurrence": recurrence,
        "alarms": alarms,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "calendar_create_event", payload)
