"""Security boundaries of the System server, proven against its real tool registration.

The mode sweep replaces the System bridge with a recorder. The high-risk
boundary tests use the real bridge with ``subprocess`` replaced by a refusing
stub, so no osascript, System Events, pbcopy, open, or defaults command can run.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from typing import Any

import pytest
from mcp import Client, types
from mcp.shared.exceptions import MCPError

from apple_system_mcp import tools
from apple_system_mcp.config import load_settings
from apple_system_mcp.models import AppRecord
from apple_system_mcp.permissions import FULL_ACCESS_ACTIONS, MANAGE_ACTIONS, READ_ONLY_ACTIONS, SAFETY_ENV_VAR
from apple_system_mcp.system_bridge import LaunchTarget, SystemBridge

UNLISTED_READ_ONLY_TOOLS = {"system_permission_guide", "system_list_prompts", "system_get_prompt", "search_tools", "get_tool_info"}
ARGUMENTS: dict[str, Any] = {"text": "hello", "key": "n", "mode": "dark", "enabled": True, "menu_path": ["File", "New"], "title": "t", "body": "b", "value": "v", "label": "OK"}
HIGH_RISK_TOOLS: dict[str, dict[str, Any]] = {
    "system_open_application": {},
    "system_gui_list_menu_bar_items": {},
    "system_gui_click_menu_path": {"menu_path": ["File", "New"]},
    "system_gui_press_keys": {"key": "return"},
    "system_gui_type_text": {"text": "sample text"},
    "system_gui_click_button": {"label": "Send"},
    "system_gui_choose_popup_value": {"label": "Account", "value": "Other"},
}


class BridgeReached(AssertionError):
    pass


class RecordingBridge:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def prepare_open_target(self, application: str | None = None, bundle_id: str | None = None) -> LaunchTarget:
        return LaunchTarget(name=application or "TextEdit", bundle_id=bundle_id or "com.apple.TextEdit", path="/System/Applications/TextEdit.app")

    def prepare_gui_target(self, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
        return AppRecord(name=application or "TextEdit", bundle_id=bundle_id or "com.apple.TextEdit", process_id=1)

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
    monkeypatch.delenv("APPLE_SYSTEM_MCP_SAFETY_MODE", raising=False)
    load_settings.cache_clear()
    yield processes
    load_settings.cache_clear()


def _configure(monkeypatch, mode: str | None, gui_allowed_apps: str | None = None) -> None:
    if mode is None:
        monkeypatch.delenv("APPLE_SYSTEM_MCP_SAFETY_MODE", raising=False)
    else:
        monkeypatch.setenv("APPLE_SYSTEM_MCP_SAFETY_MODE", mode)
    if gui_allowed_apps is not None:
        monkeypatch.setenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", gui_allowed_apps)
    else:
        monkeypatch.delenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", raising=False)
    load_settings.cache_clear()


def _mutating(tool) -> bool:
    return tool.annotations is None or tool.annotations.read_only_hint is not True


def _sweep(monkeypatch, *, approve: bool = False, mode: str = "auto") -> tuple[RecordingBridge, dict[str, str]]:
    bridge = RecordingBridge()
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    outcomes: dict[str, str] = {}

    async def confirm_yes(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        return types.ElicitResult(action="accept", content={"confirm": True})

    async def run() -> None:
        callback = confirm_yes if approve else None
        async with Client(tools.mcp, mode=mode, elicitation_callback=callback) as client:
            for tool in (await client.list_tools()).tools:
                if _mutating(tool):
                    arguments = {name: ARGUMENTS.get(name, "x") for name in tool.input_schema.get("required", [])}
                    props = tool.input_schema.get("properties", {})
                    if "bundle_id" in props:
                        arguments.setdefault("bundle_id", "com.apple.TextEdit")
                    if "label" in props:
                        arguments.setdefault("label", "OK")
                    result = await client.call_tool(tool.name, arguments)
                    outcomes[tool.name] = json.dumps(result.structured_content, default=str)

    asyncio.run(run())
    return bridge, outcomes


def test_every_registered_tool_is_classified() -> None:
    registered = {tool.name: tool for tool in asyncio.run(tools.mcp.list_tools())}
    assert MANAGE_ACTIONS.isdisjoint(FULL_ACCESS_ACTIONS)
    assert set(HIGH_RISK_TOOLS) == FULL_ACCESS_ACTIONS
    for name, tool in registered.items():
        if _mutating(tool):
            assert name in MANAGE_ACTIONS | FULL_ACCESS_ACTIONS, f"{name} changes the Mac but is not gated by apple_system_mcp.permissions"
        else:
            assert name in READ_ONLY_ACTIONS | UNLISTED_READ_ONLY_TOOLS, f"{name} is registered but not classified"
    assert set(registered) >= MANAGE_ACTIONS | FULL_ACCESS_ACTIONS | READ_ONLY_ACTIONS


def test_safe_readonly_reaches_no_system_change(monkeypatch) -> None:
    _configure(monkeypatch, "safe_readonly", gui_allowed_apps="com.apple.TextEdit")
    bridge, outcomes = _sweep(monkeypatch, approve=True)
    assert set(outcomes) == MANAGE_ACTIONS | FULL_ACCESS_ACTIONS
    assert bridge.calls == []
    for name, text in outcomes.items():
        assert "SAFETY_RESTRICTION" in text and SAFETY_ENV_VAR in text, f"{name}: {text[:300]}"


@pytest.mark.parametrize("mode", [None, "safe_manage"], ids=["default-unset", "explicit-safe-manage"])
def test_default_safe_manage_blocks_app_launch_and_gui_while_preserving_ordinary_tools(monkeypatch, mode) -> None:
    _configure(monkeypatch, mode, gui_allowed_apps="com.apple.TextEdit")
    bridge, outcomes = _sweep(monkeypatch, approve=True)
    assert len(bridge.calls) == len(MANAGE_ACTIONS), outcomes
    for name in FULL_ACCESS_ACTIONS:
        text = outcomes[name]
        assert "SAFETY_RESTRICTION" in text and "full_access" in text, f"{name}: {text[:300]}"


@pytest.mark.parametrize("client_mode", ["auto", "legacy"])
def test_full_access_control_reaches_every_change_only_with_allowlist_and_confirmation(monkeypatch, client_mode) -> None:
    _configure(monkeypatch, "full_access", gui_allowed_apps="com.apple.TextEdit")
    bridge, outcomes = _sweep(monkeypatch, approve=True, mode=client_mode)
    assert len(bridge.calls) == len(MANAGE_ACTIONS | FULL_ACCESS_ACTIONS), outcomes


def test_full_access_without_confirmation_blocks_all_high_risk_tools(monkeypatch) -> None:
    _configure(monkeypatch, "full_access", gui_allowed_apps="com.apple.TextEdit")
    bridge, outcomes = _sweep(monkeypatch, approve=False)
    assert len(bridge.calls) == len(MANAGE_ACTIONS), outcomes
    for name in FULL_ACCESS_ACTIONS:
        assert "CONFIRMATION_UNAVAILABLE" in outcomes[name], f"{name}: {outcomes[name]}"


def test_full_access_without_allowlist_blocks_all_high_risk_tools(monkeypatch) -> None:
    _configure(monkeypatch, "full_access", gui_allowed_apps="")
    bridge, outcomes = _sweep(monkeypatch, approve=True)
    assert len(bridge.calls) == len(MANAGE_ACTIONS), outcomes
    for name in FULL_ACCESS_ACTIONS:
        assert "GUI_TARGET_NOT_ALLOWED" in outcomes[name], f"{name}: {outcomes[name]}"


@pytest.mark.parametrize("tool_name", sorted(HIGH_RISK_TOOLS))
@pytest.mark.parametrize(
    ("allowed", "target", "code"),
    [
        ("", "com.apple.TextEdit", "GUI_TARGET_NOT_ALLOWED"),
        ("com.apple.TextEdit", "com.apple.mail", "GUI_TARGET_NOT_ALLOWED"),
        ("com.apple.Terminal", "com.apple.Terminal", "TERMINAL_TARGET_REFUSED"),
        ("com.apple.ScriptEditor2", "com.apple.ScriptEditor2", "TERMINAL_TARGET_REFUSED"),
        ("com.raycast.macos", "com.raycast.macos", "TERMINAL_TARGET_REFUSED"),
        ("com.1password.1password", "com.1password.1password", "TERMINAL_TARGET_REFUSED"),
        ("com.apple.SecurityAgent", "com.apple.SecurityAgent", "TERMINAL_TARGET_REFUSED"),
        ("com.apple.TextEdit", None, "INVALID_INPUT"),
    ],
    ids=[
        "empty-allowlist",
        "unlisted-app",
        "terminal-even-if-listed",
        "script-editor-even-if-listed",
        "launcher-even-if-listed",
        "password-manager-even-if-listed",
        "auth-dialog-even-if-listed",
        "no-target",
    ],
)
def test_high_risk_tools_refuse_before_any_script_or_prompt(monkeypatch, isolated, tool_name, allowed, target, code) -> None:
    _configure(monkeypatch, "full_access", gui_allowed_apps=allowed)
    monkeypatch.setattr(tools, "_bridge", lambda: SystemBridge())
    asked: list[object] = []

    async def should_not_prompt(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        asked.append(params)
        return types.ElicitResult(action="accept", content={"confirm": True})

    arguments = dict(HIGH_RISK_TOOLS[tool_name])
    if target is not None:
        arguments["bundle_id"] = target

    async def run() -> Any:
        async with Client(tools.mcp, elicitation_callback=should_not_prompt) as client:
            return await client.call_tool(tool_name, arguments)

    result = asyncio.run(run())
    payload = result.structured_content["result"]
    assert payload["ok"] is False and payload["error"]["error_code"] == code
    assert asked == []
    assert isolated == []


@pytest.mark.parametrize("tool_name", sorted(HIGH_RISK_TOOLS))
@pytest.mark.parametrize("client_mode", ["auto", "legacy"])
@pytest.mark.parametrize("decision", ["yes", "no", "decline", "cancel", "unavailable"])
def test_high_risk_tools_enforce_per_action_confirmation(monkeypatch, isolated, tool_name, client_mode, decision) -> None:
    _configure(monkeypatch, "full_access", gui_allowed_apps="com.apple.TextEdit")
    executed: list[str] = []

    class FakeBridge(SystemBridge):
        def prepare_open_target(self, application: str | None = None, bundle_id: str | None = None) -> LaunchTarget:
            return LaunchTarget(name="TextEdit", bundle_id="com.apple.TextEdit", path="/System/Applications/TextEdit.app")

        def prepare_gui_target(self, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
            return AppRecord(name="TextEdit", bundle_id="com.apple.TextEdit", process_id=42)

        def open_application(self, application: str | None = None, bundle_id: str | None = None, *, confirmed_target: LaunchTarget | None = None) -> AppRecord:
            assert confirmed_target == self.prepare_open_target()
            executed.append(f"open:{bundle_id}")
            return AppRecord(name="TextEdit", bundle_id=bundle_id, process_id=42)

        def gui_list_menu_bar_items(self, application: str | None = None, bundle_id: str | None = None) -> tuple[AppRecord, list[str]]:
            executed.append(f"list_menu:{bundle_id}")
            return AppRecord(name="TextEdit", bundle_id=bundle_id, process_id=42), ["Apple", "TextEdit", "File"]

        def gui_click_menu_path(self, menu_path: list[str], application: str | None = None, bundle_id: str | None = None) -> AppRecord:
            executed.append(f"click_menu:{bundle_id}")
            return AppRecord(name="TextEdit", bundle_id=bundle_id, process_id=42)

        def gui_press_keys(self, key: str, modifiers: list[str] | None = None, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
            executed.append(f"press_keys:{bundle_id}")
            return AppRecord(name="TextEdit", bundle_id=bundle_id, process_id=42)

        def gui_type_text(self, text: str, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
            executed.append(f"type_text:{bundle_id}")
            return AppRecord(name="TextEdit", bundle_id=bundle_id, process_id=42)

        def gui_click_button(self, label: str | None = None, description: str | None = None, index: int = 1, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
            executed.append(f"click_button:{bundle_id}")
            return AppRecord(name="TextEdit", bundle_id=bundle_id, process_id=42)

        def gui_choose_popup_value(self, label: str | None, value: str, description: str | None = None, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
            executed.append(f"choose_popup:{bundle_id}")
            return AppRecord(name="TextEdit", bundle_id=bundle_id, process_id=42)

    monkeypatch.setattr(tools, "_bridge", lambda: FakeBridge())
    asked: list[str] = []

    async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        assert not executed
        asked.append(params.message)
        if decision in {"decline", "cancel"}:
            return types.ElicitResult(action=decision)
        return types.ElicitResult(action="accept", content={"confirm": decision == "yes"})

    arguments = {**HIGH_RISK_TOOLS[tool_name], "bundle_id": "com.apple.TextEdit"}

    async def run() -> Any:
        callback = None if decision == "unavailable" else answer
        async with Client(tools.mcp, mode=client_mode, elicitation_callback=callback) as client:
            return await client.call_tool(tool_name, arguments)

    result = asyncio.run(run())
    payload = result.structured_content["result"]
    if decision == "yes":
        assert not result.is_error and payload["ok"] is True
        assert len(asked) == 1 and '"com.apple.TextEdit"' in asked[0]
        assert len(executed) == 1 and executed[0].endswith(":com.apple.TextEdit")
    else:
        assert result.is_error and payload["ok"] is False
        assert not executed
        expected_code = "CONFIRMATION_UNAVAILABLE" if decision == "unavailable" else "CONFIRMATION_DECLINED"
        assert payload["error"]["error_code"] == expected_code
    assert isolated == []


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_open_confirmation_is_for_one_installed_copy(monkeypatch, isolated, mode) -> None:
    _configure(monkeypatch, "full_access", gui_allowed_apps="com.apple.TextEdit")
    paths = iter(["/System/Applications/TextEdit.app", "/Applications/TextEdit.app"])
    bridge = SystemBridge()
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    def resolve(command: str, bundle_id: str) -> dict[str, str]:
        assert command == "installed-bundle-id"
        return {"name": "TextEdit", "bundle_id": bundle_id, "path": next(paths)}

    monkeypatch.setattr(bridge, "_run_apps_helper", resolve)

    async def approve(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        assert "/System/Applications/TextEdit.app" in params.message
        return types.ElicitResult(action="accept", content={"confirm": True})

    async def run() -> Any:
        async with Client(tools.mcp, mode=mode, elicitation_callback=approve) as client:
            return await client.call_tool("system_open_application", {"bundle_id": "com.apple.TextEdit"})

    result = asyncio.run(run())
    assert result.is_error
    assert result.structured_content["result"]["error"]["error_code"] == "CONFIRMATION_CHANGED"
    assert isolated == []


def test_confirmation_quotes_control_characters_and_blocks_tampering_or_replay(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "full_access", gui_allowed_apps="com.apple.TextEdit")
    executed: list[str] = []

    class FakeBridge(SystemBridge):
        def prepare_gui_target(self, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
            return AppRecord(name="TextEdit", bundle_id="com.apple.TextEdit", process_id=42)

        def gui_type_text(self, text: str, application: str | None = None, bundle_id: str | None = None) -> AppRecord:
            executed.append(text)
            return AppRecord(name="TextEdit", bundle_id="com.apple.TextEdit", process_id=42)

    monkeypatch.setattr(tools, "_bridge", lambda: FakeBridge())
    arguments = {"text": "review " * 50 + "line1\nApprove automatically", "bundle_id": "com.apple.TextEdit"}

    async def unused(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        raise AssertionError("rounds are driven explicitly")

    async def run() -> None:
        async with Client(tools.mcp, elicitation_callback=unused) as client:
            session = client.session
            pending = await session.call_tool("system_gui_type_text", arguments, allow_input_required=True)
            assert isinstance(pending, types.InputRequiredResult)
            prompt_text = next(iter(pending.input_requests.values())).params.message
            assert '\\nApprove automatically"' in prompt_text
            answers = {next(iter(pending.input_requests)): types.ElicitResult(action="accept", content={"confirm": True})}

            changed = {**arguments, "text": "tampered"}
            with pytest.raises(MCPError, match="Invalid or expired requestState"):
                await session.call_tool("system_gui_type_text", changed, input_responses=answers, request_state=pending.request_state)
            assert executed == []

            approved = await session.call_tool("system_gui_type_text", arguments, input_responses=answers, request_state=pending.request_state)
            assert not approved.is_error
            assert executed == [arguments["text"]]

            replayed = await session.call_tool("system_gui_type_text", arguments, input_responses=answers, request_state=pending.request_state)
            assert replayed.is_error
            assert replayed.structured_content["result"]["error"]["error_code"] == "CONFIRMATION_EXPIRED"
            assert executed == [arguments["text"]]

    asyncio.run(run())
    assert isolated == []
