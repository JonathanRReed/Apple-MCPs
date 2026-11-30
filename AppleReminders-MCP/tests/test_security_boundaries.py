"""Security boundaries of the Reminders server, proven against its real tool registration.

The Reminders bridge is replaced by a recorder before any tool runs, and
``subprocess`` is replaced by a refusing stub, so the EventKit helper cannot be
built or run. A blocked write is proven by the bridge write method never being called.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from typing import Any

import pytest
from mcp import Client

from apple_reminders_mcp import tools
from apple_reminders_mcp.config import load_settings
from apple_reminders_mcp.models import ReminderDetail, ReminderListInfo
from apple_reminders_mcp.permissions import FULL_ACCESS_ACTIONS, MANAGE_ACTIONS, READ_ACTIONS, SAFETY_ENV_VAR

UNLISTED_READ_ONLY_TOOLS = {
    "reminders_permission_guide",
    "reminders_recheck_permissions",
    "reminders_list_prompts",
    "reminders_get_prompt",
    "search_tools",
    "get_tool_info",
}
WRITE_METHODS = {"create_list", "delete_list", "create_reminder", "update_reminder", "set_completed", "delete_reminder"}
ARGUMENTS: dict[str, Any] = {"title": "Task", "list_id": "Work", "reminder_id": "Work"}


class BridgeReached(AssertionError):
    pass


class RecordingBridge:
    """Lists Work and Private; a reminder's id names its list. Writes are recorded and refused."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            if name == "list_lists":
                return [ReminderListInfo(list_id=title, title=title, allows_content_modifications=True) for title in ("Work", "Private")]
            if name == "get_reminder":
                reminder_id = args[0] if args else kwargs["reminder_id"]
                return ReminderDetail(reminder_id=reminder_id, title="Task", list_id=reminder_id, list_name=reminder_id)
            if name == "list_reminders":
                return []
            if name == "helper_available":
                return True, True
            if name == "access_status":
                return {"status": "authorized", "can_read_events": True}
            raise BridgeReached(f"Reminders bridge write reached: {name}")

        return method

    def writes(self) -> list[str]:
        return [name for name in self.calls if name in WRITE_METHODS]


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a test reached a real process: {args!r}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.delenv("APPLE_REMINDERS_MCP_ALLOWED_LISTS", raising=False)
    load_settings.cache_clear()
    bridge = RecordingBridge()
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    yield bridge
    load_settings.cache_clear()


def _configure(monkeypatch, mode: str, allowed_lists: str | None = None) -> None:
    monkeypatch.setenv("APPLE_REMINDERS_MCP_SAFETY_MODE", mode)
    if allowed_lists is not None:
        monkeypatch.setenv("APPLE_REMINDERS_MCP_ALLOWED_LISTS", allowed_lists)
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
            assert name in MANAGE_ACTIONS | FULL_ACCESS_ACTIONS, f"{name} writes but is not gated by apple_reminders_mcp.permissions"
        else:
            assert name in READ_ACTIONS | UNLISTED_READ_ONLY_TOOLS, f"{name} is registered but not classified"
    assert set(registered) >= MANAGE_ACTIONS | FULL_ACCESS_ACTIONS | READ_ACTIONS


def test_safe_readonly_reaches_no_reminders_write(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "safe_readonly")
    outcomes = _sweep()
    assert set(outcomes) == MANAGE_ACTIONS | FULL_ACCESS_ACTIONS
    assert isolated.writes() == []
    for name, text in outcomes.items():
        assert "WRITE_BLOCKED" in text and SAFETY_ENV_VAR in text, f"{name}: {text[:300]}"


def test_safe_manage_reaches_no_delete(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "safe_manage")
    outcomes = _sweep()
    assert {"delete_reminder", "delete_list"}.isdisjoint(isolated.writes())
    for name in FULL_ACCESS_ACTIONS:
        assert "full_access" in outcomes[name], outcomes[name]
    # Control: the non-delete writes do reach the bridge in safe_manage.
    assert set(isolated.writes()) == WRITE_METHODS - {"delete_reminder", "delete_list"}


def test_full_access_control_reaches_every_write(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "full_access")
    _sweep()
    assert set(isolated.writes()) == WRITE_METHODS


# Cases test_scope_regressions.py does not already cover (it covers delete_list,
# update source/destination and create in an unresolved list).
BLOCKED_BY_LIST = {
    "create-in-other-list": lambda: tools.reminders_create_reminder("Task", "Private"),
    "complete-in-other-list": lambda: tools.reminders_complete_reminder("Private"),
    "uncomplete-in-other-list": lambda: tools.reminders_uncomplete_reminder("Private"),
    "delete-in-other-list": lambda: tools.reminders_delete_reminder("Private"),
    "create-list-outside-allowlist": lambda: tools.reminders_create_list("Shopping"),
}


@pytest.mark.parametrize("case", sorted(BLOCKED_BY_LIST))
def test_allowed_lists_block_writes_before_the_bridge(monkeypatch, isolated, case) -> None:
    _configure(monkeypatch, "full_access", allowed_lists="Work")

    result = BLOCKED_BY_LIST[case]()

    assert result.ok is False and result.error.error_code == "LIST_BLOCKED"
    assert isolated.writes() == []


def test_get_of_reminder_in_other_list_is_blocked(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "full_access", allowed_lists="Work")
    result = tools.reminders_get_reminder("Private")
    assert result.ok is False and result.error.error_code == "LIST_BLOCKED"
    assert not hasattr(result, "reminder")
