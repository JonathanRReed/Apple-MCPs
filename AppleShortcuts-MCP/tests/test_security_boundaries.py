"""Security boundaries of the Shortcuts server, proven against its real tool registration.

The ``shortcuts`` CLI is never run: the mode sweep replaces the bridge with a
recorder, and the folder tests use the real bridge with its CLI runner and
shortcut lookup replaced by recorders. ``subprocess`` is a refusing stub throughout.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from apple_shortcuts_mcp import tools
from apple_shortcuts_mcp.config import load_settings
from apple_shortcuts_mcp.models import ShortcutInfo
from apple_shortcuts_mcp.permissions import MANAGE_ACTIONS, READ_ACTIONS, SAFETY_ENV_VAR
from apple_shortcuts_mcp.shortcuts_bridge import ShortcutsBridge

UNLISTED_READ_ONLY_TOOLS = {"shortcuts_permission_guide", "shortcuts_refresh_state", "shortcuts_list_prompts", "shortcuts_get_prompt", "search_tools", "get_tool_info"}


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
            raise BridgeReached(f"Shortcuts bridge reached: {name}")

        return method


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a test reached a real process: {args!r}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS", "APPLE_FILES_MCP_ALLOWED_ROOTS"):
        monkeypatch.delenv(name, raising=False)
    load_settings.cache_clear()
    yield
    load_settings.cache_clear()


# Opens the Shortcuts app in every mode and changes nothing in it.
OPENS_APP_TOOLS = {"shortcuts_view_shortcut"}


def _configure(monkeypatch, mode: str, **env: str) -> None:
    monkeypatch.setenv("APPLE_SHORTCUTS_MCP_SAFETY_MODE", mode)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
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
                    arguments = {name: "Any Shortcut" for name in tool.input_schema.get("required", [])}
                    result = await client.call_tool(tool.name, arguments)
                    outcomes[tool.name] = json.dumps(result.structured_content, default=str)

    asyncio.run(run())
    return bridge, outcomes


def test_every_registered_tool_is_classified() -> None:
    registered = {tool.name: tool for tool in asyncio.run(tools.mcp.list_tools())}
    for name, tool in registered.items():
        if name in OPENS_APP_TOOLS:
            assert _mutating(tool) and name in READ_ACTIONS
        elif _mutating(tool):
            assert name in MANAGE_ACTIONS, f"{name} runs or writes but is not gated by apple_shortcuts_mcp.permissions"
        else:
            assert name in READ_ACTIONS | UNLISTED_READ_ONLY_TOOLS, f"{name} is registered but not classified"
    assert set(registered) >= MANAGE_ACTIONS | READ_ACTIONS


def test_safe_readonly_runs_nothing(monkeypatch) -> None:
    _configure(monkeypatch, "safe_readonly")
    bridge, outcomes = _sweep(monkeypatch)
    assert set(outcomes) == {"shortcuts_run_shortcut"} | OPENS_APP_TOOLS
    assert bridge.calls == ["view_shortcut"]
    assert "WRITE_BLOCKED" in outcomes["shortcuts_run_shortcut"] and SAFETY_ENV_VAR in outcomes["shortcuts_run_shortcut"]


@pytest.mark.parametrize("mode", ["safe_manage", "full_access"])
def test_safe_manage_runs_any_shortcut(monkeypatch, mode) -> None:
    _configure(monkeypatch, mode)
    bridge, _ = _sweep(monkeypatch)
    assert bridge.calls == ["view_shortcut", "run_shortcut"]


@pytest.fixture
def cli(monkeypatch, tmp_path: Path) -> dict[str, Any]:
    root = (tmp_path / "root").resolve()
    private = (tmp_path / "private").resolve()
    root.mkdir()
    private.mkdir()
    (private / "secret.txt").write_text("private")
    (root / "dir-link").symlink_to(private, target_is_directory=True)
    (root / "dangling-link.txt").symlink_to(private / "not-yet.txt")
    runs: list[list[str]] = []

    def run_cli(self, args, input_data=None):
        runs.append(args)
        raise BridgeReached("the shortcuts CLI would run")

    monkeypatch.setattr(ShortcutsBridge, "_run_cli", run_cli)
    monkeypatch.setattr(ShortcutsBridge, "resolve_shortcut", lambda self, value: ShortcutInfo(name=value, identifier="9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D"))
    return {"root": root, "private": private, "runs": runs}


OUTPUT_ESCAPES = {
    "outside": lambda root, private: str(private / "out.txt"),
    "dotdot": lambda root, private: f"{root}/../private/out.txt",
    "directory-symlink": lambda root, private: str(root / "dir-link" / "out.txt"),
    "dangling-file-symlink": lambda root, private: str(root / "dangling-link.txt"),
    "root-itself": lambda root, private: str(root),
}


@pytest.mark.parametrize("escape", sorted(OUTPUT_ESCAPES))
def test_output_outside_the_allowed_folders_is_refused_before_the_cli(monkeypatch, cli, escape) -> None:
    _configure(monkeypatch, "full_access", APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS=str(cli["root"]))

    result = tools.shortcuts_run_shortcut("Export", output_path=OUTPUT_ESCAPES[escape](cli["root"], cli["private"]))

    assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
    assert cli["runs"] == []
    assert not (cli["private"] / "not-yet.txt").exists()


def test_shortcuts_roots_replace_the_files_roots(monkeypatch, cli) -> None:
    other = cli["root"].parent / "other"
    other.mkdir()
    _configure(monkeypatch, "full_access", APPLE_FILES_MCP_ALLOWED_ROOTS=str(cli["root"]), APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS=str(other))

    refused = tools.shortcuts_run_shortcut("Export", output_path=str(cli["root"] / "out.txt"))
    with pytest.raises(BridgeReached):
        tools.shortcuts_run_shortcut("Export", output_path=str(other / "out.txt"))

    assert refused.ok is False and refused.error.error_code == "PATH_NOT_ALLOWED"
    assert cli["runs"] == [["run", "--output-path", str(other / "out.txt"), "--", "9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D"]]


def test_input_paths_outside_the_allowed_folders_are_refused_before_the_cli(monkeypatch, cli) -> None:
    _configure(monkeypatch, "full_access", APPLE_FILES_MCP_ALLOWED_ROOTS=str(cli["root"]))

    try:
        result = tools.shortcuts_run_shortcut("Share File", input_paths=[str(cli["private"] / "secret.txt")])
    except BridgeReached:
        result = None

    assert cli["runs"] == []
    assert result is not None and result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
