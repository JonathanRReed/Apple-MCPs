"""Security boundaries of the Messages server, proven against its real tool registration.

The mode sweep replaces both Messages bridges with a recorder. The attachment
tests use the real automation bridge built from the environment, but replace
its first step after the folder check with a recorder, and ``subprocess`` and
``sqlite3`` with refusing stubs, so neither Messages nor chat.db can be reached.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from apple_messages_mcp import tools
from apple_messages_mcp.config import load_settings
from apple_messages_mcp.messages_automation_bridge import MessagesAutomationBridge
from apple_messages_mcp.permissions import MANAGE_ACTIONS, READ_ACTIONS, SAFETY_ENV_VAR

UNLISTED_READ_ONLY_TOOLS = {
    "messages_permission_guide",
    "messages_recheck_permissions",
    "messages_list_prompts",
    "messages_get_prompt",
    "search_tools",
    "get_tool_info",
}
SEND_METHODS = {"send_message", "send_to_group", "send_attachment"}
ARGUMENTS: dict[str, Any] = {"recipient": "+15550000000", "text": "hi", "chat_id": "chat-1", "file_path": "/tmp/file.txt"}


class BridgeReached(AssertionError):
    pass


class RecordingBridge:
    """Stands in for both the chat.db and automation bridges; refuses every send."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            if name == "participant_addresses_for_chat":
                return ["+15550000000"]
            if name == "latest_service_for_chat":
                return "iMessage"
            raise BridgeReached(f"Messages bridge reached: {name}")

        return method

    def sends(self) -> list[str]:
        return [name for name in self.calls if name in SEND_METHODS]


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a test reached a real process or database: {args!r}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(sqlite3, "connect", refuse)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("APPLE_MESSAGES_MCP_DB_PATH", str(tmp_path / "missing-chat.db"))
    for name in ("APPLE_MESSAGES_MCP_ALLOWED_ROOTS", "APPLE_FILES_MCP_ALLOWED_ROOTS"):
        monkeypatch.delenv(name, raising=False)
    load_settings.cache_clear()
    yield
    load_settings.cache_clear()


def _configure(monkeypatch, mode: str, **env: str) -> None:
    monkeypatch.setenv("APPLE_MESSAGES_MCP_SAFETY_MODE", mode)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    load_settings.cache_clear()


def _mutating(tool) -> bool:
    return tool.annotations is None or tool.annotations.read_only_hint is not True


def _sweep(monkeypatch) -> tuple[RecordingBridge, dict[str, str]]:
    bridge = RecordingBridge()
    monkeypatch.setattr(tools, "_db_bridge", lambda: bridge)
    monkeypatch.setattr(tools, "_automation_bridge", lambda: bridge)
    outcomes: dict[str, str] = {}

    async def run() -> None:
        async with Client(tools.mcp) as client:
            for tool in (await client.list_tools()).tools:
                if _mutating(tool):
                    arguments = {name: ARGUMENTS.get(name, "x") for name in tool.input_schema.get("required", [])}
                    result = await client.call_tool(tool.name, arguments)
                    outcomes[tool.name] = json.dumps(result.structured_content, default=str)

    asyncio.run(run())
    return bridge, outcomes


def test_every_registered_tool_is_classified() -> None:
    registered = {tool.name: tool for tool in asyncio.run(tools.mcp.list_tools())}
    for name, tool in registered.items():
        if _mutating(tool):
            assert name in MANAGE_ACTIONS, f"{name} sends but is not gated by apple_messages_mcp.permissions"
        else:
            assert name in READ_ACTIONS | UNLISTED_READ_ONLY_TOOLS, f"{name} is registered but not classified"
    assert set(registered) >= MANAGE_ACTIONS | READ_ACTIONS


def test_safe_readonly_sends_nothing(monkeypatch) -> None:
    _configure(monkeypatch, "safe_readonly")
    bridge, outcomes = _sweep(monkeypatch)
    assert set(outcomes) == MANAGE_ACTIONS == {"messages_send_message", "messages_reply_in_conversation", "messages_send_attachment"}
    assert bridge.calls == []
    for name, text in outcomes.items():
        assert "WRITE_BLOCKED" in text and SAFETY_ENV_VAR in text, f"{name}: {text[:300]}"


@pytest.mark.parametrize("mode", ["safe_manage", "full_access"])
def test_safe_manage_and_full_access_both_send(monkeypatch, mode) -> None:
    # Documented: "safe_manage: also send messages, replies, and attachments. full_access: same as safe_manage".
    _configure(monkeypatch, mode)
    bridge, _ = _sweep(monkeypatch)
    assert set(bridge.sends()) == {"send_message", "send_attachment"}
    assert bridge.sends().count("send_message") == 2  # a new message and a one-to-one reply


@pytest.fixture
def folders(tmp_path: Path, monkeypatch) -> dict[str, Any]:
    files_root = (tmp_path / "files-root").resolve()
    messages_root = (tmp_path / "messages-root").resolve()
    private = (tmp_path / "private").resolve()
    for folder in (files_root, messages_root, private):
        folder.mkdir()
    (files_root / "shared.txt").write_text("shared")
    (messages_root / "ok.txt").write_text("ok")
    (private / "secret.txt").write_text("private")
    (files_root / "link.txt").symlink_to(private / "secret.txt")
    (files_root / "dir-link").symlink_to(private, target_is_directory=True)
    reached: list[str] = []

    def reach_messages(self):
        reached.append("outgoing_transfers")
        raise BridgeReached("the attachment passed the folder check and reached Messages")

    # The first thing send_attachment does after the folder check is ask Messages
    # about its transfers; stopping there proves the check passed without sending.
    monkeypatch.setattr(MessagesAutomationBridge, "_outgoing_transfers", reach_messages)
    return {"files": files_root, "messages": messages_root, "private": private, "reached": reached}


def test_attachment_roots_fall_back_to_the_files_roots(monkeypatch, folders) -> None:
    _configure(monkeypatch, "full_access", APPLE_FILES_MCP_ALLOWED_ROOTS=str(folders["files"]))

    with pytest.raises(BridgeReached):
        tools.messages_send_attachment("+15550000000", str(folders["files"] / "shared.txt"))
    refused = tools.messages_send_attachment("+15550000000", str(folders["private"] / "secret.txt"))

    assert refused.ok is False and refused.error.error_code == "PATH_NOT_ALLOWED"
    assert folders["reached"] == ["outgoing_transfers"]


def test_messages_roots_replace_the_files_roots(monkeypatch, folders) -> None:
    _configure(
        monkeypatch,
        "full_access",
        APPLE_FILES_MCP_ALLOWED_ROOTS=str(folders["files"]),
        APPLE_MESSAGES_MCP_ALLOWED_ROOTS=str(folders["messages"]),
    )

    refused = tools.messages_send_attachment("+15550000000", str(folders["files"] / "shared.txt"))
    with pytest.raises(BridgeReached):
        tools.messages_send_attachment("+15550000000", str(folders["messages"] / "ok.txt"))

    assert refused.ok is False and refused.error.error_code == "PATH_NOT_ALLOWED"
    assert folders["reached"] == ["outgoing_transfers"]


def test_blank_messages_roots_fall_back_like_unset(monkeypatch, folders) -> None:
    # Claude Desktop bundles pass "" when the setting is left empty.
    _configure(monkeypatch, "full_access", APPLE_FILES_MCP_ALLOWED_ROOTS=str(folders["files"]), APPLE_MESSAGES_MCP_ALLOWED_ROOTS="")
    refused = tools.messages_send_attachment("+15550000000", str(folders["private"] / "secret.txt"))
    assert refused.ok is False and refused.error.error_code == "PATH_NOT_ALLOWED"
    assert load_settings().allowed_roots == (folders["files"],)


ESCAPES = {
    "outside": lambda files, private: str(private / "secret.txt"),
    "dotdot": lambda files, private: f"{files}/../private/secret.txt",
    "file-symlink": lambda files, private: str(files / "link.txt"),
    "directory-symlink": lambda files, private: str(files / "dir-link" / "secret.txt"),
    "root-itself": lambda files, private: str(files),
}


@pytest.mark.parametrize("escape", sorted(ESCAPES))
def test_attachment_escapes_through_the_tool_are_refused(monkeypatch, folders, escape) -> None:
    _configure(monkeypatch, "full_access", APPLE_FILES_MCP_ALLOWED_ROOTS=str(folders["files"]))

    result = tools.messages_send_attachment("+15550000000", ESCAPES[escape](folders["files"], folders["private"]))

    assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
    assert folders["reached"] == []


def test_required_confirmation_without_forms_blocks_messages_sends(monkeypatch):
    _configure(monkeypatch, "full_access", APPLE_MESSAGES_MCP_CONFIRM_SENDS="1")
    bridge, outcomes = _sweep(monkeypatch)

    assert not bridge.sends()
    for action in MANAGE_ACTIONS:
        error = json.loads(outcomes[action])["result"]["error"]
        assert error["error_code"] == "CONFIRMATION_UNAVAILABLE"
        assert "APPLE_MESSAGES_MCP_CONFIRM_SENDS" in error["message"]
