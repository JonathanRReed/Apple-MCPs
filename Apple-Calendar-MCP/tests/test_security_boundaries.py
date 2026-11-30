"""Security boundaries of the Calendar server, proven against its real tool registration.

The Calendar bridge is replaced by a recorder before any tool runs, and
``subprocess`` is replaced by a refusing stub, so neither EventKit nor
osascript can be reached. A blocked write is proven by the bridge write
method never being called.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from typing import Any

import pytest
from mcp import Client

from apple_calendar_mcp import tools
from apple_calendar_mcp.config import load_settings
from apple_calendar_mcp.models import CalendarInfo, EventDetail
from apple_calendar_mcp.permissions import MANAGE_ACTIONS, READ_ACTIONS, SAFETY_ENV_VAR

UNLISTED_READ_ONLY_TOOLS = {
    "calendar_permission_guide",
    "calendar_recheck_permissions",
    "calendar_list_prompts",
    "calendar_get_prompt",
    "search_tools",
    "get_tool_info",
}
WRITE_METHODS = {"create_event", "update_event", "delete_event"}
ARGUMENTS: dict[str, Any] = {
    "title": "Planning",
    "start_iso": "2026-03-02T09:00:00+00:00",
    "end_iso": "2026-03-02T10:00:00+00:00",
    "calendar_id": "c-work",
    "event_id": "work-event",
}


class BridgeReached(AssertionError):
    pass


def _event(event_id: str) -> EventDetail:
    name = "Private" if event_id.startswith("private") else "Work"
    return EventDetail(
        event_id=event_id,
        title="Event",
        calendar_id=f"c-{name.lower()}",
        calendar_name=name,
        start="2026-03-02T09:00:00+00:00",
        end="2026-03-02T10:00:00+00:00",
        all_day=False,
    )


class RecordingBridge:
    """Two calendars, Work and Private. Reads answer; every write is recorded and refused."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            if name == "list_calendars":
                return [CalendarInfo(calendar_id="c-work", name="Work"), CalendarInfo(calendar_id="c-private", name="Private")]
            if name == "get_event":
                return _event(args[0] if args else kwargs["event_id"])
            if name == "list_events":
                return []
            if name == "helper_available":
                return True, True
            if name == "calendar_access_status":
                return {"status": "authorized", "can_read_events": True, "can_write_events": True}
            raise BridgeReached(f"Calendar bridge write reached: {name}")

        return method

    def writes(self) -> list[str]:
        return [name for name in self.calls if name in WRITE_METHODS]


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a test reached a real process: {args!r}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    for name in ("APPLE_CALENDAR_MCP_SAFETY_MODE", "APPLE_CALENDAR_MCP_ALLOWED_CALENDARS", "APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS"):
        monkeypatch.delenv(name, raising=False)
    load_settings.cache_clear()
    bridge = RecordingBridge()
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    yield bridge
    load_settings.cache_clear()


def _configure(monkeypatch, mode: str, **env: str) -> None:
    monkeypatch.setenv("APPLE_CALENDAR_MCP_SAFETY_MODE", mode)
    for name, value in env.items():
        monkeypatch.setenv(f"APPLE_CALENDAR_MCP_{name}", value)
    load_settings.cache_clear()


def _arguments(schema: dict[str, Any]) -> dict[str, Any]:
    arguments: dict[str, Any] = {}
    for name in schema.get("required", []):
        spec = schema["properties"][name]
        kinds = {option.get("type") for option in spec.get("anyOf", [spec])}
        arguments[name] = ARGUMENTS.get(name, ["x"] if "array" in kinds else 1 if "integer" in kinds else "x")
    return arguments


def _mutating(tool) -> bool:
    return tool.annotations is None or tool.annotations.read_only_hint is not True


def _sweep() -> dict[str, str]:
    outcomes: dict[str, str] = {}

    async def run() -> None:
        async with Client(tools.mcp) as client:
            for tool in (await client.list_tools()).tools:
                if _mutating(tool):
                    result = await client.call_tool(tool.name, _arguments(tool.input_schema))
                    outcomes[tool.name] = json.dumps(result.structured_content, default=str)

    asyncio.run(run())
    return outcomes


def test_every_registered_tool_is_classified() -> None:
    registered = {tool.name: tool for tool in asyncio.run(tools.mcp.list_tools())}
    for name, tool in registered.items():
        if _mutating(tool):
            assert name in MANAGE_ACTIONS, f"{name} writes but is not gated by apple_calendar_mcp.permissions"
        else:
            assert name in READ_ACTIONS | UNLISTED_READ_ONLY_TOOLS, f"{name} is registered but not classified"
    assert set(registered) >= MANAGE_ACTIONS | READ_ACTIONS


def test_safe_readonly_reaches_no_calendar_write(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "safe_readonly")
    outcomes = _sweep()
    assert set(outcomes) == MANAGE_ACTIONS
    assert isolated.writes() == []
    for name, text in outcomes.items():
        assert "WRITE_BLOCKED" in text and SAFETY_ENV_VAR in text, f"{name}: {text[:300]}"


def test_safe_manage_control_reaches_every_write(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "safe_manage")
    _sweep()
    assert set(isolated.writes()) == WRITE_METHODS


BLOCKED_WRITES = {
    "create-in-other-calendar": lambda: tools.calendar_create_event("T", ARGUMENTS["start_iso"], ARGUMENTS["end_iso"], "c-private"),
    "create-in-unknown-calendar": lambda: tools.calendar_create_event("T", ARGUMENTS["start_iso"], ARGUMENTS["end_iso"], "c-missing"),
    "update-other-calendar-event": lambda: tools.calendar_update_event("private-event", title="New"),
    "move-event-out-of-scope": lambda: tools.calendar_update_event("work-event", calendar_id="c-private"),
    "move-event-to-unknown-calendar": lambda: tools.calendar_update_event("work-event", calendar_id="c-missing"),
    "delete-other-calendar-event": lambda: tools.calendar_delete_event("private-event"),
}


@pytest.mark.parametrize("setting", ["ALLOWED_CALENDARS", "WRITE_ALLOWED_CALENDARS"])
@pytest.mark.parametrize("case", sorted(BLOCKED_WRITES))
def test_calendar_allowlists_block_writes_before_the_bridge(monkeypatch, isolated, setting, case) -> None:
    _configure(monkeypatch, "full_access", **{setting: "Work"})

    result = BLOCKED_WRITES[case]()

    assert result.ok is False
    assert result.error.error_code in {"CALENDAR_BLOCKED", "CALENDAR_WRITE_BLOCKED"}
    assert isolated.writes() == []


@pytest.mark.parametrize("setting", ["ALLOWED_CALENDARS", "WRITE_ALLOWED_CALENDARS"])
def test_calendar_allowlists_still_allow_the_listed_calendar(monkeypatch, isolated, setting) -> None:
    _configure(monkeypatch, "safe_manage", **{setting: "Work"})

    with pytest.raises(BridgeReached):
        tools.calendar_create_event("T", ARGUMENTS["start_iso"], ARGUMENTS["end_iso"], "c-work")
    with pytest.raises(BridgeReached):
        tools.calendar_delete_event("work-event")

    assert isolated.writes() == ["create_event", "delete_event"]


def test_delete_needs_only_safe_manage(monkeypatch, isolated) -> None:
    # Calendar has no full_access-only tool: the bundle text says "full_access: same as safe_manage".
    _configure(monkeypatch, "safe_manage")
    with pytest.raises(BridgeReached):
        tools.calendar_delete_event("work-event")
    assert isolated.writes() == ["delete_event"]
