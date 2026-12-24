import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from apple_calendar_mcp import tools
from apple_calendar_mcp.calendar_bridge import CalendarBridge
from apple_calendar_mcp.config import load_settings


@pytest.fixture(autouse=True)
def chicago(monkeypatch):
    with monkeypatch.context() as context:
        context.setenv("TZ", "America/Chicago")
        time.tzset()
        load_settings.cache_clear()
        yield
    time.tzset()
    load_settings.cache_clear()


def event(start: str, end: str, calendar: str = "work", all_day: bool = False, event_id: str = "") -> dict[str, object]:
    return {"event_id": event_id or start, "title": "T", "calendar_id": calendar, "calendar_name": calendar, "start": start, "end": end, "all_day": all_day}


@pytest.fixture
def helper(monkeypatch, tmp_path):
    """A Calendar helper that answers like the real one: events that touch the window, earliest first, 500 at most."""
    events: list[dict[str, object]] = []
    access = {"can_read_events": True}

    def run(self, command, *args):
        if command == "calendar-access-status":
            return access
        if command == "list-calendar-calendars":
            return {"items": [{"calendar_id": name, "title": name} for name in ("work", "home")]}
        request = json.loads(args[0])
        start, end = datetime.fromisoformat(request["start"]), datetime.fromisoformat(request["end"])
        inside = [item for item in events if datetime.fromisoformat(item["start"]) < end and datetime.fromisoformat(item["end"]) >= start]
        return {"items": sorted(inside, key=lambda item: datetime.fromisoformat(item["start"]))[: request["limit"]]}

    monkeypatch.setattr(CalendarBridge, "_run_helper", run)
    monkeypatch.setattr(tools, "_bridge", lambda: CalendarBridge(tmp_path / "a.swift", tmp_path))
    return SimpleNamespace(events=events, access=access)


def find(start: str, end: str, minutes: int = 30, **kwargs):
    result = tools.calendar_find_free_time(start, end, minutes, **kwargs)
    assert result.ok, result
    return [f"{period.start[5:16]} {period.end[5:16]}" for period in result.free], result


def test_gaps_between_events(helper) -> None:
    helper.events += [
        event("2026-03-02T08:00:00-06:00", "2026-03-02T09:30:00-06:00"),  # began before the window
        event("2026-03-02T10:00:00-06:00", "2026-03-02T12:00:00-06:00"),
        event("2026-03-02T10:30:00-06:00", "2026-03-02T11:00:00-06:00"),  # inside the one before
        event("2026-03-02T12:15:00-06:00", "2026-03-02T13:00:00-06:00"),  # leaves a gap that is too short
        event("2026-03-02T14:00:00-06:00", "2026-03-02T14:00:00-06:00"),  # takes no time
        event("2026-03-02T21:00:00Z", "2026-03-02T21:30:00Z"),  # 15:00 in Chicago
    ]
    free, result = find("2026-03-02T09:00:00", "2026-03-02T17:00:00")
    assert free == ["03-02T09:30 03-02T10:00", "03-02T13:00 03-02T15:00", "03-02T15:30 03-02T17:00"]
    assert [period.minutes for period in result.free] == [30, 120, 90]


def test_daily_hours_keep_their_wall_time_when_the_clocks_change(helper) -> None:
    helper.events.append(event("2026-03-08T14:00:00Z", "2026-03-08T15:00:00Z"))  # 09:00 on the first summer day
    free, result = find("2026-03-07T12:00:00-06:00", "2026-03-10T00:00:00-05:00", daily_hours="9:00-17:00")
    assert free == ["03-07T12:00 03-07T17:00", "03-08T10:00 03-08T17:00", "03-09T09:00 03-09T17:00"]
    assert [period.start[-6:] for period in result.free] == ["-06:00", "-05:00", "-05:00"]
    overnight, result = find("2026-03-08T00:00:00", "2026-03-08T04:00:00")
    assert overnight == ["03-08T00:00 03-08T04:00"] and result.free[0].minutes == 180


def test_all_day_events_are_listed_instead_of_blocking(helper) -> None:
    helper.events += [
        event("2026-03-01T06:00:00Z", "2026-03-03T05:59:59Z", all_day=True),
        event("2026-03-03T06:00:00Z", "2026-03-04T05:59:59Z", all_day=True),
    ]
    free, result = find("2026-03-02T00:00:00", "2026-03-04T00:00:00", daily_hours="09:00-17:00", limit=1)
    assert free == ["03-02T09:00 03-02T17:00"] and result.has_more
    assert [(item.first_day, item.last_day) for item in result.all_day_events] == [("2026-03-01", "2026-03-02")]


def test_only_the_chosen_and_allowed_calendars_count(helper, monkeypatch) -> None:
    helper.events += [
        event("2026-03-02T09:00:00-06:00", "2026-03-02T10:00:00-06:00", "work"),
        event("2026-03-02T11:00:00-06:00", "2026-03-02T12:00:00-06:00", "home"),
    ]
    window = ("2026-03-02T09:00:00", "2026-03-02T12:00:00")
    assert find(*window)[0] == ["03-02T10:00 03-02T11:00"]
    assert find(*window, calendar_ids=["home"])[0] == ["03-02T09:00 03-02T11:00"]

    monkeypatch.setenv("APPLE_CALENDAR_MCP_ALLOWED_CALENDARS", "work")
    load_settings.cache_clear()
    free, result = find(*window)
    assert free == ["03-02T10:00 03-02T12:00"] and result.hidden_calendars == 1
    assert tools.calendar_find_free_time(*window, 30, calendar_ids=["home"]).error.error_code == "CALENDAR_NOT_FOUND"


def test_every_event_counts_when_the_helper_stops_at_its_maximum(helper) -> None:
    start = datetime.fromisoformat("2026-03-02T00:00:00-06:00")
    for index in range(1200):
        begins = start + timedelta(hours=index)
        helper.events.append(event(begins.isoformat(), (begins + timedelta(hours=1)).isoformat()))
    free, _ = find(start.isoformat(), (start + timedelta(hours=1202)).isoformat())
    assert free == ["04-21T01:00 04-21T03:00"]


def test_no_answer_when_events_could_be_missing(helper) -> None:
    window = ("2026-03-02T09:00:00-06:00", "2026-03-02T12:00:00-06:00", 30)
    helper.events += [event("2026-03-02T09:00:00-06:00", "2026-03-02T10:00:00-06:00", event_id=str(index)) for index in range(501)]
    assert tools.calendar_find_free_time(*window).error.error_code == "TOO_MANY_EVENTS"
    helper.access["can_read_events"] = False
    assert tools.calendar_find_free_time(*window).error.error_code == "FULL_ACCESS_REQUIRED"


@pytest.mark.parametrize("hours", ["9-17", "17:00-09:00", "09:00", "09:00-17:00-18:00"])
def test_bad_daily_hours_are_explained(helper, hours) -> None:
    error = tools.calendar_find_free_time("2026-03-02T09:00:00", "2026-03-02T12:00:00", 30, daily_hours=hours).error
    assert error.error_code == "INVALID_INPUT" and "daily_hours" in error.message


def test_query_finds_an_event_behind_more_than_the_helper_returns_at_once(helper) -> None:
    start = datetime.fromisoformat("2026-03-02T00:00:00-06:00")
    for index in range(1200):
        begins = start + timedelta(hours=index)
        helper.events.append(event(begins.isoformat(), (begins + timedelta(hours=1)).isoformat()))
    helper.events[1100] |= {"title": "Dentist", "location": "Main Street", "notes": "Bring the CARD"}
    window = (start.isoformat(), (start + timedelta(days=366)).isoformat())

    def found(query: str) -> list[str]:
        return [item.title for item in tools.calendar_list_events(*window, query=query, limit=1).events]

    assert found("DENTIST") == found("card main dentist") == ["Dentist"]
    assert found("airport") == found("airport hotel") == []
    # "Dentist" is still the answer to "dentist appointment", but the result says that it is a guess.
    assert found("dentist appointment") == ["Dentist"]
    assert tools.calendar_list_events(*window, query="dentist appointment").some_words_only is True
    assert tools.calendar_list_events(*window, query="main dentist").some_words_only is False
    assert found(" ") == ["T"]
