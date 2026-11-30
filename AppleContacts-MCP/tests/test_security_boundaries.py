"""Security boundaries of the Contacts server, proven against its real tool registration.

The Contacts bridge is replaced by a recorder before any tool runs, and
``subprocess`` is replaced by a refusing stub, so the native helper cannot be
built or run. A blocked write is proven by the bridge write method never being called.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from typing import Any

import pytest
from mcp import Client

from apple_contacts_mcp import tools
from apple_contacts_mcp.config import load_settings
from apple_contacts_mcp.permissions import FULL_ACCESS_ACTIONS, MANAGE_ACTIONS, READ_ACTIONS, SAFETY_ENV_VAR

UNLISTED_READ_ONLY_TOOLS = {
    "contacts_permission_guide",
    "contacts_recheck_permissions",
    "contacts_list_prompts",
    "contacts_get_prompt",
    "search_tools",
    "get_tool_info",
}
WRITE_METHODS = {"create_contact", "update_contact", "delete_contact"}
ARGUMENTS: dict[str, Any] = {"first_name": "Ada", "contact_id": "contact-1"}


class BridgeReached(AssertionError):
    pass


class RecordingBridge:
    """Records every call and refuses all of them; the swept tools are writes."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            raise BridgeReached(f"Contacts bridge reached: {name}")

        return method

    def writes(self) -> list[str]:
        return [name for name in self.calls if name in WRITE_METHODS]


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a test reached a real process: {args!r}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    load_settings.cache_clear()
    bridge = RecordingBridge()
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    yield bridge
    load_settings.cache_clear()


def _configure(monkeypatch, mode: str) -> None:
    monkeypatch.setenv("APPLE_CONTACTS_MCP_SAFETY_MODE", mode)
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
            assert name in MANAGE_ACTIONS | FULL_ACCESS_ACTIONS, f"{name} writes but is not gated by apple_contacts_mcp.permissions"
        else:
            assert name in READ_ACTIONS | UNLISTED_READ_ONLY_TOOLS, f"{name} is registered but not classified"
    assert set(registered) >= MANAGE_ACTIONS | FULL_ACCESS_ACTIONS | READ_ACTIONS


def test_safe_readonly_reaches_no_contacts_write(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "safe_readonly")
    outcomes = _sweep()
    assert set(outcomes) == MANAGE_ACTIONS | FULL_ACCESS_ACTIONS
    assert isolated.calls == []
    for name, text in outcomes.items():
        assert "WRITE_BLOCKED" in text and SAFETY_ENV_VAR in text, f"{name}: {text[:300]}"


def test_safe_manage_reaches_no_delete(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "safe_manage")
    outcomes = _sweep()
    assert "delete_contact" not in isolated.calls
    assert "full_access" in outcomes["contacts_delete_contact"]
    # Control: create and update do reach the bridge in safe_manage.
    assert set(isolated.writes()) == {"create_contact", "update_contact"}


def test_full_access_control_reaches_every_write(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "full_access")
    _sweep()
    assert set(isolated.writes()) == WRITE_METHODS
