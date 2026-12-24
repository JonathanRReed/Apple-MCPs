import contextlib
import json
import os
import time
from datetime import datetime, timedelta
from datetime import time as clock_time
from typing import Annotated, Any, Literal

from mcp.server.elicitation import AcceptedElicitation, ElicitationResult
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.resolve import Elicit, Resolve
from mcp.types import Annotations, ToolAnnotations
from pydantic import BaseModel, Field, WithJsonSchema

from apple_calendar_mcp.alarm_validation import validate_alarms
from apple_calendar_mcp.calendar_bridge import (
    CALENDAR_HELPER_BUNDLE,
    MAX_LIST_EVENTS_LIMIT,
    MAX_LIST_WINDOW_DAYS,
    CalendarBridge,
    CalendarBridgeError,
    match_calendar,
)
from apple_calendar_mcp.config import load_settings
from apple_calendar_mcp.models import (
    AllDayEvent,
    CalendarInfo,
    CalendarListResponse,
    DeleteEventResponse,
    ErrorResponse,
    EventListResponse,
    EventResponse,
    EventSummary,
    FreePeriod,
    FreeTimeResponse,
    HealthResponse,
    ToolError,
)
from apple_calendar_mcp.permissions import SAFETY_ENV_VAR, SafetyError, ensure_action_allowed
from apple_calendar_mcp.utils import free_periods, parse_iso_datetime
from apple_mcp_common.discovery import install_search_first_discovery
from apple_mcp_common.privacy import helper_permission_guide
from apple_mcp_common.prompt_tools import install_prompt_tools
from apple_mcp_common.runtime import client_answers_forms, notify_resources_changed, require_loopback_host
from apple_mcp_common.safety import safety_mode_warning, untrusted_content_note
from apple_mcp_common.server import AppleMCPServer

_CALENDAR_ID_DESCRIPTION = "From calendar_list_calendars."
_ISO_DATETIME = "ISO 8601, such as 2026-10-22T09:00:00-05:00. No offset means the Mac's time zone. Do not convert a time in another place: pass it as said, with that place's offset."
_EVENT_ID_DESCRIPTION = "From calendar_list_events."
_LIMIT_DESCRIPTION = "Most events to return."
_TITLE_DESCRIPTION = "Event title."
_NOTES_DESCRIPTION = "Plain text."
_LOCATION_DESCRIPTION = "Free text."
_RECURRENCE_DESCRIPTION = "{frequency: daily|weekly|monthly|yearly, interval: N, end_date: last day, included, as yyyy-MM-dd or ISO 8601}. Only frequency is required."
_ALARMS_DESCRIPTION = "Each {minutes_before: 0-525600} or {absolute_iso: datetime with Z or an offset}."
_SCOPE_DESCRIPTION = "For a repeating event (recurring: true): occurrence for this one only, following for this and later ones, series for all. Use series only when the user asked for all; when unsure, ask."
_OCCURRENCE_START_DESCRIPTION = "Only with an older series ID: the start of the occurrence."
_RECURRING_SCOPE_NOTE = "A repeating event needs scope, or RECURRING_EVENT_SCOPE_REQUIRED is returned."

RecurringScope = Literal["occurrence", "following", "series"]


class RecurringScopeChoice(BaseModel):
    scope: Annotated[
        RecurringScope,
        WithJsonSchema({
            "type": "string",
            "title": "Which events",
            "oneOf": [
                {"const": "occurrence", "title": "Only this occurrence"},
                {"const": "following", "title": "This occurrence and all following ones"},
                {"const": "series", "title": "Every occurrence in the series"},
            ],
        }),
    ]


_NOT_ASKED: ElicitationResult[RecurringScopeChoice] = AcceptedElicitation[Any].model_construct(data=None)

SERVER_INSTRUCTIONS = (
    "Use this server for Apple Calendar on macOS. "
    "Search here when the user wants to review calendar availability, inspect events, create events, edit events, or delete events. "
    "Prefer list and get tools before mutations when ids or calendar ids are unknown."
    + " "
    + untrusted_content_note("Event titles, notes and invitations")
)

mcp = AppleMCPServer(
    "Apple Calendar",
    title="Apple Calendar",
    description="List, create, update, and delete events in Apple Calendar on macOS.",
    folder="Apple-Calendar-MCP",
    env_prefix="APPLE_CALENDAR_MCP",
    instructions=SERVER_INSTRUCTIONS,
    version=load_settings().version,
)


def _bridge() -> CalendarBridge:
    settings = load_settings()
    return CalendarBridge(settings.helper_source, settings.helper_build_dir)


def _error_response(error_code: str, message: str, suggestion: str | None = None) -> ErrorResponse:
    return ErrorResponse(error=ToolError(error_code=error_code, message=message, suggestion=suggestion))


def _resource_json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, default=str)


def _coerce_int_arg(name: str, value: int | str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        normalized = int(str(value).strip()) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if minimum is not None and normalized < minimum:
        comparator = "greater than zero" if minimum == 1 else f"at least {minimum}"
        raise ValueError(f"{name} must be {comparator}")
    if maximum is not None and normalized > maximum:
        raise ValueError(f"{name} must be at most {maximum}")
    return normalized


def _capabilities() -> tuple[list[str], bool, bool]:
    source_exists, binary_exists = _bridge().helper_available()
    return (
        [
            "list_calendars",
            "list_events",
            "find_free_time",
            "get_event",
            "create_event",
            "update_event",
            "delete_event",
            "event_alarms",
            "resources",
            "prompts",
        ],
        source_exists,
        binary_exists,
    )


def _validate_time_window(start_iso: str, end_iso: str, *, max_span: timedelta | None = None) -> tuple[str, str]:
    start = parse_iso_datetime(start_iso)
    end = parse_iso_datetime(end_iso)
    if end <= start:
        raise ValueError("end_iso must be later than start_iso")
    if max_span is not None and (end - start) > max_span:
        raise ValueError(f"Time window must not exceed {max_span.days} days")
    return start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds")


def _parse_daily_hours(value: str) -> tuple[clock_time, clock_time]:
    try:
        opens, closes = (datetime.strptime(part.strip(), "%H:%M").time() for part in value.split("-"))
    except ValueError as exc:
        raise ValueError("daily_hours must look like 09:00-17:00") from exc
    if closes <= opens:
        raise ValueError("daily_hours must end later in the day than it starts")
    return opens, closes


def _validate_alarms(alarms: object) -> list[dict[str, object]] | None:
    return validate_alarms(alarms)


def _calendar_name_from_id(calendar_id: str | None) -> str | None:
    if calendar_id is None:
        return None
    try:
        return match_calendar(_bridge().list_calendars(), calendar_id).name
    except CalendarBridgeError as exc:
        if exc.error_code == "CALENDAR_NOT_FOUND":
            return None
        raise


def _scope_question(
    tool_name: str, verb: str, event_id: str, scope: str | None, occurrence_start_iso: str | None, ctx: Context,
) -> Elicit[RecurringScopeChoice] | None:
    """Ask the user which occurrences a write covers, when the event repeats and the caller didn't say.

    Asking here, rather than leaving the choice to the model, keeps a model that
    would guess from deleting or changing occurrences the user meant to keep.
    Returns None when there is nothing to ask or no way to ask; the helper then
    rejects an unscoped write to a repeating event with RECURRING_EVENT_SCOPE_REQUIRED.
    """
    if scope is not None or not client_answers_forms(ctx):
        return None
    try:
        event = _bridge().get_event(event_id)
        ensure_action_allowed(tool_name, event.calendar_name)
    except (CalendarBridgeError, SafetyError):
        return None
    detached = event.recurring and event.recurrence_rule is None
    names_occurrence = detached or CalendarBridge.is_occurrence_id(event_id)
    if not event.recurring or (occurrence_start_iso is None and not names_occurrence):
        return None
    when = event.start if CalendarBridge.is_occurrence_id(event_id) else occurrence_start_iso or event.start
    with contextlib.suppress(ValueError):
        when = datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone().strftime("%A, %B %-d, %Y at %-I:%M %p")
    return Elicit(
        f"'{event.title}' repeats. You picked the occurrence on {when}. Which events should be {verb}?",
        RecurringScopeChoice,
    )


def _ask_delete_scope(
    event_id: str, scope: str | None, occurrence_start_iso: str | None, ctx: Context,
) -> Elicit[RecurringScopeChoice] | None:
    return _scope_question("calendar_delete_event", "deleted", event_id, scope, occurrence_start_iso, ctx)


def _ask_update_scope(
    event_id: str, scope: str | None, occurrence_start_iso: str | None, ctx: Context,
) -> Elicit[RecurringScopeChoice] | None:
    return _scope_question("calendar_update_event", "changed", event_id, scope, occurrence_start_iso, ctx)


def _chosen_scope(choice: ElicitationResult[RecurringScopeChoice], scope: str | None) -> str | None:
    if isinstance(choice, AcceptedElicitation) and isinstance(choice.data, RecurringScopeChoice):
        return choice.data.scope
    return scope


def _declined(verb: str) -> ErrorResponse:
    return _error_response(
        "CANCELLED_BY_USER",
        f"The user chose not to pick which occurrences to change, so nothing was {verb}.",
        "Do not retry unless the user asks again.",
    )


def _event_owner_calendar(event_id: str) -> str | None:
    return _bridge().get_event(event_id).calendar_name


def _visible_calendars() -> list[CalendarInfo]:
    allowed = load_settings().allowed_calendars
    return [calendar for calendar in _bridge().list_calendars() if not allowed or calendar.name in allowed]


def _list_visible_events(
    start_iso: str, end_iso: str, calendar_id: str | None = None, limit: int = 100, query: str | None = None, any_word: bool = False,
) -> tuple[list[EventSummary], list[str]]:
    """Visible events, and the names of calendars that could not be read."""
    allowed = load_settings().allowed_calendars
    bridge = _bridge()
    if not allowed:
        events = bridge.list_events(start_iso, end_iso, calendar_id=calendar_id, limit=limit, query=query, any_word=any_word)
        return events, bridge.unread_calendars

    calendars = _visible_calendars()
    if calendar_id is not None:
        calendars = [calendar for calendar in calendars if calendar.calendar_id == calendar_id]
        if not calendars:
            raise SafetyError(
                "CALENDAR_BLOCKED",
                "The requested calendar could not be resolved within the allowed calendar list.",
                "Choose a calendar_id returned by calendar_list_calendars.",
            )
    events = [
        event
        for calendar in calendars
        for event in bridge.list_events(start_iso, end_iso, calendar_id=calendar.calendar_id, limit=limit, query=query, any_word=any_word)
        if event.calendar_name in allowed
    ]
    # With an allowlist each calendar is read on its own, and one that fails raises.
    return sorted(events, key=lambda event: parse_iso_datetime(event.start))[:limit], []


@mcp.resource(
    "calendar://calendars",
    name="calendar_list_snapshot",
    title="Calendar List",
    description="Current Apple Calendar calendars.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.9),
)
def calendar_calendars_resource() -> str:
    calendars = _visible_calendars()
    return _resource_json({"calendars": [item.model_dump() for item in calendars], "count": len(calendars)})


@mcp.resource(
    "calendar://events/today",
    name="calendar_today_snapshot",
    title="Today's Events",
    description="A compact snapshot of today's Apple Calendar events.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)
def calendar_events_today_resource() -> str:
    now = datetime.now().astimezone()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    events, unread = _list_visible_events(start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"), limit=50)
    return _resource_json({"events": [item.model_dump() for item in events], "count": len(events), "unread_calendars": unread})


@mcp.prompt(name="calendar_plan_today", title="Plan Today")
def calendar_plan_today_prompt() -> str:
    return (
        "Review today's Apple Calendar events, summarize the schedule, identify conflicts or gaps, "
        "and suggest a practical plan for the day. Start by listing today's events."
    )


@mcp.prompt(name="calendar_prepare_agenda", title="Prepare Agenda")
def calendar_prepare_agenda_prompt() -> str:
    return (
        "Use Apple Calendar to review upcoming events and prepare a concise agenda or briefing. "
        "List relevant events first, then inspect individual event details when needed."
    )


@mcp.tool(
    title="Calendar Health",
    description="Report the Calendar server's settings and access.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def calendar_health() -> HealthResponse:
    settings = load_settings()
    capabilities, helper_available, helper_compiled = _capabilities()
    access_status = "helper_unavailable"
    can_read_events = False
    can_write_events = False
    can_edit_existing_alarms = False
    permission_error: str | None = None
    permission_suggestion: str | None = None
    permission_client: str | None = None
    if helper_available:
        try:
            access_payload = _bridge().calendar_access_status()
            access_status = str(access_payload.get("status", "unknown"))
            can_read_events = bool(access_payload.get("can_read_events", False))
            can_write_events = bool(access_payload.get("can_write_events", False))
            can_edit_existing_alarms = can_read_events and can_write_events
            permission_client = access_payload.get("tcc_client")
            if not can_read_events:
                message = access_payload.get("message")
                suggestion = access_payload.get("suggestion")
                permission_error = message if isinstance(message, str) else None
                permission_suggestion = suggestion if isinstance(suggestion, str) else None
        except CalendarBridgeError as exc:
            access_status = "helper_error"
            permission_error = exc.message
            permission_suggestion = exc.suggestion
    return HealthResponse(
        server_name=settings.server_name,
        version=settings.version,
        safety_mode=settings.safety_mode,
        safety_mode_warning=safety_mode_warning(SAFETY_ENV_VAR, settings.safety_mode),
        write_allowed_calendars=list(settings.write_allowed_calendars),
        capabilities=capabilities,
        helper_available=helper_available,
        helper_compiled=helper_compiled,
        access_status=access_status,
        can_read_events=can_read_events,
        can_write_events=can_write_events,
        can_edit_existing_alarms=can_edit_existing_alarms,
        permission_error=permission_error,
        permission_suggestion=permission_suggestion,
        permission_client=str(permission_client) if permission_client else None,
    )


@mcp.tool(
    title="Calendar Permission Guide",
    description="Explain how to grant Apple Calendar permission on macOS.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def calendar_permission_guide() -> dict[str, object]:
    return helper_permission_guide("calendar", "Calendars", "Calendar", CALENDAR_HELPER_BUNDLE)


@mcp.tool(
    title="Calendar Recheck Permissions",
    description="Recheck Calendar access after the user changes macOS permissions, and notify the client that Calendar resources changed.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
async def calendar_recheck_permissions(ctx: Context) -> HealthResponse:
    await ctx.report_progress(25, 100, "Rechecking Calendar access")
    response = calendar_health()
    await notify_resources_changed(ctx)
    await ctx.report_progress(100, 100, "Done")
    return response


@mcp.tool(
    title="List Calendars",
    description="List calendars. IDs can change when Calendar access changes.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def calendar_list_calendars() -> CalendarListResponse | ErrorResponse:
    try:
        ensure_action_allowed("calendar_list_calendars")
        calendars = _visible_calendars()
        return CalendarListResponse(calendars=calendars, count=len(calendars))
    except (SafetyError, CalendarBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="List Events",
    description="List calendar events in a time window. To find when something is, such as a dentist appointment, pass query and a window of up to a year.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def calendar_list_events(
    start_iso: Annotated[str, Field(description=f"Window start. {_ISO_DATETIME}")],
    end_iso: Annotated[str, Field(description=f"Window end, in the same format, at most {MAX_LIST_WINDOW_DAYS} days later.")],
    calendar_id: Annotated[str | None, Field(description=f"Only this calendar. {_CALENDAR_ID_DESCRIPTION}")] = None,
    limit: Annotated[int | str, Field(description=_LIMIT_DESCRIPTION)] = 100,
    query: Annotated[str | None, Field(description="Words to find in the title, location or notes.")] = None,
) -> EventListResponse | ErrorResponse:
    try:
        limit_value = _coerce_int_arg("limit", limit, minimum=1, maximum=MAX_LIST_EVENTS_LIMIT)
        ensure_action_allowed("calendar_list_events", _calendar_name_from_id(calendar_id))
        start_value, end_value = _validate_time_window(start_iso, end_iso, max_span=timedelta(days=MAX_LIST_WINDOW_DAYS))
        events, unread = _list_visible_events(start_value, end_value, calendar_id=calendar_id, limit=limit_value, query=query)
        # "dentist appointment" must not hide an event called "Dentist".
        any_word = not events and len((query or "").split()) > 1
        if any_word:
            events, unread = _list_visible_events(start_value, end_value, calendar_id=calendar_id, limit=limit_value, query=query, any_word=True)
        return EventListResponse(events=events, count=len(events), unread_calendars=unread, some_words_only=any_word and bool(events))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except CalendarBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response(
            "INVALID_INPUT",
            str(exc),
            f"Provide valid ISO datetimes within {MAX_LIST_WINDOW_DAYS} days and a limit between 1 and {MAX_LIST_EVENTS_LIMIT}.",
        )


@mcp.tool(
    title="Find Free Time",
    description="Find when the user is free or available: gaps between events long enough for a meeting. Every timed event counts as busy, even one marked free, cancelled or declined. All-day events do not; see all_day_events.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def calendar_find_free_time(
    start_iso: Annotated[str, Field(description=f"Window start. {_ISO_DATETIME}")],
    end_iso: Annotated[str, Field(description=f"Window end, in the same format, at most {MAX_LIST_WINDOW_DAYS} days later.")],
    duration_minutes: Annotated[int | str, Field(description="Shortest gap to return.")],
    daily_hours: Annotated[str | None, Field(description="Only these hours of each day, in the Mac's time zone, such as 09:00-17:00.")] = None,
    calendar_ids: Annotated[list[str] | None, Field(description="Only count these calendars. Omit for all.")] = None,
    limit: Annotated[int | str, Field(description="Most gaps to return.")] = 20,
) -> FreeTimeResponse | ErrorResponse:
    try:
        ensure_action_allowed("calendar_find_free_time")
        time.tzset()  # The Mac may have changed time zone since this server started.
        shortest = timedelta(minutes=_coerce_int_arg("duration_minutes", duration_minutes, minimum=1))
        limit_value = _coerce_int_arg("limit", limit, minimum=1)
        hours = _parse_daily_hours(daily_hours) if daily_hours else None
        start, end = map(parse_iso_datetime, _validate_time_window(start_iso, end_iso, max_span=timedelta(days=MAX_LIST_WINDOW_DAYS)))
        bridge = _bridge()
        events = bridge.list_all_events(start, end)
        hidden = 0
        allowed = load_settings().allowed_calendars
        if allowed or calendar_ids:
            calendars = bridge.list_calendars()
            visible = [calendar for calendar in calendars if not allowed or calendar.name in allowed]
            hidden = len(calendars) - len(visible)
            counted = [match_calendar(visible, item) for item in calendar_ids] if calendar_ids else visible
            counted_ids = {calendar.calendar_id for calendar in counted}
            events = [event for event in events if event.calendar_id in counted_ids]
        timed = [(parse_iso_datetime(event.start), parse_iso_datetime(event.end)) for event in events if not event.all_day]
        free = free_periods(timed, start, end, shortest, hours)
        page = free[:limit_value]
        return FreeTimeResponse(
            free=[
                FreePeriod(
                    start=opens.astimezone().isoformat(timespec="seconds"),
                    end=closes.astimezone().isoformat(timespec="seconds"),
                    minutes=int((closes - opens).total_seconds() // 60),
                )
                for opens, closes in page
            ],
            count=len(page),
            has_more=len(free) > len(page),
            all_day_events=[
                AllDayEvent(
                    title=event.title,
                    calendar_name=event.calendar_name,
                    first_day=parse_iso_datetime(event.start).astimezone().date().isoformat(),
                    last_day=parse_iso_datetime(event.end).astimezone().date().isoformat(),
                )
                for event in events
                if event.all_day and any(parse_iso_datetime(event.start) < closes and parse_iso_datetime(event.end) > opens for opens, closes in page)
            ],
            hidden_calendars=hidden,
        )
    except (SafetyError, CalendarBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), f"Provide valid ISO datetimes within {MAX_LIST_WINDOW_DAYS} days and a duration of 1 minute or more.")


@mcp.tool(
    title="Get Event",
    description="Get one calendar event in full.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def calendar_get_event(event_id: Annotated[str, Field(description=_EVENT_ID_DESCRIPTION)]) -> EventResponse | ErrorResponse:
    try:
        ensure_action_allowed("calendar_get_event")
        event = _bridge().get_event(event_id)
        ensure_action_allowed("calendar_get_event", event.calendar_name)
        return EventResponse(event=event)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except CalendarBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Create Event",
    description="Create a calendar event.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def calendar_create_event(
    title: Annotated[str, Field(description=_TITLE_DESCRIPTION)],
    start_iso: Annotated[str, Field(description=f"Start. {_ISO_DATETIME}")],
    end_iso: Annotated[str, Field(description="End, in the same format.")],
    calendar_id: Annotated[str, Field(description="From calendar_list_calendars, or a calendar name only one calendar has.")],
    notes: Annotated[str | None, Field(description=_NOTES_DESCRIPTION)] = None,
    location: Annotated[str | None, Field(description=_LOCATION_DESCRIPTION)] = None,
    all_day: Annotated[bool, Field(description="True for an all-day event.")] = False,
    recurrence: Annotated[dict[str, object] | None, Field(description=_RECURRENCE_DESCRIPTION)] = None,
    alarms: Annotated[
        list[dict[str, object]] | None,
        Field(description=_ALARMS_DESCRIPTION),
    ] = None,
) -> EventResponse | ErrorResponse:
    try:
        if not title.strip():
            raise ValueError("title must not be empty")
        ensure_action_allowed("calendar_create_event", _calendar_name_from_id(calendar_id))
        start_value, end_value = _validate_time_window(start_iso, end_iso)
        alarms_value = _validate_alarms(alarms)
        event = _bridge().create_event(
            title=title.strip(),
            calendar_id=calendar_id,
            start_iso=start_value,
            end_iso=end_value,
            notes=notes,
            location=location,
            all_day=all_day,
            recurrence=recurrence,
            alarms=alarms_value,
        )
        return EventResponse(event=event)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except CalendarBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), "Provide a non-empty title, valid ISO datetimes, and well-formed alarms.")


@mcp.tool(
    title="Update Event",
    description="Change a calendar event. Fields you omit stay as they are. " + _RECURRING_SCOPE_NOTE,
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def calendar_update_event(
    event_id: Annotated[str, Field(description=_EVENT_ID_DESCRIPTION)],
    title: Annotated[str | None, Field(description="New title.")] = None,
    start_iso: Annotated[str | None, Field(description=f"New start. {_ISO_DATETIME}")] = None,
    end_iso: Annotated[str | None, Field(description="New end, in the same format.")] = None,
    calendar_id: Annotated[
        str | None,
        Field(description=f"Calendar to move it to. {_CALENDAR_ID_DESCRIPTION}"),
    ] = None,
    notes: Annotated[str | None, Field(description="New notes, replacing the old ones.")] = None,
    location: Annotated[str | None, Field(description="New location.")] = None,
    all_day: Annotated[bool | None, Field(description="True for all-day, false for timed.")] = None,
    recurrence: Annotated[dict[str, object] | None, Field(description=f"{_RECURRENCE_DESCRIPTION} Replaces the old rule.")] = None,
    alarms: Annotated[
        list[dict[str, object]] | None,
        Field(description=f"{_ALARMS_DESCRIPTION} Replaces the old alarms; [] clears them."),
    ] = None,
    scope: Annotated[RecurringScope | None, Field(description=_SCOPE_DESCRIPTION)] = None,
    occurrence_start_iso: Annotated[str | None, Field(description=_OCCURRENCE_START_DESCRIPTION)] = None,
    choice: Annotated[ElicitationResult[RecurringScopeChoice], Resolve(_ask_update_scope)] = _NOT_ASKED,
) -> EventResponse | ErrorResponse:
    try:
        ensure_action_allowed("calendar_update_event", _event_owner_calendar(event_id))
        if not isinstance(choice, AcceptedElicitation):
            return _declined("changed")
        if calendar_id is not None:
            ensure_action_allowed("calendar_update_event", _calendar_name_from_id(calendar_id))
        alarms_value = _validate_alarms(alarms)
        event = _bridge().update_event(
            event_id,
            title=title,
            start_iso=start_iso,
            end_iso=end_iso,
            calendar_id=calendar_id,
            notes=notes,
            location=location,
            all_day=all_day,
            recurrence=recurrence,
            alarms=alarms_value,
            scope=_chosen_scope(choice, scope),
            occurrence_start_iso=occurrence_start_iso,
        )
        return EventResponse(event=event)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except CalendarBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), "Provide well-formed alarms and valid ISO datetimes.")


@mcp.tool(
    title="Delete Event",
    description=f"Delete a calendar event. {_RECURRING_SCOPE_NOTE}",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def calendar_delete_event(
    event_id: Annotated[str, Field(description=_EVENT_ID_DESCRIPTION)],
    scope: Annotated[RecurringScope | None, Field(description=_SCOPE_DESCRIPTION)] = None,
    occurrence_start_iso: Annotated[str | None, Field(description=_OCCURRENCE_START_DESCRIPTION)] = None,
    choice: Annotated[ElicitationResult[RecurringScopeChoice], Resolve(_ask_delete_scope)] = _NOT_ASKED,
) -> DeleteEventResponse | ErrorResponse:
    try:
        ensure_action_allowed("calendar_delete_event", _event_owner_calendar(event_id))
        if not isinstance(choice, AcceptedElicitation):
            return _declined("deleted")
        result = _bridge().delete_event(
            event_id, scope=_chosen_scope(choice, scope), occurrence_start_iso=occurrence_start_iso,
        )
        return DeleteEventResponse(
            deleted=result.deleted, event_id=event_id, scope=result.scope, occurrence_start=result.occurrence_start,
        )
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except CalendarBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


install_prompt_tools(mcp, domain="calendar")
TOOL_DISCOVERY = install_search_first_discovery(
    mcp,
    server_name="Apple Calendar",
    domain="calendar",
)


def main() -> None:
    transport = os.environ.get("APPLE_CALENDAR_MCP_TRANSPORT", "stdio")
    if transport == "streamable-http":
        mcp.run(
            transport="streamable-http",
            host=require_loopback_host(os.environ.get("APPLE_CALENDAR_MCP_HOST", "127.0.0.1")),
            port=int(os.environ.get("APPLE_CALENDAR_MCP_PORT", "8730")),
            json_response=True,
            stateless_http=False,
        )
        return
    mcp.run(transport="stdio")
