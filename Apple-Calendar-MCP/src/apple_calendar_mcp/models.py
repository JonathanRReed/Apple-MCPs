from typing import Literal

from pydantic import BaseModel, Field, PrivateAttr

from apple_mcp_common.errors import ErrorResponse as ErrorResponse
from apple_mcp_common.errors import ToolError as ToolError


class HealthResponse(BaseModel):
    ok: Literal[True] = True
    server_name: str
    version: str
    safety_mode: str
    safety_mode_warning: str | None = Field(default=None, description="Set when the configured safety value was invalid or blank and the server fell back to a safer mode")
    write_allowed_calendars: list[str] = []
    transport: str = "stdio"
    capabilities: list[str]
    helper_available: bool
    helper_compiled: bool
    access_status: str
    can_read_events: bool
    can_write_events: bool
    can_edit_existing_alarms: bool = False
    alarm_edit_backend: Literal["native_eventkit"] = "native_eventkit"
    permission_error: str | None = None
    permission_suggestion: str | None = None
    # The app macOS checks for Calendar access: the app running this server, or the helper itself.
    permission_client: str | None = None


class CalendarInfo(BaseModel):
    calendar_id: str
    name: str
    source_title: str | None = None
    color_hex: str | None = None
    writable: bool | None = None


class CalendarListResponse(BaseModel):
    ok: Literal[True] = True
    calendars: list[CalendarInfo]
    count: int


class RecurrenceInfo(BaseModel):
    frequency: str
    interval: int
    end_date: str | None = None


class AttendeeInfo(BaseModel):
    name: str | None = None
    email: str | None = None
    status: str


class AlarmInfo(BaseModel):
    type: Literal["absolute", "relative", "location"]
    offset_minutes: int | None = None
    absolute: str | None = None
    proximity: str | None = None
    location_title: str | None = None


class EventSummary(BaseModel):
    event_id: str
    title: str
    calendar_id: str
    calendar_name: str
    start: str
    end: str
    all_day: bool
    location: str | None = None
    availability: str | None = None
    alarms: list[AlarmInfo] | None = None
    recurring: bool | None = Field(
        default=None,
        description="True when the event repeats or is one edited occurrence of a repeating event; null when unknown",
    )


class EventDetail(EventSummary):
    _identifier_provider: str | None = PrivateAttr(default=None)
    notes: str | None = None
    recurrence_rule: RecurrenceInfo | None = None
    attendees: list[AttendeeInfo] | None = None


class EventListResponse(BaseModel):
    ok: Literal[True] = True
    events: list[EventSummary]
    count: int
    unread_calendars: list[str] = Field(default_factory=list, description="Calendars that could not be read, so their events are missing from this list")
    some_words_only: bool = Field(default=False, description="True if no event has every word of query. These events have at least one of the words, so check that they are what was asked for")


class FreePeriod(BaseModel):
    start: str
    end: str
    minutes: int


class AllDayEvent(BaseModel):
    title: str
    calendar_name: str
    first_day: str
    last_day: str


class FreeTimeResponse(BaseModel):
    ok: Literal[True] = True
    free: list[FreePeriod]
    count: int
    has_more: bool = Field(description="True if there are more free periods. Search again from the end of the last one, or raise limit.")
    all_day_events: list[AllDayEvent] = Field(description="All-day events during these free periods. They are not counted as busy: check for a trip or a day off.")
    hidden_calendars: int = Field(description="Number of calendars this server may not read. Their events are not counted as busy.")


class EventResponse(BaseModel):
    ok: Literal[True] = True
    event: EventDetail


class DeleteEventResponse(BaseModel):
    ok: Literal[True] = True
    deleted: bool
    event_id: str
    scope: str | None = Field(default=None, description="Which occurrences of a repeating event were deleted: occurrence, following or series")
    occurrence_start: str | None = Field(default=None, description="Start of the occurrence the deletion applied from")


class UpdateEventResponse(BaseModel):
    ok: Literal[True] = True
    event: EventDetail
