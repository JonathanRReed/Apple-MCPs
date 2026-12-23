import json
import shutil
import subprocess
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote, unquote

import pytest

from apple_calendar_mcp import calendar_bridge as calendar_bridge_module
from apple_calendar_mcp import tools
from apple_calendar_mcp.calendar_bridge import CalendarBridge, CalendarBridgeError, match_calendar
from apple_calendar_mcp.models import CalendarInfo

_EVENT_PAYLOAD = {
    "event_id": "event-123",
    "title": "Planning",
    "calendar_id": "calendar-1",
    "calendar_name": "Work",
    "start": "2026-03-27T10:00:00-05:00",
    "end": "2026-03-27T10:30:00-05:00",
    "all_day": False,
}


def _capture_bridge(monkeypatch, captured: dict[str, object], response: dict[str, object] | None = None) -> CalendarBridge:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        if command == "calendar-access-status":
            return {"status": "authorized", "can_read_events": True, "can_write_events": True}
        if command == "list-calendar-calendars":
            return {"items": [{"calendar_id": "calendar-1", "title": "Work", "allows_content_modifications": True}]}
        captured["command"] = command
        captured["request"] = json.loads(args[-1])
        return {**_EVENT_PAYLOAD, **(response or {})}

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    return bridge


def test_get_event_falls_back_on_event_not_found(monkeypatch) -> None:
    # The concrete bug this closes: under write-only Calendar access, ids
    # only ever come from the JXA read fallback (a calendar NAME plus the
    # AppleScript event uid), so store.event(withIdentifier:) in the native
    # Swift helper can never resolve them and always raises EVENT_NOT_FOUND,
    # even for an id that is perfectly valid in the fallback's own world.
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        raise CalendarBridgeError("EVENT_NOT_FOUND", "missing")

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        return {
            "event_id": "applescript-uid-1",
            "title": "Fallback event",
            "calendar_id": "Home",
            "calendar_name": "Home",
            "start": "2026-03-27T15:00:00+00:00",
            "end": "2026-03-27T15:30:00+00:00",
            "all_day": False,
            "location": None,
            "notes": None,
        }

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    event = bridge.get_event("applescript-uid-1")

    assert event.event_id == "applescript-uid-1"
    assert event.calendar_name == "Home"


def test_create_event_falls_back_when_calendar_id_is_a_name(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        raise CalendarBridgeError("CALENDAR_NOT_FOUND", "No calendar matched 'Privat'.")

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        return {
            "event_id": "new-uid-1",
            "title": args[1],
            "calendar_id": args[0],
            "calendar_name": args[0],
            "start": "2028-06-01T09:00:00+00:00",
            "end": "2028-06-01T09:30:00+00:00",
            "all_day": False,
            "location": None,
            "notes": None,
        }

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    event = bridge.create_event(
        title="Telekom pruefen",
        calendar_id="Privat",
        start_iso="2028-06-01T09:00:00Z",
        end_iso="2028-06-01T09:30:00Z",
    )

    assert event.event_id == "new-uid-1"
    assert event.calendar_id == "Privat"


def test_delete_event_falls_back_on_event_not_found(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        raise CalendarBridgeError("EVENT_NOT_FOUND", "missing")

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        return {"deleted": True}

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    assert bridge.delete_event("applescript-uid-1").deleted is True


def test_not_found_skips_jxa_fallback_with_full_read_access(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        if command == "calendar-access-status":
            return {"status": "full_access", "can_read_events": True, "can_write_events": True}
        raise CalendarBridgeError("EVENT_NOT_FOUND", "missing")

    def fail_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        raise AssertionError("JXA fallback must not run when native read access is confirmed")

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fail_jxa)

    for call in (lambda: bridge.get_event("E99452A7-8023-4A72-9813-CAA34AE1FF75"),
                 lambda: bridge.delete_event("E99452A7-8023-4A72-9813-CAA34AE1FF75")):
        try:
            call()
        except CalendarBridgeError as exc:
            assert exc.error_code == "EVENT_NOT_FOUND"
        else:
            raise AssertionError("Expected EVENT_NOT_FOUND")


def test_legacy_and_ambiguous_ids_keep_jxa_fallback_with_full_read_access(monkeypatch) -> None:
    # Older releases issued "applescript::<calendar>::<uid>" ids; they are not
    # v2 tokens and EventKit can never resolve them, so automation must still
    # handle them after full access is granted. A Calendar.app UID that the
    # helper reports as shared by several events also needs automation.
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    native_errors = {
        "applescript::Work::uid-1": "EVENT_NOT_FOUND",
        "shared-uid": "EVENT_ID_AMBIGUOUS",
    }
    jxa_calls: list[str] = []

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        if command == "calendar-access-status":
            return {"status": "full_access", "can_read_events": True, "can_write_events": True}
        raise CalendarBridgeError(native_errors[args[0]], "native miss")

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        jxa_calls.append(args[0] if args else "")
        return {
            "event_id": args[0],
            "title": "Legacy",
            "calendar_id": "Work",
            "calendar_name": "Work",
            "start": "2026-03-27T15:00:00+00:00",
            "end": "2026-03-27T15:30:00+00:00",
            "all_day": False,
            "location": None,
            "notes": None,
        }

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    for event_id in native_errors:
        assert bridge.get_event(event_id).title == "Legacy"
    assert len(jxa_calls) == 2


def test_get_event_normalizes_recurrence_and_attendees(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        assert command == "get-calendar-event"
        return {
            "event_id": "event-123",
            "title": "Weekly sync",
            "calendar_id": "calendar-1",
            "calendar_name": "Work",
            "start": "2026-03-27T10:00:00-05:00",
            "end": "2026-03-27T10:30:00-05:00",
            "all_day": False,
            "recurrence_rule": {"frequency": "weekly", "interval": 1, "end_date": None},
            "attendees": [{"name": "Alex", "email": "alex@example.com", "status": "accepted"}],
        }

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)

    event = bridge.get_event("event-123")

    assert event.recurrence_rule is not None
    assert event.recurrence_rule.frequency == "weekly"
    assert event.attendees is not None
    assert event.attendees[0].email == "alex@example.com"


@pytest.fixture
def granted(monkeypatch):
    """A bridge whose grant one earlier call confirmed, and a function that changes the grant."""
    state = SimpleNamespace(access="full_access", calls=[], together=None)
    window = ("2026-03-27T00:00:00+00:00", "2026-03-28T00:00:00+00:00")

    def run_helper(self, command, *args):
        state.calls.append(command)
        if state.together:
            state.together.wait()
        if command == "calendar-access-status":
            return {"can_read_events": state.access == "full_access"}
        if state.access == "denied":
            raise CalendarBridgeError("PERMISSION_DENIED", "macOS denied Calendar access.")
        if state.access == "write_only":  # EventKit does not fail here.
            return {"items": []}
        return {"items": [{"event_id": "native", "calendar_id": "c1", "title": "Native", "start": window[0], "end": window[1]}]}

    monkeypatch.setattr(CalendarBridge, "_run_helper", run_helper)
    # The tools build a new bridge for every call.
    state.reads = {
        "calendars": lambda: [item.name for item in CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper")).list_calendars()],
        "events": lambda: [item.title for item in CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper")).list_events(*window)],
    }
    return state


@pytest.mark.parametrize("read", ["calendars", "events"])
def test_reads_run_with_the_access_check_once_it_has_passed(granted, read) -> None:
    assert granted.reads[read]() == ["Native"]
    # The check and the read wait for each other, so running one after another breaks the barrier.
    granted.together = Barrier(2, timeout=5)
    assert granted.reads[read]() == ["Native"]


@pytest.mark.parametrize("read", ["calendars", "events"])
@pytest.mark.parametrize("access", ["denied", "write_only"])
@pytest.mark.parametrize("automation", ["allowed", "denied"])
def test_a_revoked_grant_never_reads_as_an_empty_calendar(monkeypatch, granted, read, access, automation) -> None:
    def fallback(self, *args, **kwargs):
        if automation == "denied":
            raise CalendarBridgeError("AUTOMATION_PERMISSION_REQUIRED", "Allow Calendar automation.")
        return {"items": [{"event_id": "jxa", "calendar_id": "c1", "title": "Automation", "start": "2026-03-27T00:00:00+00:00", "end": "2026-03-27T01:00:00+00:00"}]}

    monkeypatch.setattr(CalendarBridge, "_fallback_list_calendars", fallback)
    monkeypatch.setattr(CalendarBridge, "_fallback_events_payload", fallback)
    assert granted.reads[read]() == ["Native"]

    granted.access = access
    for _ in range(2):
        if automation == "denied":
            with pytest.raises(CalendarBridgeError) as failure:
                granted.reads[read]()
            assert failure.value.error_code == "AUTOMATION_PERMISSION_REQUIRED"
        else:
            assert granted.reads[read]() == ["Automation"]
    # The second call after the change checks first and leaves the helper's data alone.
    assert granted.calls[-1] == "calendar-access-status"


def test_list_calendars_falls_back_when_helper_permissions_fail(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        raise CalendarBridgeError("PERMISSION_DENIED", "blocked")

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        return {
            "items": [
                {
                    "calendar_id": "Home",
                    "title": "Home",
                    "source_title": None,
                    "color_hex": None,
                    "allows_content_modifications": None,
                }
            ]
        }

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    calendars = bridge.list_calendars()

    assert len(calendars) == 1
    assert calendars[0].calendar_id == "Home"
    assert calendars[0].name == "Home"


def test_list_events_dedupes_single_calendar_fallback_results(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        raise CalendarBridgeError("HELPER_EXECUTION_FAILED", "blocked")

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        return {
            "items": [
                {
                    "event_id": "dup-1",
                    "title": "Appointment",
                    "calendar_id": "Home",
                    "calendar_name": "Home",
                    "start": "2026-03-27T15:00:00+00:00",
                    "end": "2026-03-27T15:30:00+00:00",
                    "all_day": False,
                    "location": "Desk",
                },
                {
                    "event_id": "dup-1",
                    "title": "Appointment",
                    "calendar_id": "Home",
                    "calendar_name": "Home",
                    "start": "2026-03-27T15:00:00+00:00",
                    "end": "2026-03-27T15:30:00+00:00",
                    "all_day": False,
                    "location": "Desk",
                },
            ]
        }

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    events = bridge.list_events("2026-03-27T10:00:00-05:00", "2026-03-27T12:00:00-05:00", "Home", 10)

    assert len(events) == 1
    assert events[0].event_id == "dup-1"


def test_list_events_aggregates_broad_fallback_by_calendar(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        raise CalendarBridgeError("HELPER_EXECUTION_FAILED", "blocked")

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(
        bridge,
        "_fallback_list_calendars",
        lambda: {
            "items": [
                {"calendar_id": "Work", "title": "Work"},
                {"calendar_id": "Personal", "title": "Personal"},
            ]
        },
    )

    def fake_fallback_list_events(start_iso: str, end_iso: str, calendar_id: str | None = None, limit: int = 100) -> dict[str, object]:
        if calendar_id == "Personal":
            raise CalendarBridgeError("APPLESCRIPT_FALLBACK_TIMEOUT", "slow")
        return {
            "items": [
                {
                    "event_id": "work-1",
                    "title": "Launch review",
                    "calendar_id": "Work",
                    "calendar_name": "Work",
                    "start": "2026-03-27T15:00:00+00:00",
                    "end": "2026-03-27T15:30:00+00:00",
                    "all_day": False,
                    "location": None,
                }
            ]
        }

    monkeypatch.setattr(bridge, "_fallback_list_events", fake_fallback_list_events)

    events = bridge.list_events("2026-03-27T10:00:00-05:00", "2026-03-27T12:00:00-05:00", limit=10)

    assert len(events) == 1
    assert events[0].event_id == "work-1"
    assert events[0].calendar_name == "Work"


_BATCH_EVENT = {
    "event_id": "event-123",
    "title": "Planning",
    "calendar_id": "calendar-1",
    "calendar_name": "Work",
    "start": "2026-03-27T10:00:00-05:00",
    "end": "2026-03-27T10:30:00-05:00",
    "all_day": False,
    "location": "Room 1",
}


def _batch_bridge(monkeypatch, captured, payload):
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        if command == "get-calendar-event":
            raise CalendarBridgeError("EVENT_NOT_FOUND", "explicit mocked native miss")
        captured["command"] = command
        captured["request"] = json.loads(args[0]) if args else None
        return payload

    def missing_fallback(event_id):
        raise CalendarBridgeError("EVENT_NOT_FOUND", "explicit mocked fallback miss")

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_fallback_get_event", missing_fallback)
    return bridge


def test_get_events_maps_a_reported_miss_to_none(monkeypatch) -> None:
    captured: dict[str, object] = {}
    bridge = _batch_bridge(monkeypatch, captured, {
        "count": 2,
        "items": [
            {"event_id": "event-123", "found": True, "event": _BATCH_EVENT},
            {"event_id": "gone-1", "found": False, "error_code": "EVENT_NOT_FOUND"},
        ],
    })

    resolved = bridge.get_events(["event-123", "gone-1"])

    assert resolved["event-123"] is not None
    assert resolved["gone-1"] is None


def test_get_events_omits_ids_the_helper_did_not_answer_for(monkeypatch) -> None:
    """Absence must not read as "gone". A caller that deletes a stored mapping
    on not-found has to be able to tell a positive miss from a non-answer."""
    captured: dict[str, object] = {}
    bridge = _batch_bridge(monkeypatch, captured, {
        "count": 1,
        "items": [{"event_id": "event-123", "found": True, "event": _BATCH_EVENT}],
    })

    resolved = bridge.get_events(["event-123", "never-mentioned"])

    assert "never-mentioned" not in resolved


def test_get_events_omits_unrecognized_entry_shapes(monkeypatch) -> None:
    captured: dict[str, object] = {}
    bridge = _batch_bridge(monkeypatch, captured, {
        "count": 2,
        "items": [
            {"event_id": "a", "found": True},
            {"event_id": "b", "found": False, "error_code": "SOMETHING"},
        ],
    })

    assert bridge.get_events(["a", "b"]) == {}


# The JXA update fallback assigns startDate and endDate one at a time, and
# Calendar.app validates after every single assignment. Moving an event later
# in the day used to write the new start while the old end was still in place,
# which is start > end, and Calendar rejected the whole update with -10025
# ("Das Anfangsdatum muss vor dem Enddatum liegen"). The two tests below run
# the JavaScript the bridge really generates against a Calendar.app stub that
# reproduces that validation, so a regression fails here instead of on a live
# calendar.
_JXA_CALENDAR_STUB = """
function makeEvent(uid, title, start, end) {
  const evt = {
    _uid: uid, _summary: title, _start: start, _end: end,
    _location: "", _description: "", _allday: false,
    uid: function () { return evt._uid; },
    delete: function () { throw new Error("unexpected delete"); }
  };
  const validate = function (start, end) {
    if (start >= end) {
      throw new Error("Failed to save event, with error [start date must be before end date] (-10025)");
    }
  };
  Object.defineProperty(evt, "startDate", {
    get: function () { return function () { return evt._start; }; },
    set: function (value) { validate(value, evt._end); evt._start = value; }
  });
  Object.defineProperty(evt, "endDate", {
    get: function () { return function () { return evt._end; }; },
    set: function (value) { validate(evt._start, value); evt._end = value; }
  });
  Object.defineProperty(evt, "summary", {
    get: function () { return function () { return evt._summary; }; },
    set: function (value) { evt._summary = value; }
  });
  Object.defineProperty(evt, "location", {
    get: function () { return function () { return evt._location; }; },
    set: function (value) { evt._location = value; }
  });
  Object.defineProperty(evt, "description", {
    get: function () { return function () { return evt._description; }; },
    set: function (value) { evt._description = value; }
  });
  Object.defineProperty(evt, "alldayEvent", {
    get: function () { return function () { return evt._allday; }; },
    set: function (value) { evt._allday = value; }
  });
  return evt;
}

const STUB_EVENT = makeEvent(
  "event-1", "Standup", new Date("2026-03-27T13:30:00Z"), new Date("2026-03-27T14:30:00Z")
);

const STUB_CALENDAR = {
  name: function () { return "Work"; },
  events: {
    whose: function (query) {
      return function () {
        return STUB_EVENT.uid() === query.uid ? [STUB_EVENT] : [];
      };
    },
    push: function () { throw new Error("unexpected push"); }
  }
};

function Application() {
  const calendars = function () { return [STUB_CALENDAR]; };
  calendars.byName = function (name) { return name === "Work" ? STUB_CALENDAR : null; };
  return {calendars: calendars, Event: function () { throw new Error("unexpected Event()"); }};
}
"""


def _run_jxa_update_in_node(script: str, event_id: str, fields_json: str) -> dict[str, object]:
    node = shutil.which("node")
    if node is None:  # pragma: no cover - depends on the developer machine
        pytest.skip("node is required to execute the generated JXA update script")

    harness = _JXA_CALENDAR_STUB + script + "\nconsole.log(run(process.argv.slice(2)));\n"
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as handle:
        handle.write(harness)
        harness_path = handle.name
    completed = subprocess.run(
        [node, harness_path, event_id, fields_json],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip())


def test_update_event_fallback_moves_event_later_without_invalid_intermediate_state(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    captured: dict[str, str] = {}

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        captured["script"] = script
        return _run_jxa_update_in_node(script, args[0], args[1])

    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    payload = bridge._fallback_update_event(
        "event-1",
        title=None,
        calendar_id=None,
        start_iso="2026-03-27T17:00:00Z",
        end_iso="2026-03-27T18:00:00Z",
        notes=None,
        location=None,
        all_day=None,
    )

    assert payload["start"] == "2026-03-27T17:00:00.000Z"
    assert payload["end"] == "2026-03-27T18:00:00.000Z"


def test_update_event_fallback_moves_event_earlier_without_invalid_intermediate_state(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        return _run_jxa_update_in_node(script, args[0], args[1])

    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    payload = bridge._fallback_update_event(
        "event-1",
        title=None,
        calendar_id=None,
        start_iso="2026-03-27T11:30:00Z",
        end_iso="2026-03-27T12:30:00Z",
        notes=None,
        location=None,
        all_day=None,
    )

    assert payload["start"] == "2026-03-27T11:30:00.000Z"
    assert payload["end"] == "2026-03-27T12:30:00.000Z"


def test_update_event_fallback_keeps_working_for_overlapping_and_single_bound_moves(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        return _run_jxa_update_in_node(script, args[0], args[1])

    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    def update(start_iso: str | None, end_iso: str | None) -> dict[str, object]:
        return bridge._fallback_update_event(
            "event-1",
            title=None,
            calendar_id=None,
            start_iso=start_iso,
            end_iso=end_iso,
            notes=None,
            location=None,
            all_day=None,
        )

    overlapping = update("2026-03-27T14:00:00Z", "2026-03-27T15:00:00Z")
    assert overlapping["start"] == "2026-03-27T14:00:00.000Z"
    assert overlapping["end"] == "2026-03-27T15:00:00.000Z"

    start_only = update("2026-03-27T14:00:00Z", None)
    assert start_only["start"] == "2026-03-27T14:00:00.000Z"
    assert start_only["end"] == "2026-03-27T14:30:00.000Z"

    end_only = update(None, "2026-03-27T16:00:00Z")
    assert end_only["start"] == "2026-03-27T13:30:00.000Z"
    assert end_only["end"] == "2026-03-27T16:00:00.000Z"

@pytest.mark.parametrize("event_ids", ["abc", b"abc", {"a"}, {"a": True}, None, 42, [""] , ["  "], ["a", None], ["a", 1]])
def test_batch_rejects_invalid_ids_before_lookup(monkeypatch, event_ids) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def unexpected(*args):
        raise AssertionError("invalid input must not reach a helper")

    monkeypatch.setattr(bridge, "_run_helper", unexpected)
    with pytest.raises(CalendarBridgeError) as failure:
        bridge.get_events(event_ids)
    assert failure.value.error_code == "INVALID_INPUT"


def test_batch_rejects_oversized_input_before_any_lookup(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def unexpected(*args):
        raise AssertionError("oversized input must not reach a helper")

    monkeypatch.setattr(bridge, "_run_helper", unexpected)
    for ids in (["a"] * 10001, ["small", "a" * 32768], ["small", "😀" * 3000]):
        with pytest.raises(CalendarBridgeError) as failure:
            bridge.get_events(ids)
        assert failure.value.error_code == "INVALID_INPUT"


@pytest.mark.parametrize("items", [
    None, {}, "items", [None], [42], [["not", "an", "object"]],
    [{"event_id": ["a"], "found": False, "error_code": "EVENT_NOT_FOUND"}],
    [{"event_id": "a", "error_code": "EVENT_NOT_FOUND"}],
    [{"event_id": "a", "found": 0, "error_code": "EVENT_NOT_FOUND"}],
    [{"event_id": "a", "found": 1, "event": {**_BATCH_EVENT, "event_id": "a"}}],
    [{"event_id": "a", "found": False, "error_code": "EVENT_NOT_FOUND", "event": {}}],
    [{"event_id": "a", "found": True, "event": {"event_id": "a"}}],
    [{"event_id": "a", "found": True, "event": {**_BATCH_EVENT, "event_id": "a", "all_day": "false"}}],
    [{"event_id": "a", "found": True, "error_code": "EVENT_NOT_FOUND", "event": {**_BATCH_EVENT, "event_id": "a"}}],
    [{"event_id": "unrequested", "found": False, "error_code": "EVENT_NOT_FOUND"}],
])
def test_batch_unanswered_or_malformed_entries_stay_unknown(monkeypatch, items) -> None:
    bridge = _batch_bridge(monkeypatch, {}, {"items": items})

    def unexpected(event_id):
        raise AssertionError("malformed entry must not trigger an absence-confirming lookup")

    monkeypatch.setattr(bridge, "get_event", unexpected)
    assert bridge.get_events(["a"]) == {}


@pytest.mark.parametrize("entries", [
    [
        {"event_id": "a", "found": True, "event": {**_BATCH_EVENT, "event_id": "a"}},
        {"event_id": "a", "found": False, "error_code": "EVENT_NOT_FOUND"},
    ],
    [
        {"event_id": "a", "found": False, "error_code": "EVENT_NOT_FOUND"},
        {"event_id": "a", "found": True, "event": {**_BATCH_EVENT, "event_id": "a"}},
    ],
    [
        {"event_id": "a", "found": False, "error_code": "EVENT_NOT_FOUND"},
        {"event_id": "a", "found": False, "error_code": "EVENT_NOT_FOUND"},
    ],
    [
        {"event_id": "a", "found": True, "event": {**_BATCH_EVENT, "event_id": "a"}},
        {"event_id": "a"},
    ],
])
def test_batch_duplicate_results_stay_unknown(monkeypatch, entries) -> None:
    bridge = _batch_bridge(monkeypatch, {}, {"items": entries})
    assert bridge.get_events(["a"]) == {}


@pytest.mark.parametrize("event_id", ["applescript::Work::2026-03-27T10:00:00Z::Planning", "jxa-uid-1"])
def test_batch_preserves_live_jxa_identifier_like_single_get(monkeypatch, event_id) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    live = {**_BATCH_EVENT, "event_id": event_id}
    calls = []

    def native(command, *args):
        calls.append(command)
        if command == "get-calendar-events":
            return {"items": [{"event_id": event_id, "found": False, "error_code": "EVENT_NOT_FOUND"}]}
        raise CalendarBridgeError("EVENT_NOT_FOUND", "native identifiers do not resolve JXA IDs")

    monkeypatch.setattr(bridge, "_run_helper", native)
    monkeypatch.setattr(bridge, "_fallback_get_event", lambda requested: dict(live))

    single = bridge.get_event(event_id)
    batch = bridge.get_events([event_id])

    assert batch[event_id].model_dump() == single.model_dump()
    if event_id.startswith("applescript::"):
        assert "get-calendar-events" not in calls


def test_batch_synthetic_canonical_alias_stays_unknown(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    monkeypatch.setattr(bridge, "get_event", lambda event_id: bridge._normalize_detail(_BATCH_EVENT))
    assert bridge.get_events(["applescript::Work::start::Planning"]) == {}


@pytest.mark.parametrize("error_code", ["PERMISSION_DENIED", "PERMISSION_UNKNOWN", "APPLESCRIPT_FALLBACK_TIMEOUT", "INVALID_HELPER_OUTPUT"])
def test_batch_native_miss_with_failed_confirmation_is_unknown(monkeypatch, error_code) -> None:
    bridge = _batch_bridge(monkeypatch, {}, {"items": [{"event_id": "a", "found": False, "error_code": "EVENT_NOT_FOUND"}]})

    def fail_confirmation(event_id):
        raise CalendarBridgeError(error_code, "unknown")

    monkeypatch.setattr(bridge, "get_event", fail_confirmation)
    assert bridge.get_events(["a"]) == {}


def test_batch_permission_failure_preserves_existing_single_get_fallback(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def native(command, *args):
        raise CalendarBridgeError("PERMISSION_DENIED", "native permission denied")

    monkeypatch.setattr(bridge, "_run_helper", native)
    monkeypatch.setattr(bridge, "_fallback_get_event", lambda event_id: {**_BATCH_EVENT, "event_id": event_id})

    assert bridge.get_events(["a"])["a"].model_dump() == bridge.get_event("a").model_dump()


def test_batch_transport_failure_remains_explicit(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def native(command, *args):
        raise CalendarBridgeError("HELPER_UNAVAILABLE", "transport failure")

    monkeypatch.setattr(bridge, "_run_helper", native)
    with pytest.raises(CalendarBridgeError) as failure:
        bridge.get_events(["a"])
    assert failure.value.error_code == "HELPER_UNAVAILABLE"


def test_batch_chunks_by_actual_encoded_bytes_and_dedupes_input(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    calls = []
    ids = ["first", *["é😀" * 100 + str(index) for index in range(90)]]

    def native(command, *args):
        assert command == "get-calendar-events"
        assert len(args[0].encode("utf-8")) <= bridge._MAX_BATCH_PAYLOAD_BYTES
        requested = json.loads(args[0])["event_ids"]
        calls.append(requested)
        return {"items": [
            {"event_id": event_id, "found": True, "event": {**_BATCH_EVENT, "event_id": event_id}}
            for event_id in requested
        ]}

    monkeypatch.setattr(bridge, "_run_helper", native)
    result = bridge.get_events([*ids, ids[0]])
    assert len(calls) > 1
    assert [event_id for call in calls for event_id in call] == ids
    assert list(result) == ids



def test_batch_canonical_native_id_is_confirmed_with_single_get(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    raw = {**_BATCH_EVENT, "event_id": "calendar-item-id"}
    calls = []

    def native(command, *args):
        calls.append((command, args))
        if command == "get-calendar-events":
            return {"items": [{"event_id": "event-identifier", "found": True, "event": raw}]}
        assert command == "get-calendar-event"
        assert args == ("event-identifier",)
        return dict(raw)

    monkeypatch.setattr(bridge, "_run_helper", native)
    expected = bridge.get_event("event-identifier")
    calls.clear()
    result = bridge.get_events(["event-identifier"])
    assert result["event-identifier"].model_dump() == expected.model_dump()
    assert [command for command, args in calls] == ["get-calendar-events", "get-calendar-event"]


@pytest.mark.parametrize("confirmation", ["missing", "permission", "other-id"])
def test_batch_unconfirmed_canonical_alias_stays_unknown(monkeypatch, confirmation) -> None:
    bridge = _batch_bridge(monkeypatch, {}, {"items": [{
        "event_id": "a", "found": True, "event": {**_BATCH_EVENT, "event_id": "canonical"},
    }]})

    def confirm(event_id):
        if confirmation == "missing":
            raise CalendarBridgeError("EVENT_NOT_FOUND", "conflicts with prior found assertion")
        if confirmation == "permission":
            raise CalendarBridgeError("PERMISSION_DENIED", "unknown")
        return bridge._normalize_detail({**_BATCH_EVENT, "event_id": "different"})

    monkeypatch.setattr(bridge, "get_event", confirm)
    assert bridge.get_events(["a"]) == {}


@pytest.mark.parametrize("canonical_id", [None, "", " ", 42])
def test_batch_invalid_canonical_ids_stay_unknown_without_confirmation(monkeypatch, canonical_id) -> None:
    bridge = _batch_bridge(monkeypatch, {}, {"items": [{
        "event_id": "a", "found": True, "event": {**_BATCH_EVENT, "event_id": canonical_id},
    }]})

    def unexpected(event_id):
        raise AssertionError("invalid record must not trigger confirmation")

    monkeypatch.setattr(bridge, "get_event", unexpected)
    assert bridge.get_events(["a"]) == {}


def test_unsupported_legacy_identifier_is_unknown_without_lookup(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def unexpected(*args):
        raise AssertionError("unsupported legacy identity must remain unknown")

    monkeypatch.setattr(bridge, "_run_helper", unexpected)
    assert bridge.get_events(["uid:Work:legacy-id"]) == {}


@pytest.mark.parametrize("error_code", ["PERMISSION_DENIED", "HELPER_COMPILE_FAILED", "HELPER_SOURCE_MISSING"])
def test_batch_unavailable_native_backend_cannot_confirm_opaque_id_absence(monkeypatch, error_code) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def native(command, *args):
        raise CalendarBridgeError(error_code, "native backend cannot answer")

    def fallback(event_id):
        raise CalendarBridgeError("EVENT_NOT_FOUND", "opaque native ID is not a JXA UID")

    monkeypatch.setattr(bridge, "_run_helper", native)
    monkeypatch.setattr(bridge, "_fallback_get_event", fallback)
    assert bridge.get_events(["opaque-native-id"]) == {}


def test_legacy_metadata_identifier_cannot_confirm_fallback_miss(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def native(command, *args):
        raise CalendarBridgeError("PERMISSION_DENIED", "native backend cannot answer")

    def fallback(event_id):
        raise CalendarBridgeError("EVENT_NOT_FOUND", "supported synthetic ID definitively missing")

    monkeypatch.setattr(bridge, "_run_helper", native)
    monkeypatch.setattr(bridge, "_fallback_get_event", fallback)
    event_id = "applescript::Work::2026-03-27T10:00:00.000Z::Missing"
    assert bridge.get_events([event_id]) == {}

_JXA_IDENTITY_STUB = """
const fixture = __FIXTURE__;
const writes = [];
const queries = [];
function makeEvent(data) {
  const event = {};
  if (Object.prototype.hasOwnProperty.call(data, "uid")) {
    event.uid = function () { return data.uid; };
  }
  if (Object.prototype.hasOwnProperty.call(data, "id")) {
    event.id = function () { return data.id; };
  }
  ["summary", "startDate", "endDate", "location", "description"].forEach(function(field) {
    const key = {summary: "title", startDate: "start", endDate: "end",
      location: "location", description: "notes"}[field];
    Object.defineProperty(event, field, {
      get: function () { return function () {
        return field === "startDate" || field === "endDate"
          ? new Date(data[key]) : (data[key] || "");
      }; },
      set: function (value) {
        writes.push({id: data.id, uid: data.uid, field: field});
        data[key] = value instanceof Date ? value.toISOString() : value;
      }
    });
  });
  Object.defineProperty(event, "alldayEvent", {
    set: function () { writes.push({id: data.id, field: "alldayEvent"}); }
  });
  event.delete = function () { writes.push({id: data.id, uid: data.uid, field: "delete"}); };
  return event;
}
const calendarObjects = fixture.calendars.map(function(data) {
  const events = data.events.map(makeEvent);
  const calendar = {name: function () { return data.name; }};
  if (Object.prototype.hasOwnProperty.call(data, "id")) {
    calendar.id = function () { return data.id; };
  }
  calendar.events = {
    whose: function (query) {
      return function () {
        queries.push(Object.keys(query));
        if (data.unsupported_id && Object.prototype.hasOwnProperty.call(query, "id")) {
          throw new Error("id property unsupported");
        }
        if (data.unverifiable && Object.prototype.hasOwnProperty.call(query, "id")) {
          return events;
        }
        return events.filter(function(event) {
          if (Object.prototype.hasOwnProperty.call(query, "uid")) {
            return typeof event.uid === "function" && event.uid() === query.uid;
          }
          if (Object.prototype.hasOwnProperty.call(query, "id")) {
            return typeof event.id === "function" && event.id() === query.id;
          }
          if (Object.prototype.hasOwnProperty.call(query, "summary")) {
            return event.summary() === query.summary &&
              event.startDate().getTime() === query.startDate.getTime();
          }
          return event.startDate() > query.startDate._greaterThan &&
            event.startDate() < query.startDate._lessThan;
        });
      };
    },
    push: function () { writes.push({field: "push"}); throw new Error("unexpected push"); }
  };
  return calendar;
});
function Application() {
  const calendars = function () { return calendarObjects; };
  calendars.byName = function (name) {
    return calendarObjects.find(function(cal) { return cal.name() === name; });
  };
  return {calendars: calendars, Event: function () {
    writes.push({field: "create"}); throw new Error("unexpected Event");
  }};
}
"""


def _identity_event(**fields):
    return {
        "title": "Planning", "start": "2026-03-27T10:00:00Z",
        "end": "2026-03-27T10:30:00Z", **fields,
    }


def _jxa_token(**fields):
    payload = {
        "v": 2, "calendar": {"kind": "name", "value": "Work"},
        "calendar_name": "Work", "kind": "id", "value": "left",
        "uid": None, "id": "left", **fields,
    }
    return "applescript::v2::" + quote(json.dumps(payload, separators=(",", ":")), safe="")


def _decode_jxa_token(event_id):
    return json.loads(unquote(event_id.removeprefix("applescript::v2::")))


def _identity_bridge(monkeypatch, tmp_path, calendars):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required to execute generated JXA")
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    state = {"writes": [], "queries": [], "native": [], "count": 0}

    def native(command, *args):
        state["native"].append(command)
        if command == "calendar-access-status":
            return {"can_read_events": False}
        if command == "get-calendar-events":
            return {"items": [
                {"event_id": event_id, "found": False, "error_code": "EVENT_NOT_FOUND"}
                for event_id in json.loads(args[0])["event_ids"]
            ]}
        raise CalendarBridgeError("EVENT_NOT_FOUND", "use the generated JXA fallback")

    def jxa(script, *args, timeout=None):
        state["count"] += 1
        path = tmp_path / f"identity-{state['count']}.js"
        stub = _JXA_IDENTITY_STUB.replace("__FIXTURE__", json.dumps({"calendars": calendars}))
        trailer = """
try {
  console.log(JSON.stringify({payload: JSON.parse(run(process.argv.slice(2))),
    writes: writes, queries: queries}));
} catch (error) {
  console.log(JSON.stringify({error: String(error), writes: writes, queries: queries}));
}
"""
        path.write_text(stub + script + trailer)
        completed = subprocess.run([node, str(path), *args], capture_output=True, text=True, check=False)
        assert completed.returncode == 0, completed.stderr
        result = json.loads(completed.stdout)
        state["writes"].extend(result["writes"])
        state["queries"].extend(result["queries"])
        if "error" in result:
            raise CalendarBridgeError("APPLESCRIPT_FALLBACK_FAILED", result["error"])
        return result["payload"]

    monkeypatch.setattr(bridge, "_run_helper", native)
    monkeypatch.setattr(bridge, "_run_jxa", jxa)
    return bridge, state


def _listed_ids(bridge):
    return [
        event.event_id for event in bridge.list_events(
            "2026-03-27T09:00:00+00:00", "2026-03-27T11:00:00+00:00", calendar_id="Work",
        )
    ]


@pytest.mark.parametrize("ids", [("left", "right"), (41, 42)])
def test_jxa_no_uid_twins_keep_distinct_strong_ids_and_batch_parity(monkeypatch, tmp_path, ids):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{
        "name": "Work", "id": "calendar-1",
        "events": [_identity_event(id=value) for value in ids],
    }])
    listed = _listed_ids(bridge)
    assert len(listed) == len(set(listed)) == 2
    assert [_decode_jxa_token(value)["value"] for value in listed] == list(ids)
    for event_id in listed:
        single = bridge.get_event(event_id)
        assert single.event_id == event_id
        assert bridge.get_events([event_id])[event_id].model_dump() == single.model_dump()
    assert "get-calendar-event" not in state["native"]
    assert state["writes"] == []


def test_jxa_uid_tokens_preserve_legacy_uid_and_numeric_id_aliases(monkeypatch, tmp_path):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{
        "name": "Work", "events": [_identity_event(uid="legacy-uid", id=41)],
    }])
    emitted = _listed_ids(bridge)[0]
    assert _decode_jxa_token(emitted)["kind"] == "uid"
    for requested in [emitted, "legacy-uid", "41"]:
        single = bridge.get_event(requested)
        assert single.event_id == emitted
        assert bridge.get_events([requested])[requested].model_dump() == single.model_dump()
    assert state["writes"] == []
    assert all(query in [["uid"], ["id"], ["startDate"]] for query in state["queries"])


@pytest.mark.parametrize("identity", [{"uid": None}, {"uid": None, "id": "same"}])
def test_jxa_unstable_or_duplicate_provider_ids_are_display_only(monkeypatch, tmp_path, identity):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{
        "name": "Work", "events": [_identity_event(**identity), _identity_event(**identity)],
    }])
    listed = _listed_ids(bridge)
    assert len(listed) == len(set(listed)) == 2
    assert all(_decode_jxa_token(value)["kind"] == "weak" for value in listed)
    assert bridge.get_events(listed) == {}
    for event_id in listed:
        with pytest.raises(CalendarBridgeError):
            bridge.update_event(event_id, title="wrong")
        with pytest.raises(CalendarBridgeError):
            bridge.delete_event(event_id)
    assert state["writes"] == []


@pytest.mark.parametrize("requested", ["left", "same-uid", "applescript::Work::2026-03-27T10:00:00.000Z::Planning"])
def test_jxa_legacy_collisions_refuse_read_batch_and_writes(monkeypatch, tmp_path, requested):
    if requested == "left":
        events = [_identity_event(uid="left", id="one"), _identity_event(uid="other", id="left")]
    elif requested == "same-uid":
        events = [_identity_event(uid="same-uid", id="one"), _identity_event(uid="same-uid", id="two")]
    else:
        events = [_identity_event(id="one"), _identity_event(id="two")]
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{"name": "Work", "events": events}])
    with pytest.raises(CalendarBridgeError, match="AMBIGUOUS"):
        bridge.get_event(requested)
    assert bridge.get_events([requested]) == {}
    with pytest.raises(CalendarBridgeError):
        bridge.update_event(requested, title="wrong")
    with pytest.raises(CalendarBridgeError):
        bridge.delete_event(requested)
    assert state["writes"] == []


def test_jxa_scoped_tokens_avoid_same_uid_in_another_calendar(monkeypatch, tmp_path):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [
        {"name": "Work", "id": "work", "events": [_identity_event(uid="same", id="work-event")]},
        {"name": "Personal", "id": "personal", "events": [_identity_event(uid="same", id="personal-event")]},
    ])
    event_id = _listed_ids(bridge)[0]
    assert bridge.get_events([event_id])[event_id].calendar_name == "Work"
    assert bridge.update_event(event_id, title="correct").calendar_name == "Work"
    assert bridge.delete_event(event_id).deleted is True
    assert [write["id"] for write in state["writes"]] == ["work-event", "work-event"]
    assert "update-calendar-event" not in state["native"]
    assert "delete-calendar-event" not in state["native"]
    with pytest.raises(CalendarBridgeError, match="AMBIGUOUS"):
        bridge.get_event("same")


def test_jxa_protocol_looking_legacy_uid_collision_is_not_actionable(monkeypatch, tmp_path):
    token = _jxa_token()
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{
        "name": "Work", "events": [
            _identity_event(id="left"), _identity_event(uid=token, id="shadow"),
        ],
    }])
    assert bridge.get_events([token]) == {}
    with pytest.raises(CalendarBridgeError, match="AMBIGUOUS"):
        bridge.delete_event(token)
    assert state["writes"] == []


@pytest.mark.parametrize("change", [
    {"calendar": {"kind": "name", "value": "Missing"}},
    {"calendar": {"kind": "name", "value": 41}},
    {"kind": "uid", "value": 41},
    {"kind": "other"},
])
def test_jxa_missing_scope_and_malformed_tokens_are_unknown(monkeypatch, tmp_path, change):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{
        "name": "Work", "events": [_identity_event(id="left")],
    }])
    token = _jxa_token(**change)
    assert bridge.get_events([token]) == {}
    with pytest.raises(CalendarBridgeError):
        bridge.update_event(token, title="wrong")
    assert state["writes"] == []


def test_jxa_verified_scoped_miss_is_none_but_unsupported_namespace_is_unknown(monkeypatch, tmp_path):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{"name": "Work", "events": []}])
    missing = _jxa_token(value="missing", id="missing")
    assert bridge.get_events([missing]) == {missing: None}
    with pytest.raises(CalendarBridgeError) as error:
        bridge.get_event(missing)
    assert error.value.error_code == "EVENT_NOT_FOUND"
    unsupported, _ = _identity_bridge(monkeypatch, tmp_path, [{
        "name": "Work", "unsupported_id": True, "events": [],
    }])
    assert unsupported.get_events([missing]) == {}
    assert state["writes"] == []


def test_jxa_duplicate_name_scope_is_unknown_and_keeps_both_list_rows(monkeypatch, tmp_path):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [
        {"name": "Work", "events": [_identity_event(id="left")]},
        {"name": "Work", "events": [_identity_event(id="left")]},
    ])
    listed = _listed_ids(bridge)
    assert len(listed) == len(set(listed)) == 2
    assert bridge.get_events([_jxa_token()]) == {}
    with pytest.raises(CalendarBridgeError):
        bridge.delete_event(_jxa_token())
    assert state["writes"] == []


@pytest.mark.parametrize("calendar", [
    {"name": "Work", "unverifiable": True, "events": [_identity_event(id="right")]},
    {"name": "Work", "events": [_identity_event(id="left"), _identity_event(id="left")]},
])
def test_jxa_filtered_results_are_verified_and_duplicates_rejected(monkeypatch, tmp_path, calendar):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [calendar])
    token = _jxa_token()
    assert bridge.get_events([token]) == {}
    with pytest.raises(CalendarBridgeError):
        bridge.delete_event(token)
    assert state["writes"] == []


def test_jxa_mutation_refuses_stale_calendar_name_and_clone_move_before_writes(monkeypatch, tmp_path):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{
        "name": "Work", "id": "work", "events": [_identity_event(id="left")],
    }])
    emitted = _listed_ids(bridge)[0]
    stale = _decode_jxa_token(emitted)
    stale["calendar_name"] = "Old name"
    token = "applescript::v2::" + quote(json.dumps(stale, separators=(",", ":")), safe="")
    with pytest.raises(CalendarBridgeError, match="STALE_CALENDAR"):
        bridge.update_event(token, title="wrong")
    with pytest.raises(CalendarBridgeError) as move_failure:
        bridge.update_event(emitted, calendar_id="Personal", title="wrong")
    assert move_failure.value.error_code == "UNSUPPORTED_OPERATION"
    assert move_failure.value.suggestion == "Use native Calendar access to move this event."
    assert "retry" not in (move_failure.value.suggestion or "").lower()
    assert state["writes"] == []


def test_jxa_weak_legacy_identifier_cannot_be_used_for_mutation(monkeypatch, tmp_path):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{
        "name": "Work", "events": [_identity_event(id="left")],
    }])
    legacy = "applescript::Work::2026-03-27T10:00:00.000Z::Planning"
    assert bridge.get_event(legacy).title == "Planning"
    with pytest.raises(CalendarBridgeError, match="UNSUPPORTED_WEAK"):
        bridge.delete_event(legacy)
    assert state["writes"] == []


def test_jxa_calendar_snapshot_is_bounded_before_filtered_lookup(monkeypatch, tmp_path):
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [
        {"name": "Work", "id": index, "events": []} for index in range(1001)
    ])
    assert bridge.get_events([_jxa_token()]) == {}
    assert state["queries"] == state["writes"] == []


def test_jxa_provider_marker_is_private_and_untrusted_alias_is_not_accepted(monkeypatch):
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    token = _jxa_token()
    detail = bridge._normalize_detail(
        {**_BATCH_EVENT, "event_id": token}, identifier_provider="jxa",
    )
    assert detail._identifier_provider == "jxa"
    untrusted = bridge._normalize_detail({**_BATCH_EVENT, "__bridge_provider": "jxa"})
    assert untrusted._identifier_provider is None
    assert "__bridge_provider" not in detail.model_dump()
    assert "_identifier_provider" not in detail.model_dump()
    detail._identifier_provider = None
    monkeypatch.setattr(bridge, "get_event", lambda event_id: detail)
    resolved = {}
    bridge._resolve_batch_individually(["left"], resolved)
    assert resolved == {}


@pytest.mark.parametrize("write", [False, True])
def test_calendar_helper_times_out_without_automation_fallback(monkeypatch, tmp_path, write):
    bridge = CalendarBridge(tmp_path / "source.swift", tmp_path)
    monkeypatch.setattr(bridge, "_ensure_helper", lambda: tmp_path / "helper")

    def run_helper(command, *, timeout):
        assert timeout > 60
        raise subprocess.TimeoutExpired(command, timeout)

    def no_fallback(command, **kwargs):
        raise AssertionError("Timeout triggered an automation fallback")

    monkeypatch.setattr(calendar_bridge_module, "run_helper", run_helper)
    monkeypatch.setattr(subprocess, "run", no_fallback)
    with pytest.raises(CalendarBridgeError) as failure:
        if write:
            bridge.delete_event("event-id")
        else:
            bridge.calendar_access_status()

    assert failure.value.error_code == "HELPER_TIMEOUT"
    assert ("outcome is unknown" in failure.value.message) is write
    if write:
        assert "List or fetch" in failure.value.suggestion
        assert "before retrying" in failure.value.suggestion


def test_run_jxa_keeps_recovery_guidance_for_unrelated_process_failures(monkeypatch):
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess(
        args, returncode=1, stdout="", stderr="Calendar.app automation failed",
    ))

    with pytest.raises(CalendarBridgeError) as failure:
        bridge._run_jxa("generated script")

    assert failure.value.error_code == "APPLESCRIPT_FALLBACK_FAILED"
    assert failure.value.message == "Calendar.app automation failed"
    assert failure.value.suggestion == "Confirm Calendar.app automation is allowed, then retry."


def test_calendar_fallback_mutation_keeps_automation_guidance(monkeypatch, tmp_path):
    bridge = CalendarBridge(tmp_path / "source.swift", tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(
        command, 1, "", "execution error: Error: Error: An error occurred. (-1743)",
    ))
    with pytest.raises(CalendarBridgeError) as failure:
        bridge._fallback_delete_event("event-id")

    assert failure.value.error_code == "APPLESCRIPT_FALLBACK_FAILED"
    assert "System Settings > Privacy & Security > Automation > " in failure.value.suggestion
    assert " > Calendar." in failure.value.suggestion
    assert "outcome is unknown" in failure.value.suggestion


def test_calendar_wide_fallback_surfaces_an_automation_denial(monkeypatch, tmp_path):
    bridge = CalendarBridge(tmp_path / "source.swift", tmp_path)
    monkeypatch.setattr(bridge, "calendar_access_status", lambda: {"can_read_events": False})
    monkeypatch.setattr(bridge, "_fallback_list_calendars", lambda: {"items": [{"calendar_id": "Work", "title": "Work"}]})
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(
        command, 1, "", "execution error: Error: Error: An error occurred. (-1743)",
    ))
    with pytest.raises(CalendarBridgeError) as failure:
        bridge.list_events("2026-03-27T09:00:00Z", "2026-03-27T11:00:00Z")

    assert failure.value.error_code == "APPLESCRIPT_FALLBACK_FAILED"
    assert "System Settings > Privacy & Security > Automation > " in failure.value.suggestion


@pytest.mark.parametrize("one_calendar_answers", [False, True])
@pytest.mark.parametrize("timeout_code", ["APPLESCRIPT_FALLBACK_TIMEOUT", "APPLESCRIPT_FALLBACK_FAILED"])
def test_calendar_wide_fallback_reports_timeout_only_when_no_calendar_answers(
    monkeypatch, tmp_path, one_calendar_answers, timeout_code,
):
    bridge = CalendarBridge(tmp_path / "source.swift", tmp_path)
    monkeypatch.setattr(bridge, "calendar_access_status", lambda: {"can_read_events": False})
    monkeypatch.setattr(bridge, "_fallback_list_calendars", lambda: {
        "items": [{"calendar_id": name, "title": name} for name in ("Work", "Home")],
    })
    queried = []

    def run(command, **kwargs):
        calendar = command[-2]
        queried.append(calendar)
        if one_calendar_answers and calendar == "Home":
            return subprocess.CompletedProcess(command, 0, '{"items":[]}', "")
        if timeout_code == "APPLESCRIPT_FALLBACK_TIMEOUT":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return subprocess.CompletedProcess(command, 1, "", "Apple Event timed out. (-1712)")

    monkeypatch.setattr(subprocess, "run", run)
    start, end = "2026-03-27T09:00:00Z", "2026-03-27T11:00:00Z"
    if one_calendar_answers:
        assert bridge.list_events(start, end) == []
    else:
        with pytest.raises(CalendarBridgeError) as failure:
            bridge.list_events(start, end)
        assert failure.value.error_code == timeout_code
    assert queried == ["Work", "Home"]


@pytest.mark.parametrize('argument', ['-e', '-s', '--', '-eJSON.stringify({injected:true})'])
def test_jxa_caller_arguments_never_become_interpreter_options(monkeypatch, argument):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs['timeout']))
        return subprocess.CompletedProcess(command, 0, stdout='{}', stderr='')

    monkeypatch.setattr(subprocess, 'run', run)
    bridge._run_jxa('generated script', argument)
    assert calls == [(['osascript', '-l', 'JavaScript', '-e', 'generated script', '--', argument], 30)]


def test_create_event_includes_alarms_in_request(monkeypatch) -> None:
    captured: dict[str, object] = {}
    bridge = _capture_bridge(monkeypatch, captured, {"alarms": [{"type": "relative", "offset_minutes": -15}]})

    event = bridge.create_event(
        title="Planning",
        calendar_id="calendar-1",
        start_iso="2026-03-27T10:00:00-05:00",
        end_iso="2026-03-27T10:30:00-05:00",
        alarms=[{"minutes_before": 15.0}],
    )

    assert captured["command"] == "create-calendar-event"
    assert captured["request"]["alarms"] == [{"minutes_before": 15.0}]
    assert [(a.type, a.offset_minutes) for a in event.alarms] == [("relative", -15)]


def test_create_event_omits_alarms_key_when_none(monkeypatch) -> None:
    captured: dict[str, object] = {}
    bridge = _capture_bridge(monkeypatch, captured)

    bridge.create_event(
        title="Planning",
        calendar_id="calendar-1",
        start_iso="2026-03-27T10:00:00-05:00",
        end_iso="2026-03-27T10:30:00-05:00",
    )

    assert "alarms" not in captured["request"]


def test_update_event_sends_empty_alarms_to_clear(monkeypatch) -> None:
    captured: dict[str, object] = {}
    bridge = _capture_bridge(monkeypatch, captured)

    bridge.update_event("event-123", alarms=[])

    assert captured["command"] == "update-calendar-event"
    assert captured["request"]["alarms"] == []


def test_update_event_omits_alarms_key_when_unchanged(monkeypatch) -> None:
    captured: dict[str, object] = {}
    bridge = _capture_bridge(monkeypatch, captured)

    bridge.update_event("event-123", title="Renamed")

    assert captured["request"] == {"title": "Renamed"}


@pytest.mark.parametrize("operation", ["create", "update"])
@pytest.mark.parametrize("alarms", [None, [], [{"minutes_before": 15}]])
@pytest.mark.parametrize("error_code", ["PERMISSION_DENIED", "EVENT_NOT_FOUND"])
def test_alarm_mutation_fallback_is_explicit(monkeypatch, operation, alarms, error_code) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    fallback_calls = []

    def fail_native(command, *args):
        raise CalendarBridgeError(error_code, "native unavailable")

    def fallback(*args, **kwargs):
        fallback_calls.append((args, kwargs))
        return dict(_EVENT_PAYLOAD)

    monkeypatch.setattr(bridge, "_run_helper", fail_native)
    monkeypatch.setattr(bridge, "_fallback_create_event", fallback)
    monkeypatch.setattr(bridge, "_fallback_update_event", fallback)

    def mutate():
        if operation == "create":
            return bridge.create_event(
                title="Planning", calendar_id="calendar-1",
                start_iso=_EVENT_PAYLOAD["start"], end_iso=_EVENT_PAYLOAD["end"], alarms=alarms,
            )
        return bridge.update_event("event-123", title="Planning", alarms=alarms)

    assert mutate().event_id == "event-123"
    assert len(fallback_calls) == 1
    assert fallback_calls[0][1]["alarms"] == alarms


@pytest.mark.parametrize("operation", ["create", "update"])
def test_direct_bridge_rejects_overflowing_alarm_before_helper(monkeypatch, operation) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def unexpected(*args):
        raise AssertionError("invalid alarm must be rejected before helper invocation")

    monkeypatch.setattr(bridge, "_run_helper", unexpected)
    with pytest.raises(ValueError):
        if operation == "create":
            bridge.create_event(
                title="Planning", calendar_id="calendar-1",
                start_iso=_EVENT_PAYLOAD["start"], end_iso=_EVENT_PAYLOAD["end"],
                alarms=[{"minutes_before": 10**400}],
            )
        else:
            bridge.update_event("event-123", alarms=[{"minutes_before": 10**400}])

_ALARM_COLLECTION_STUB = r'''
function alarmCollection(values) {
  const collection = function () { return values.slice(); };
  collection.push = function (alarm) {
    alarm.delete = function () { values.splice(values.indexOf(alarm), 1); };
    values.push(alarm);
  };
  values.slice().forEach(function (alarm) { alarm.delete = function () { values.splice(values.indexOf(alarm), 1); }; });
  return collection;
}
function makeAlarm(properties) {
  return {
    triggerDate: function () { return properties.triggerDate || null; },
    triggerInterval: function () { return properties.triggerInterval || 0; }
  };
}
STUB_EVENT.displayAlarms = alarmCollection([makeAlarm({triggerInterval: -15})]);
STUB_EVENT.soundAlarms = alarmCollection([]);
STUB_EVENT.mailAlarms = alarmCollection([]);
STUB_EVENT.openFileAlarms = alarmCollection([]);
const alarmApp = Application();
alarmApp.DisplayAlarm = makeAlarm;
Application = function () { return alarmApp; };
'''


@pytest.mark.parametrize('alarms,expected', [
    (None, [('relative', -15, None)]),
    ([], []),
    ([{'minutes_before': 30}], [('relative', -30, None)]),
    ([{'absolute_iso': '2030-10-11T10:00:00Z'}], [('absolute', None, '2030-10-11T10:00:00.000Z')]),
])
def test_generated_jxa_alarm_update_preserves_or_sets_initial_alarms(monkeypatch, alarms, expected):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))

    def run(script, *args, **kwargs):
        setup = '' if alarms is None else 'STUB_EVENT.displayAlarms = alarmCollection([]);'
        return _run_jxa_update_in_node(_ALARM_COLLECTION_STUB + setup + script, args[0], args[1])

    monkeypatch.setattr(bridge, '_run_jxa', run)
    result = bridge._fallback_update_event('event-1', title=None, calendar_id=None, start_iso=None, end_iso=None, notes=None, location=None, all_day=None, alarms=alarms)
    assert [(a['type'], a.get('offset_minutes'), a.get('absolute')) for a in result['alarms']] == expected


@pytest.mark.parametrize('end,start', [
    ('2026-03-27T13:00:00Z', None),
    (None, 'not-a-date'),
])
@pytest.mark.parametrize('alarms', [[], [{'minutes_before': 30}]])
def test_failed_time_validation_preserves_existing_alarms(monkeypatch, end, start, alarms):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    observed = []
    def run(script, *args, **kwargs):
        wrapped = script + '''
const updateEvent = run;
run = function(argv) {
  const result = JSON.parse(updateEvent(argv));
  result.originals = eventAlarms(STUB_EVENT);
  return JSON.stringify(result);
};
'''
        result = _run_jxa_update_in_node(_ALARM_COLLECTION_STUB + wrapped, args[0], args[1])
        observed.append(result['originals'])
        return result
    monkeypatch.setattr(bridge, '_run_jxa', run)
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_update_event('event-1', title='Must not change', calendar_id=None, start_iso=start, end_iso=end, notes=None, location=None, all_day=None, alarms=alarms)
    assert error.value.error_code == 'INVALID_INPUT'
    assert observed == [[{'type': 'relative', 'offset_minutes': -15}]]


@pytest.mark.parametrize('kind', ['displayAlarms', 'soundAlarms', 'mailAlarms', 'openFileAlarms'])
def test_fallback_existing_alarm_edit_rejects_before_any_event_mutation(monkeypatch, kind):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    observed = []

    def run(script, *args, **kwargs):
        setup = 'STUB_EVENT.displayAlarms = alarmCollection([]);' + f'STUB_EVENT.{kind} = alarmCollection([makeAlarm({{triggerInterval:-15}})]);'
        wrapped = script + """
const update = run;
run = function(argv) {
  const before = eventRecord(STUB_CALENDAR,STUB_EVENT);
  const result = JSON.parse(update(argv));
  result.before = before;
  result.after = eventRecord(STUB_CALENDAR,STUB_EVENT);
  return JSON.stringify(result);
};
"""
        result = _run_jxa_update_in_node(_ALARM_COLLECTION_STUB + setup + wrapped, args[0], args[1])
        observed.append(result)
        return result

    monkeypatch.setattr(bridge, '_run_jxa', run)
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_update_event('event-1', title='Must not change', calendar_id=None,
            start_iso='2026-03-28T13:30:00Z', end_iso='2026-03-28T14:30:00Z',
            notes='Must not change', location='Must not change', all_day=True, alarms=[{'minutes_before': 30}])
    assert error.value.error_code == 'ALARM_EDIT_REQUIRES_NATIVE'
    assert 'EventKit' in error.value.suggestion
    assert observed[0]['before'] == observed[0]['after']


@pytest.mark.parametrize('collection', ['throw new Error("cannot read alarms");', 'return null;', 'return {};'])
def test_unknown_alarm_collection_rejects_before_other_fields_change(monkeypatch, collection):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    observed = []

    def run(script, *args, **kwargs):
        setup = 'STUB_EVENT.displayAlarms = function() {' + collection + '};'
        wrapped = script + """
const update = run;
run = function(argv) {
  const result = JSON.parse(update(argv));
  result.title = STUB_EVENT.summary();
  return JSON.stringify(result);
};
"""
        result = _run_jxa_update_in_node(_ALARM_COLLECTION_STUB + setup + wrapped, args[0], args[1])
        observed.append(result)
        return result

    monkeypatch.setattr(bridge, '_run_jxa', run)
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_update_event('event-1', title='Must not change', calendar_id=None,
            start_iso=None, end_iso=None, notes=None, location=None, all_day=None, alarms=[])
    assert error.value.error_code == 'ALARM_EDIT_REQUIRES_NATIVE'
    assert observed[0]['title'] == 'Standup'


def test_jxa_constructs_each_initial_alarm_immediately_before_push(monkeypatch):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))

    def run(script, *args, **kwargs):
        setup = """
STUB_EVENT.displayAlarms = alarmCollection([]);
let pending = false;
const push = STUB_EVENT.displayAlarms.push;
alarmApp.DisplayAlarm = function(properties) {
  if (pending) { throw new Error("Multiple unsaved JXA alarm proxies"); }
  pending = true;
  return makeAlarm(properties);
};
STUB_EVENT.displayAlarms.push = function(alarm) { push(alarm); pending = false; };
"""
        return _run_jxa_update_in_node(_ALARM_COLLECTION_STUB + setup + script, args[0], args[1])

    monkeypatch.setattr(bridge, '_run_jxa', run)
    result = bridge._fallback_update_event('event-1', title=None, calendar_id=None, start_iso=None,
        end_iso=None, notes=None, location=None, all_day=None, alarms=[{'minutes_before':15}, {'minutes_before':30}])
    assert [a['offset_minutes'] for a in result['alarms']] == [-15, -30]


@pytest.mark.parametrize("target_present,shadow_calendar", [(True, "Work"), (False, "Personal")])
def test_encoded_legacy_shadow_in_any_calendar_is_unknown_and_blocks_writes(monkeypatch, tmp_path, target_present, shadow_calendar):
    token = _jxa_token()
    work = [_identity_event(id="left")] if target_present else []
    personal = []
    (work if shadow_calendar == "Work" else personal).append(_identity_event(uid=token, id="shadow"))
    bridge, state = _identity_bridge(monkeypatch, tmp_path, [{"name":"Work","events":work},{"name":"Personal","events":personal}])
    assert bridge.get_events([token]) == {}
    for operation in (lambda: bridge.get_event(token), lambda: bridge.update_event(token, title="wrong"), lambda: bridge.delete_event(token)):
        with pytest.raises(CalendarBridgeError, match="AMBIGUOUS"):
            operation()
    assert state["writes"] == []


@pytest.mark.parametrize('alarm_state', ['displayAlarms', 'unreadable', 'unknown'])
@pytest.mark.parametrize('alarms', [[], [{'minutes_before': 15}]])
def test_fallback_create_refuses_inherited_or_unknown_alarms_and_deletes_only_new_event(monkeypatch, alarm_state, alarms):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    observed = []

    def run(script, *args, **kwargs):
        setup = """
let createdEvent = null;
const deletedEvents = [];
let deletedAlerts = 0;
STUB_CALENDAR.exists = function() { return true; };
STUB_CALENDAR.events.push = function(evt) { createdEvent = evt; };
const createApp = alarmApp;
createApp.Event = function(properties) {
  const evt = makeEvent("new-event", properties.summary, properties.startDate, properties.endDate);
  evt.displayAlarms = alarmCollection([]);
  evt.soundAlarms = alarmCollection([]);
  evt.mailAlarms = alarmCollection([]);
  evt.openFileAlarms = alarmCollection([]);
  evt.delete = function() { deletedEvents.push("new-event"); };
"""
        if alarm_state == 'unreadable':
            setup += 'evt.displayAlarms = function() {throw new Error("cannot read alarms");};'
        elif alarm_state == 'unknown':
            setup += 'evt.displayAlarms = function() {return null;};'
        else:
            setup += f'evt.{alarm_state} = alarmCollection([makeAlarm({{triggerInterval:-15}})]);'
            setup += f'evt.{alarm_state}().forEach(a => a.delete = function() {{deletedAlerts++;throw new Error("must not delete inherited alert");}});'
        setup += 'return evt;};'
        wrapped = script + """
const create = run;
run = function(argv) {
  const result = JSON.parse(create(argv));
  result.deletedEvents = deletedEvents;
  result.deletedAlerts = deletedAlerts;
  result.existingTitle = STUB_EVENT.summary();
  return JSON.stringify(result);
};
"""
        node = shutil.which('node')
        if node is None:
            pytest.skip('node is required to execute the generated JXA create script')
        with tempfile.TemporaryDirectory() as directory:
            harness = Path(directory) / 'create.js'
            harness.write_text(_JXA_CALENDAR_STUB + _ALARM_COLLECTION_STUB + setup + wrapped + '\nconsole.log(run(process.argv.slice(2)));\n')
            completed = subprocess.run([node, str(harness), *args], capture_output=True, text=True, check=False)
        assert completed.returncode == 0, completed.stderr
        result = json.loads(completed.stdout)
        observed.append(result)
        return result

    monkeypatch.setattr(bridge, '_run_jxa', run)
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_create_event(title='New fixture', calendar_id='Work',
            start_iso='2030-10-11T12:00:00Z', end_iso='2030-10-11T13:00:00Z',
            notes=None, location=None, all_day=False, alarms=alarms)
    assert error.value.error_code == 'ALARM_EDIT_REQUIRES_NATIVE'
    assert observed[0]['deletedEvents'] == ['new-event']
    assert observed[0]['deletedAlerts'] == 0
    assert observed[0]['existingTitle'] == 'Standup'


def test_fallback_create_cleanup_failure_reports_unknown_outcome(monkeypatch):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(
        command, 1, '', 'EVENT_CREATE_CLEANUP_FAILED: ALARM_EDIT_REQUIRES_NATIVE; cleanup: failed'))
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_create_event(title='New fixture', calendar_id='Work',
            start_iso='2030-10-11T12:00:00Z', end_iso='2030-10-11T13:00:00Z',
            notes=None, location=None, all_day=False, alarms=[])
    assert error.value.error_code == 'EVENT_CREATE_CLEANUP_FAILED'
    assert 'unknown' in error.value.suggestion


@pytest.mark.parametrize('field,value', [
    ('title', 'Standup'), ('start_iso', '2026-03-27T13:30:00Z'),
    ('end_iso', '2026-03-27T14:30:00Z'), ('notes', ''), ('location', ''), ('all_day', False),
])
def test_fallback_combined_noop_field_values_still_require_native(monkeypatch, field, value):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    observed = []

    def run(script, *args, **kwargs):
        wrapped = script + """
const update = run;
run = function(argv) {
  const before = eventRecord(STUB_CALENDAR, STUB_EVENT);
  const result = JSON.parse(update(argv));
  result.before = before; result.after = eventRecord(STUB_CALENDAR, STUB_EVENT);
  return JSON.stringify(result);
};
"""
        result = _run_jxa_update_in_node(_ALARM_COLLECTION_STUB + 'STUB_EVENT.displayAlarms = alarmCollection([]);' + wrapped, args[0], args[1])
        observed.append(result)
        return result

    fields = dict(title=None, calendar_id=None, start_iso=None, end_iso=None, notes=None, location=None, all_day=None)
    fields[field] = value
    monkeypatch.setattr(bridge, '_run_jxa', run)
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_update_event('event-1', **fields, alarms=[{'minutes_before': 15}])
    assert error.value.error_code == 'ALARM_EDIT_REQUIRES_NATIVE'
    assert observed[0]['before'] == observed[0]['after']


@pytest.mark.parametrize('alarms', [[], [{'minutes_before':15}]])
def test_fallback_alarm_only_request_accepts_verified_empty_collections(monkeypatch, alarms):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    monkeypatch.setattr(bridge, '_run_jxa', lambda script, *args, **kwargs:
        _run_jxa_update_in_node(_ALARM_COLLECTION_STUB + 'STUB_EVENT.displayAlarms = alarmCollection([]);' + script, args[0], args[1]))
    result = bridge._fallback_update_event('event-1', title=None, calendar_id='Work',
        start_iso=None, end_iso=None, notes=None, location=None, all_day=None, alarms=alarms)
    assert result['title'] == 'Standup'
    assert len(result['alarms']) == len(alarms)


def test_fallback_partial_alarm_insertion_preserves_unowned_alerts_and_reports_unknown(monkeypatch):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    observed = []

    def run(script, *args, **kwargs):
        setup = """
STUB_EVENT.displayAlarms = alarmCollection([]);
let deletes = 0; let pushes = 0;
const pushDisplay = STUB_EVENT.displayAlarms.push;
STUB_EVENT.displayAlarms.push = function(alarm) {
  pushes++;
  if (pushes === 1) {
    pushDisplay(alarm);
    const outsideDisplay = makeAlarm({triggerInterval:-5});
    pushDisplay(outsideDisplay); outsideDisplay.delete = function() {deletes++;};
    for (const kind of ["soundAlarms", "mailAlarms", "openFileAlarms"]) {
      const outside = makeAlarm({triggerInterval:-10});
      STUB_EVENT[kind].push(outside); outside.delete = function() {deletes++;};
    }
    alarm.delete = function() {deletes++;};
  } else { throw new Error("provider rejected second display alarm"); }
};
"""
        wrapped = script + """
const update = run;
run = function(argv) {
  let failure = null;
  try {update(argv);} catch(error) {failure = error.message;}
  return JSON.stringify({failure: failure, deletes: deletes, title: STUB_EVENT.summary(),
    counts: ["displayAlarms", "soundAlarms", "mailAlarms", "openFileAlarms"].map(k => readAlarmCollection(STUB_EVENT,k).length)});
};
"""
        result = _run_jxa_update_in_node(_ALARM_COLLECTION_STUB + setup + wrapped, args[0], args[1])
        observed.append(result)
        raise CalendarBridgeError('ALARM_INSERT_STATUS_UNKNOWN', result['failure'])

    monkeypatch.setattr(bridge, '_run_jxa', run)
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_update_event('event-1', title=None, calendar_id=None,
            start_iso=None, end_iso=None, notes=None, location=None, all_day=None,
            alarms=[{'minutes_before':15}, {'minutes_before':30}])
    assert error.value.error_code == 'ALARM_INSERT_STATUS_UNKNOWN'
    assert observed[0]['failure'].startswith('ALARM_INSERT_STATUS_UNKNOWN')
    assert observed[0]['deletes'] == 0
    assert observed[0]['counts'] == [2,1,1,1]
    assert observed[0]['title'] == 'Standup'


@pytest.mark.parametrize('failure_code', ['APPLESCRIPT_FALLBACK_TIMEOUT', 'APPLESCRIPT_FALLBACK_FAILED', 'INVALID_HELPER_OUTPUT'])
def test_fallback_update_execution_failure_reports_unknown_outcome_before_retry(monkeypatch, failure_code):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    def fail(*args, **kwargs):
        raise CalendarBridgeError(failure_code, 'interrupted after possible write', 'retry')
    monkeypatch.setattr(bridge, '_run_jxa', fail)
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_update_event('event-1', title=None, calendar_id=None,
            start_iso=None, end_iso=None, notes=None, location=None, all_day=None,
            alarms=[{'minutes_before':15}])
    assert error.value.error_code == failure_code
    assert 'unknown' in error.value.suggestion.lower()
    assert 'inspect' in error.value.suggestion.lower()
    assert 'before' in error.value.suggestion.lower()


def test_alarm_only_record_read_failure_happens_before_alert_insertion(monkeypatch):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    observed = []
    def run(script, *args, **kwargs):
        setup = """
STUB_EVENT.displayAlarms = alarmCollection([]);
const unreadableEvent = new Proxy(STUB_EVENT, {
  get: function(target,key) {
    if (key === "description") {return function() {throw new Error("record read failed");};}
    return Reflect.get(target,key);
  }
});
STUB_CALENDAR.events.whose = function(query) {return function() {return STUB_EVENT.uid() === query.uid ? [unreadableEvent] : [];};};
"""
        wrapped = script + """
const update = run;
run = function(argv) {
  let failure = null;
  try {update(argv);} catch(error) {failure=error.message;}
  return JSON.stringify({failure:failure,alarms:eventAlarms(STUB_EVENT)});
};
"""
        observed.append(_run_jxa_update_in_node(_ALARM_COLLECTION_STUB + setup + wrapped, args[0], args[1]))
        raise CalendarBridgeError('APPLESCRIPT_FALLBACK_FAILED','record read failed')
    monkeypatch.setattr(bridge, '_run_jxa', run)
    with pytest.raises(CalendarBridgeError):
        bridge._fallback_update_event('event-1',title=None,calendar_id=None,start_iso=None,end_iso=None,
            notes=None,location=None,all_day=None,alarms=[{'minutes_before':15}])
    assert observed == [{'failure':'record read failed','alarms':[]}]


def test_jxa_alarm_insertion_failure_returns_structured_unknown_outcome(monkeypatch):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(
        command,1,'','ALARM_INSERT_STATUS_UNKNOWN: Calendar rejected push'))
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_update_event('event-1',title=None,calendar_id=None,start_iso=None,end_iso=None,
            notes=None,location=None,all_day=None,alarms=[{'minutes_before':15}])
    assert error.value.error_code == 'ALARM_INSERT_STATUS_UNKNOWN'
    assert 'unknown' in error.value.suggestion
    assert 'No individual alerts were deleted' in error.value.suggestion


def test_empty_fallback_mutation_output_reports_unknown_outcome(monkeypatch):
    bridge = CalendarBridge(Path('/tmp/source.swift'), Path('/tmp/helper'))
    monkeypatch.setattr(bridge, '_run_jxa', lambda *args, **kwargs: {})
    with pytest.raises(CalendarBridgeError) as error:
        bridge._fallback_update_event('event-1',title=None,calendar_id=None,start_iso=None,end_iso=None,
            notes=None,location=None,all_day=None,alarms=[{'minutes_before':15}])
    assert error.value.error_code == 'INVALID_HELPER_OUTPUT'
    assert 'unknown' in error.value.suggestion


_NATIVE_CALENDARS = [
    {"calendar_id": "native-termine", "title": "Termine", "source_title": "iCloud", "allows_content_modifications": True},
    {"calendar_id": "native-work-icloud", "title": "Work", "source_title": "iCloud", "allows_content_modifications": True},
    {"calendar_id": "native-work-google", "title": "Work", "source_title": "Google", "allows_content_modifications": True},
    {"calendar_id": "native-holidays", "title": "Holidays", "source_title": "Subscribed", "allows_content_modifications": False},
]


def _native_name_bridge(monkeypatch, calls: list[tuple[str, dict[str, object] | None]]) -> CalendarBridge:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        request = json.loads(args[-1]) if args and args[-1].startswith("{") else None
        calls.append((command, request))
        if command == "calendar-access-status":
            return {"status": "authorized", "can_read_events": True, "can_write_events": True}
        if command == "list-calendar-calendars":
            return {"items": _NATIVE_CALENDARS}
        target = (request or {}).get("calendar_id")
        if target is not None and target not in {item["calendar_id"] for item in _NATIVE_CALENDARS}:
            raise CalendarBridgeError("CALENDAR_NOT_FOUND", f"No calendar matched '{target}'.")
        return {**_EVENT_PAYLOAD, "event_id": "native-event-1", "calendar_id": target or "native-termine",
                "calendar_name": "Termine", "alarms": [
                    {"type": "relative", "offset_minutes": -alarm["minutes_before"]}
                    for alarm in (request or {}).get("alarms", [])
                ]}

    def unexpected_jxa(*args, **kwargs):
        raise AssertionError("Calendar automation must not run when EventKit can resolve the name")

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", unexpected_jxa)
    return bridge


@pytest.mark.parametrize("name", ["  termine ", "TERMINE"])
def test_create_event_resolves_calendar_name_to_native_identifier(monkeypatch, name) -> None:
    calls: list[tuple[str, dict[str, object] | None]] = []
    bridge = _native_name_bridge(monkeypatch, calls)

    event = bridge.create_event(
        title="Apple-MCPs test", calendar_id=name,
        start_iso="2028-06-01T09:00:00+00:00", end_iso="2028-06-01T09:30:00+00:00",
        alarms=[{"minutes_before": 15}],
    )

    creates = [request for command, request in calls if command == "create-calendar-event"]
    assert creates == [{**creates[0], "calendar_id": "native-termine"}]
    assert creates[0]["alarms"] == [{"minutes_before": 15}]
    assert event.event_id == "native-event-1"


def test_update_event_resolves_destination_name_and_replaces_or_clears_alarms_natively(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, object] | None]] = []
    bridge = _native_name_bridge(monkeypatch, calls)

    replaced = bridge.update_event("native-event-1", calendar_id="termine", alarms=[{"minutes_before": 30}])
    cleared = bridge.update_event("native-event-1", calendar_id="Termine", alarms=[])

    updates = [request for command, request in calls if command == "update-calendar-event"]
    assert [request["calendar_id"] for request in updates] == ["native-termine", "native-termine"]
    assert [request["alarms"] for request in updates] == [[{"minutes_before": 30}], []]
    assert [(alarm.type, alarm.offset_minutes) for alarm in replaced.alarms] == [("relative", -30)]
    assert cleared.alarms == []


def test_native_calendar_identifier_still_wins_over_titles(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, object] | None]] = []
    bridge = _native_name_bridge(monkeypatch, calls)

    bridge.create_event(title="x", calendar_id="native-work-google",
                        start_iso="2028-06-01T09:00:00+00:00", end_iso="2028-06-01T09:30:00+00:00")

    assert [request["calendar_id"] for command, request in calls if command == "create-calendar-event"] == ["native-work-google"]


def test_exact_title_wins_over_case_insensitive_match() -> None:
    from apple_calendar_mcp.calendar_bridge import match_calendar
    from apple_calendar_mcp.models import CalendarInfo

    calendars = [CalendarInfo(calendar_id="a", name="Work"), CalendarInfo(calendar_id="b", name="work")]

    assert match_calendar(calendars, "work").calendar_id == "b"
    with pytest.raises(CalendarBridgeError) as excinfo:
        match_calendar(calendars, "WORK")
    assert excinfo.value.error_code == "AMBIGUOUS_CALENDAR"


@pytest.mark.parametrize("operation", ["create", "update"])
def test_ambiguous_calendar_name_is_rejected_before_any_write(monkeypatch, operation) -> None:
    calls: list[tuple[str, dict[str, object] | None]] = []
    bridge = _native_name_bridge(monkeypatch, calls)

    with pytest.raises(CalendarBridgeError) as excinfo:
        if operation == "create":
            bridge.create_event(title="x", calendar_id="work",
                                start_iso="2028-06-01T09:00:00+00:00", end_iso="2028-06-01T09:30:00+00:00")
        else:
            bridge.update_event("native-event-1", calendar_id="Work", alarms=[])

    assert excinfo.value.error_code == "AMBIGUOUS_CALENDAR"
    assert "native-work-icloud" in excinfo.value.message and "native-work-google" in excinfo.value.message
    assert "iCloud" in excinfo.value.message and "Google" in excinfo.value.message
    assert "calendar_id" in (excinfo.value.suggestion or "")
    assert {command for command, _ in calls} == {"calendar-access-status", "list-calendar-calendars"}


def test_unknown_calendar_name_points_to_calendar_list_without_automation(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, object] | None]] = []
    bridge = _native_name_bridge(monkeypatch, calls)

    with pytest.raises(CalendarBridgeError) as excinfo:
        bridge.create_event(title="x", calendar_id="Nonexistent",
                            start_iso="2028-06-01T09:00:00+00:00", end_iso="2028-06-01T09:30:00+00:00")

    assert excinfo.value.error_code == "CALENDAR_NOT_FOUND"
    assert "calendar_list_calendars" in (excinfo.value.suggestion or "")
    assert "create-calendar-event" not in {command for command, _ in calls}


def test_read_only_calendar_name_is_rejected_before_any_write(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, object] | None]] = []
    bridge = _native_name_bridge(monkeypatch, calls)

    with pytest.raises(CalendarBridgeError) as excinfo:
        bridge.create_event(title="x", calendar_id="holidays",
                            start_iso="2028-06-01T09:00:00+00:00", end_iso="2028-06-01T09:30:00+00:00")

    assert excinfo.value.error_code == "CALENDAR_READ_ONLY"
    assert "create-calendar-event" not in {command for command, _ in calls}


def test_calendar_name_uses_automation_when_eventkit_cannot_read_calendars(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    commands: list[str] = []

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        commands.append(command)
        if command == "calendar-access-status":
            return {"status": "write_only", "can_read_events": False, "can_write_events": True}
        raise CalendarBridgeError("CALENDAR_NOT_FOUND", "No calendar matched 'Termine'.")

    jxa_args: list[tuple[str, ...]] = []

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        jxa_args.append(args)
        return {**_EVENT_PAYLOAD, "event_id": "applescript-uid-1", "calendar_id": args[0], "calendar_name": args[0]}

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    event = bridge.create_event(title="x", calendar_id="Termine",
                                start_iso="2028-06-01T09:00:00+00:00", end_iso="2028-06-01T09:30:00+00:00")

    assert "list-calendar-calendars" not in commands
    assert jxa_args[0][0] == "Termine"
    assert event.event_id == "applescript-uid-1"


def test_delete_event_sends_the_scope_and_reports_what_was_deleted(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    sent: list[tuple[str, ...]] = []

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        sent.append((command, *args))
        return {"deleted": True, "object_id": "series-1", "scope": "occurrence", "occurrence_start": "2026-11-17T16:00:00Z"}

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)

    result = bridge.delete_event("series-1", scope="occurrence", occurrence_start_iso="2026-11-17T16:00:00Z")

    assert result == (True, "occurrence", "2026-11-17T16:00:00Z")
    assert sent[0][0] == "delete-calendar-event"
    assert json.loads(sent[0][2]) == {"scope": "occurrence", "occurrence_start": "2026-11-17T16:00:00Z"}


def test_unscoped_write_to_a_series_is_not_retried_through_automation(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        raise CalendarBridgeError("RECURRING_EVENT_SCOPE_REQUIRED", "'Standup' repeats, so nothing was deleted.")

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        raise AssertionError("a recurring-scope refusal must not fall back to automation")

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)

    with pytest.raises(CalendarBridgeError) as error:
        bridge.delete_event("series-1")
    assert error.value.error_code == "RECURRING_EVENT_SCOPE_REQUIRED"


def _automation_bridge(monkeypatch, *, recurring: bool) -> tuple[CalendarBridge, list[str]]:
    """A bridge whose native helper is denied, so every write goes through automation."""
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    mutations: list[str] = []

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        raise CalendarBridgeError("PERMISSION_DENIED", "no access")

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        deleting = ".delete()" in script
        assert "refusesRepeatingWrite(found.event, " in script
        if recurring:
            return {"__error__": "RECURRING_SCOPE_NEEDS_NATIVE"}
        mutations.append("delete" if deleting else "update")
        return {"deleted": True} if deleting else dict(_EVENT_PAYLOAD)

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)
    return bridge, mutations


def test_automation_ignores_scope_for_events_that_do_not_repeat(monkeypatch) -> None:
    for event_id in ("event-1", "applescript::v2::token"):
        bridge, mutations = _automation_bridge(monkeypatch, recurring=False)
        assert bridge.delete_event(event_id, scope="occurrence").deleted is True
        bridge.update_event(event_id, title="Sync", scope="occurrence")
        assert mutations == ["delete", "update"]


def test_automation_cannot_apply_a_recurring_scope(monkeypatch) -> None:
    bridge, mutations = _automation_bridge(monkeypatch, recurring=True)


    for event_id in ("series-1", "applescript::v2::token"):
        with pytest.raises(CalendarBridgeError) as error:
            bridge.delete_event(event_id, scope="series")
        assert error.value.error_code == "UNSUPPORTED_OPERATION"
        with pytest.raises(CalendarBridgeError) as error:
            bridge.update_event(event_id, title="Sync", scope="series")
        assert error.value.error_code == "UNSUPPORTED_OPERATION"
    assert mutations == []


def test_automation_refuses_an_unscoped_write_to_a_repeating_event(monkeypatch) -> None:
    # Automation acts on the whole series. Without this refusal an agent asked to
    # cancel one meeting deleted every occurrence, and nobody was asked.
    bridge, mutations = _automation_bridge(monkeypatch, recurring=True)

    for event_id in ("series-1", "applescript::v2::token"):
        with pytest.raises(CalendarBridgeError) as error:
            bridge.delete_event(event_id)
        assert error.value.error_code == "UNSUPPORTED_OPERATION"
        assert "Nothing was changed" in error.value.message
        with pytest.raises(CalendarBridgeError) as error:
            bridge.update_event(event_id, title="Sync")
        assert error.value.error_code == "UNSUPPORTED_OPERATION"
    assert mutations == []


def _run_jxa_write_in_node(script: str, *args: str, recurrence: str) -> dict[str, object]:
    """Run a generated automation write against the stub event; report what it did to the event."""
    node = shutil.which("node")
    if node is None:  # pragma: no cover - depends on the developer machine
        pytest.skip("node is required to execute the generated JXA script")

    harness = (
        _JXA_CALENDAR_STUB
        + f"STUB_EVENT.recurrence = {recurrence};\n"
        + "STUB_EVENT.delete = function () { STUB_EVENT._deleted = true; };\n"
        + script
        + "\nconst result = JSON.parse(run(process.argv.slice(2)));\n"
        + "console.log(JSON.stringify({result: result, deleted: STUB_EVENT._deleted === true, title: STUB_EVENT._summary}));\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as handle:
        handle.write(harness)
        harness_path = handle.name
    completed = subprocess.run([node, harness_path, *args], capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip())


_REPEATS = 'function () { return "FREQ=WEEKLY;INTERVAL=1"; }'
_DOES_NOT_REPEAT = 'function () { return ""; }'
_CANNOT_SAY = 'function () { throw new Error("recurrence is not readable"); }'


def _generated_automation_scripts(monkeypatch) -> dict[str, str]:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    scripts: dict[str, str] = {}

    def fake_run_jxa(script: str, *args: str, timeout: int | None = None) -> dict[str, object]:
        scripts["delete" if "found.event.delete()" in script else "update"] = script
        return {"deleted": True, **_EVENT_PAYLOAD}

    monkeypatch.setattr(bridge, "_run_jxa", fake_run_jxa)
    bridge._fallback_delete_event("event-1")
    bridge._fallback_update_event(
        "event-1", title="Renamed", calendar_id=None, start_iso=None, end_iso=None, notes=None, location=None, all_day=None,
    )
    return scripts


@pytest.mark.parametrize("scoped", [False, True])
def test_generated_automation_scripts_leave_a_repeating_event_untouched(monkeypatch, scoped: bool) -> None:
    scripts = _generated_automation_scripts(monkeypatch)
    fields = json.dumps({"scoped": scoped, "title": "Renamed", "calendar_id": None, "start": None, "end": None,
                         "notes": None, "location": None, "all_day": None, "alarms": None})

    deleted = _run_jxa_write_in_node(scripts["delete"], "event-1", "scoped" if scoped else "", recurrence=_REPEATS)
    assert deleted == {"result": {"__error__": "RECURRING_SCOPE_NEEDS_NATIVE"}, "deleted": False, "title": "Standup"}

    updated = _run_jxa_write_in_node(scripts["update"], "event-1", fields, recurrence=_REPEATS)
    assert updated == {"result": {"__error__": "RECURRING_SCOPE_NEEDS_NATIVE"}, "deleted": False, "title": "Standup"}


def test_generated_automation_scripts_still_write_events_that_do_not_repeat(monkeypatch) -> None:
    scripts = _generated_automation_scripts(monkeypatch)
    fields = json.dumps({"scoped": False, "title": "Renamed", "calendar_id": None, "start": None, "end": None,
                         "notes": None, "location": None, "all_day": None, "alarms": None})

    for recurrence in (_DOES_NOT_REPEAT, _CANNOT_SAY):
        updated = _run_jxa_write_in_node(scripts["update"], "event-1", fields, recurrence=recurrence)
        assert updated["title"] == "Renamed"
        assert updated["result"]["title"] == "Renamed"
        deleted = _run_jxa_write_in_node(scripts["delete"], "event-1", "", recurrence=recurrence)
        assert deleted["result"] == {"deleted": True}
        assert deleted["deleted"] is True


def test_generated_automation_scripts_refuse_a_scope_when_recurrence_is_unknown(monkeypatch) -> None:
    scripts = _generated_automation_scripts(monkeypatch)

    deleted = _run_jxa_write_in_node(scripts["delete"], "event-1", "scoped", recurrence=_CANNOT_SAY)
    assert deleted == {"result": {"__error__": "RECURRING_SCOPE_NEEDS_NATIVE"}, "deleted": False, "title": "Standup"}


def test_recurrence_change_is_not_dropped_when_the_native_helper_falls_back(monkeypatch) -> None:
    # Automation can't write a recurrence rule. The fallback used to run without
    # it and report the update as done.
    bridge, mutations = _automation_bridge(monkeypatch, recurring=False)

    with pytest.raises(CalendarBridgeError) as error:
        bridge.update_event("event-1", title="Sync", recurrence={"frequency": "weekly", "interval": 1})

    assert error.value.error_code == "UNSUPPORTED_OPERATION"
    assert "automation cannot apply recurrence" in error.value.message
    assert mutations == []


@pytest.mark.parametrize("error_code", ["PERMISSION_DENIED", "CALENDAR_NOT_FOUND"])
def test_recurring_create_refuses_automation_fallback(monkeypatch, error_code) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    native = Mock(side_effect=CalendarBridgeError(error_code, "native unavailable"))
    fallback = Mock(return_value=dict(_EVENT_PAYLOAD))
    monkeypatch.setattr(bridge, "_run_helper", native)
    monkeypatch.setattr(bridge, "_fallback_create_event", fallback)

    with pytest.raises(CalendarBridgeError) as error:
        bridge.create_event(
            title="Planning",
            calendar_id="Work",
            start_iso=_EVENT_PAYLOAD["start"],
            end_iso=_EVENT_PAYLOAD["end"],
            recurrence={"frequency": "weekly", "interval": 1},
        )

    assert error.value.error_code == "UNSUPPORTED_OPERATION"
    assert "Calendar automation cannot create repeating events" in error.value.message
    assert error.value.suggestion
    fallback.assert_not_called()


def test_listed_events_say_whether_they_repeat(monkeypatch) -> None:
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        if command == "calendar-access-status":
            return {"status": "full_access", "can_read_events": True, "can_write_events": True}
        return {"items": [{**_EVENT_PAYLOAD, "recurring": True}, {**_EVENT_PAYLOAD, "event_id": "single", "recurring": False}]}

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)

    events = bridge.list_events("2026-03-27T00:00:00-05:00", "2026-03-28T00:00:00-05:00")
    assert [event.recurring for event in events] == [True, False]


def test_date_only_recurrence_end_includes_that_day(monkeypatch) -> None:
    # Issue #79: a weekly series ending "2026-11-24" lost its 10:00 occurrence on
    # the 24th, because EventKit stopped the rule at local midnight that morning.
    captured: dict[str, object] = {}
    bridge = _capture_bridge(monkeypatch, captured)
    bridge.create_event(
        title="Standup",
        calendar_id="calendar-1",
        start_iso="2026-11-03T10:00:00-06:00",
        end_iso="2026-11-03T10:30:00-06:00",
        recurrence={"frequency": "weekly", "interval": 1, "end_date": "2026-11-24"},
    )
    request = captured["request"]
    assert isinstance(request, dict)
    end = datetime.fromisoformat(request["recurrence"]["end_date"])
    assert end.tzinfo is not None
    assert (end.date(), end.time()) == (date(2026, 11, 24), time(23, 59, 59))
    assert request["recurrence"]["frequency"] == "weekly"


def test_update_recurrence_end_date_is_inclusive_but_timestamps_are_kept(monkeypatch) -> None:
    captured: dict[str, object] = {}
    bridge = _capture_bridge(monkeypatch, captured)
    bridge.update_event("event-123", recurrence={"frequency": "daily", "end_date": "2026-12-01"})
    request = captured["request"]
    assert isinstance(request, dict)
    assert datetime.fromisoformat(request["recurrence"]["end_date"]).time() == time(23, 59, 59)

    bridge.update_event("event-123", recurrence={"frequency": "daily", "end_date": "2026-12-01T08:00:00Z"})
    request = captured["request"]
    assert isinstance(request, dict)
    assert request["recurrence"]["end_date"] == "2026-12-01T08:00:00Z"


def test_list_events_rejects_oversized_window_and_limit(tmp_path) -> None:
    bridge = CalendarBridge(tmp_path / "source.swift", tmp_path)
    with pytest.raises(CalendarBridgeError) as wide_exc:
        bridge.list_events("2025-01-01T00:00:00Z", "2027-01-01T00:00:00Z")
    assert wide_exc.value.error_code == "INVALID_INPUT"

    with pytest.raises(CalendarBridgeError) as limit_exc:
        bridge.list_events("2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z", limit=501)
    assert limit_exc.value.error_code == "INVALID_INPUT"


def test_list_events_pages_wide_window_and_stops_at_limit(monkeypatch, tmp_path) -> None:
    bridge = CalendarBridge(tmp_path / "source.swift", tmp_path)
    seen_windows: list[tuple[str, str]] = []

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        if command == "calendar-access-status":
            return {"status": "full_access", "can_read_events": True, "can_write_events": True}
        assert command == "list-calendar-events"
        request = json.loads(args[0])
        seen_windows.append((request["start"], request["end"]))
        page_index = len(seen_windows)
        return {
            "items": [
                {
                    **_EVENT_PAYLOAD,
                    "event_id": "spanning-event",
                    "start": "2026-01-31T23:00:00+00:00",
                    "end": "2026-02-02T01:00:00+00:00",
                },
                {
                    **_EVENT_PAYLOAD,
                    "event_id": f"evt-{page_index}",
                    "start": request["start"],
                    "end": request["end"],
                },
            ]
        }

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)

    events = bridge.list_events("2026-01-01T00:00:00+00:00", "2026-04-01T00:00:00+00:00", limit=3)
    assert len(events) == 3
    assert [e.event_id for e in events] == ["spanning-event", "evt-1", "evt-2"]
    assert seen_windows == [
        ("2026-01-01T00:00:00+00:00", "2026-02-01T00:00:00+00:00"),
        ("2026-02-01T00:00:00+00:00", "2026-04-01T00:00:00+00:00"),
    ]


def test_wide_window_takes_two_native_reads_and_keeps_automation_paged(monkeypatch, tmp_path) -> None:
    bridge = CalendarBridge(tmp_path / "source.swift", tmp_path)
    native: list[tuple[str, str]] = []
    automation: list[tuple[str, str]] = []

    def page(start: str, end: str) -> dict[str, object]:
        return {"items": [{**_EVENT_PAYLOAD, "event_id": f"at-{start}", "start": start, "end": start}]}

    def read(command: str, request: str) -> dict[str, object] | None:
        window = json.loads(request)
        native.append((window["start"], window["end"]))
        return page(*native[-1]) if len(native) == 1 or answers else None

    def fallback(start: str, end: str, **kwargs) -> dict[str, object]:
        automation.append((start, end))
        return page(start, end)

    monkeypatch.setattr(bridge, "_checked_helper_read", read)
    monkeypatch.setattr(bridge, "_helper_read", read)
    monkeypatch.setattr(bridge, "_fallback_events_payload", fallback)
    wide = ("2026-01-01T00:00:00+00:00", "2026-12-31T00:00:00+00:00")

    answers = True
    assert len(bridge.list_events(*wide)) == 2
    assert native == [(wide[0], "2026-02-01T00:00:00+00:00"), ("2026-02-01T00:00:00+00:00", wide[1])]
    assert automation == []

    answers = False
    native.clear()
    assert len(bridge.list_events(*wide)) == 12
    assert len(native) == 2 and len(automation) == 11
    assert all(datetime.fromisoformat(end) - datetime.fromisoformat(start) <= timedelta(days=31) for start, end in automation)


def test_fallback_lists_midnight_at_page_boundary_once(monkeypatch, tmp_path):
    events = [
        _identity_event(id=i, title=title, start=when, end=(datetime.fromisoformat(when) + timedelta(minutes=30)).isoformat())
        for i, (title, when) in enumerate([
            ("Before", "2026-01-31T23:59:59.900Z"),
            ("Boundary", "2026-02-01T00:00:00Z"),
            ("After", "2026-02-01T00:00:01Z"),
            ("End", "2026-03-01T00:00:00Z"),
        ], start=1)
    ]
    bridge, _ = _identity_bridge(monkeypatch, tmp_path, [{"name": "Work", "id": "calendar-1", "events": events}])
    end = "2026-03-01T00:00:00Z"
    wide = bridge.list_events("2026-01-01T00:00:00Z", end, calendar_id="Work")
    short = bridge.list_events("2026-02-01T00:00:00Z", end, calendar_id="Work", limit=1)
    assert [event.title for event in wide] == ["Before", "Boundary", "After"]
    assert [event.title for event in short] == ["Boundary"]


@pytest.mark.parametrize("code", ["EVENT_NOT_FOUND", "HELPER_EXECUTION_FAILED", "PERMISSION_DENIED"])
@pytest.mark.parametrize("method", ["get_event", "update_event", "delete_event"])
def test_native_occurrence_id_never_falls_back_to_automation(monkeypatch, code, method):
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def failed(command: str, *args: str) -> dict[str, object]:
        raise CalendarBridgeError(code, "unavailable")

    def unexpected(*args, **kwargs):
        raise AssertionError("JXA cannot resolve an occurrence id")

    monkeypatch.setattr(bridge, "_run_helper", failed)
    monkeypatch.setattr(bridge, "_fallback_" + method, unexpected)
    with pytest.raises(CalendarBridgeError) as failure:
        getattr(bridge, method)("occurrence::ABC-123@2026-10-12T07:00:00Z")
    assert failure.value.error_code == code


def test_legacy_uid_with_a_date_suffix_still_allows_automation():
    bridge = CalendarBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    assert bridge._should_use_fallback(CalendarBridgeError("PERMISSION_DENIED", "unavailable"), "abc@2026-10-12T07:00:00Z")


def test_automation_calendar_listing_reports_the_real_writable_value(monkeypatch, tmp_path) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    bridge = CalendarBridge(tmp_path / "source.swift", tmp_path)
    stub = """
function calendar(name, writable) { return {name: function () { return name; }, writable: writable}; }
function Application() {
  return {calendars: function () {
    return [
      calendar("Work", function () { return true; }),
      calendar("Holidays", function () { return false; }),
      calendar("Odd", function () { throw new Error("no access"); })
    ];
  }};
}
"""

    def jxa(script, *args, timeout=None):
        path = tmp_path / "calendars.js"
        path.write_text(stub + script + "\nconsole.log(run([]));")
        completed = subprocess.run([node, str(path)], capture_output=True, text=True, check=True)
        return json.loads(completed.stdout)

    monkeypatch.setattr(bridge, "calendar_access_status", lambda: {"can_read_events": False})
    monkeypatch.setattr(bridge, "_run_jxa", jxa)

    assert [(item.name, item.writable) for item in bridge.list_calendars()] == [("Work", True), ("Holidays", False), ("Odd", None)]


def test_calendar_with_unknown_access_is_not_called_read_only() -> None:
    calendars = [CalendarInfo(calendar_id="a", name="Home"), CalendarInfo(calendar_id="b", name="Home", writable=False)]
    with pytest.raises(CalendarBridgeError) as failure:
        match_calendar(calendars, "Home")

    assert "calendar_id: a, access unknown)" in failure.value.message
    assert "calendar_id: b, read-only)" in failure.value.message


def test_wide_automation_listing_names_the_calendars_it_could_not_read(monkeypatch, tmp_path) -> None:
    bridge = CalendarBridge(tmp_path / "source.swift", tmp_path)
    monkeypatch.setattr(bridge, "calendar_access_status", lambda: {"can_read_events": False})
    monkeypatch.setattr(bridge, "_fallback_list_calendars", lambda: {"items": [{"calendar_id": name, "title": name} for name in ("Work", "Home")]})

    def list_one(start_iso, end_iso, calendar_id=None, limit=100):
        if calendar_id == "Home":
            raise CalendarBridgeError("APPLESCRIPT_FALLBACK_TIMEOUT", "slow")
        return {"items": []}

    monkeypatch.setattr(bridge, "_fallback_list_events", list_one)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    # Three pages; the calendar is still named once.
    result = tools.calendar_list_events("2026-01-01T00:00:00Z", "2026-03-20T00:00:00Z")
    assert result.ok is True
    assert result.unread_calendars == ["Home"]

    monkeypatch.setattr(bridge, "_fallback_list_events", lambda *args, **kwargs: {"items": []})
    assert tools.calendar_list_events("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z").unread_calendars == []
