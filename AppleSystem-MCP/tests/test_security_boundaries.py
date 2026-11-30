"""Security boundaries of the System server, proven against its real tool registration.

The mode sweep replaces the System bridge with a recorder. The GUI tests use
the real bridge with ``subprocess`` replaced by a refusing stub, so no
osascript, System Events, pbcopy or defaults command can run.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from typing import Any

import pytest
from mcp import Client

from apple_system_mcp import tools
from apple_system_mcp.config import load_settings
from apple_system_mcp.permissions import MANAGE_ACTIONS, READ_ONLY_ACTIONS, SAFETY_ENV_VAR
from apple_system_mcp.system_bridge import SystemBridge

UNLISTED_READ_ONLY_TOOLS = {"system_permission_guide", "system_list_prompts", "system_get_prompt", "search_tools", "get_tool_info"}
ARGUMENTS: dict[str, Any] = {"text": "hello", "key": "n", "mode": "dark", "enabled": True, "menu_path": ["File", "New"], "title": "t", "body": "b", "value": "v", "label": "OK"}
GUI_INPUT_TOOLS = {
    "system_gui_click_menu_path": {"menu_path": ["File", "New"]},
    "system_gui_press_keys": {"key": "return"},
    "system_gui_type_text": {"text": "rm -rf ~"},
    "system_gui_click_button": {"label": "Send"},
    "system_gui_choose_popup_value": {"label": "Account", "value": "Other"},
}


class BridgeReached(AssertionError):
    pass


class RecordingBridge:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            raise BridgeReached(f"System bridge reached: {name}")

        return method


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    processes: list[Any] = []

    def refuse(*args, **kwargs):
        processes.append(args)
        raise AssertionError(f"a test reached a real process: {args!r}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.delenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", raising=False)
    load_settings.cache_clear()
    yield processes
    load_settings.cache_clear()


def _configure(monkeypatch, mode: str, gui_allowed_apps: str | None = None) -> None:
    monkeypatch.setenv("APPLE_SYSTEM_MCP_SAFETY_MODE", mode)
    if gui_allowed_apps is not None:
        monkeypatch.setenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", gui_allowed_apps)
    load_settings.cache_clear()


def _mutating(tool) -> bool:
    return tool.annotations is None or tool.annotations.read_only_hint is not True


def _sweep(monkeypatch) -> tuple[RecordingBridge, dict[str, str]]:
    bridge = RecordingBridge()
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    outcomes: dict[str, str] = {}

    async def run() -> None:
        async with Client(tools.mcp) as client:
            for tool in (await client.list_tools()).tools:
                if _mutating(tool):
                    arguments = {name: ARGUMENTS.get(name, "x") for name in tool.input_schema.get("required", [])}
                    if "bundle_id" in tool.input_schema.get("properties", {}):
                        arguments.setdefault("bundle_id", "com.apple.TextEdit")
                    result = await client.call_tool(tool.name, arguments)
                    outcomes[tool.name] = json.dumps(result.structured_content, default=str)

    asyncio.run(run())
    return bridge, outcomes


def test_every_registered_tool_is_classified() -> None:
    registered = {tool.name: tool for tool in asyncio.run(tools.mcp.list_tools())}
    for name, tool in registered.items():
        if _mutating(tool):
            assert name in MANAGE_ACTIONS, f"{name} changes the Mac but is not gated by apple_system_mcp.permissions"
        else:
            assert name in READ_ONLY_ACTIONS | UNLISTED_READ_ONLY_TOOLS, f"{name} is registered but not classified"
    assert set(registered) >= MANAGE_ACTIONS | READ_ONLY_ACTIONS


def test_safe_readonly_reaches_no_system_change(monkeypatch) -> None:
    _configure(monkeypatch, "safe_readonly")
    bridge, outcomes = _sweep(monkeypatch)
    assert set(outcomes) == MANAGE_ACTIONS
    assert bridge.calls == []
    for name, text in outcomes.items():
        assert "SAFETY_RESTRICTION" in text and SAFETY_ENV_VAR in text, f"{name}: {text[:300]}"


def test_safe_manage_control_reaches_every_change(monkeypatch) -> None:
    _configure(monkeypatch, "safe_manage")
    bridge, outcomes = _sweep(monkeypatch)
    assert len(bridge.calls) == len(MANAGE_ACTIONS), outcomes


@pytest.mark.parametrize("tool_name", sorted(GUI_INPUT_TOOLS))
@pytest.mark.parametrize(
    ("allowed", "target", "code"),
    [
        ("", "com.apple.TextEdit", "GUI_TARGET_NOT_ALLOWED"),
        ("com.apple.TextEdit", "com.apple.mail", "GUI_TARGET_NOT_ALLOWED"),
        ("com.apple.Terminal", "com.apple.Terminal", "TERMINAL_TARGET_REFUSED"),
        ("com.apple.TextEdit", None, "INVALID_INPUT"),
    ],
    ids=["empty-allowlist", "unlisted-app", "terminal-even-if-listed", "no-target"],
)
def test_gui_input_tools_refuse_before_any_script(monkeypatch, isolated, tool_name, allowed, target, code) -> None:
    _configure(monkeypatch, "full_access", gui_allowed_apps=allowed)
    monkeypatch.setattr(tools, "_bridge", lambda: SystemBridge())

    result = getattr(tools, tool_name)(**GUI_INPUT_TOOLS[tool_name], bundle_id=target)

    assert result.ok is False and result.error.error_code == code
    assert isolated == []
