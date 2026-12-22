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
from apple_messages_mcp.models import ConversationRecord
from apple_messages_mcp.permissions import MANAGE_ACTIONS, READ_ACTIONS, SAFETY_ENV_VAR

UNLISTED_READ_ONLY_TOOLS = {
    "messages_permission_guide",
    "messages_recheck_permissions",
    "messages_list_prompts",
    "messages_get_prompt",
    "search_tools",
    "get_tool_info",
}
SEND_METHODS = {"send_message", "send_to_group", "send_attachment", "mark_read"}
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
            if name == "get_conversation":
                return ConversationRecord(chat_id="chat-1", display_name="+15550000000", participants=[], unread_count=1, messages=[])
            if name == "ensure_installed":
                return None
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
    monkeypatch.setattr(tools, "_mark_read_bridge", lambda: bridge)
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
    assert set(outcomes) == MANAGE_ACTIONS == {
        "messages_send_message",
        "messages_reply_in_conversation",
        "messages_send_attachment",
        "messages_mark_conversation_read",
    }
    assert bridge.calls == []
    for name, text in outcomes.items():
        assert "WRITE_BLOCKED" in text and SAFETY_ENV_VAR in text, f"{name}: {text[:300]}"


@pytest.mark.parametrize("mode", ["safe_manage", "full_access"])
def test_safe_manage_and_full_access_both_send(monkeypatch, mode) -> None:
    _configure(monkeypatch, mode)
    bridge, _ = _sweep(monkeypatch)
    assert set(bridge.sends()) == {"send_message", "send_attachment", "mark_read"}
    assert bridge.sends().count("send_message") == 2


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

    monkeypatch.setattr(MessagesAutomationBridge, "_outgoing_transfers", reach_messages)
    return {"files": files_root, "messages": messages_root, "private": private, "reached": reached}


def test_attachments_are_disabled_by_default_even_when_files_roots_are_set(monkeypatch, folders) -> None:
    _configure(monkeypatch, "full_access", APPLE_FILES_MCP_ALLOWED_ROOTS=str(folders["files"]))

    shared = tools.messages_send_attachment("+15550000000", str(folders["files"] / "shared.txt"))
    private = tools.messages_send_attachment("+15550000000", str(folders["private"] / "secret.txt"))

    assert shared.ok is False and shared.error.error_code == "PATH_NOT_ALLOWED"
    assert "APPLE_MESSAGES_MCP_ALLOWED_ROOTS" in shared.error.message
    assert private.ok is False and private.error.error_code == "PATH_NOT_ALLOWED"
    assert folders["reached"] == []


def test_messages_roots_opt_in_allows_only_configured_messages_folders(monkeypatch, folders) -> None:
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


def test_blank_messages_roots_keep_attachments_disabled(monkeypatch, folders) -> None:
    # Claude Desktop bundles pass "" when the setting is left empty.
    _configure(monkeypatch, "full_access", APPLE_FILES_MCP_ALLOWED_ROOTS=str(folders["files"]), APPLE_MESSAGES_MCP_ALLOWED_ROOTS="")
    refused = tools.messages_send_attachment("+15550000000", str(folders["files"] / "shared.txt"))
    assert refused.ok is False and refused.error.error_code == "PATH_NOT_ALLOWED"
    assert load_settings().allowed_roots == ()
    assert folders["reached"] == []


ESCAPES = {
    "outside": lambda files, private: str(private / "secret.txt"),
    "dotdot": lambda files, private: f"{files}/../private/secret.txt",
    "file-symlink": lambda files, private: str(files / "link.txt"),
    "directory-symlink": lambda files, private: str(files / "dir-link" / "secret.txt"),
    "root-itself": lambda files, private: str(files),
}


@pytest.mark.parametrize("escape", sorted(ESCAPES))
def test_attachment_escapes_through_the_tool_are_refused(monkeypatch, folders, escape) -> None:
    _configure(monkeypatch, "full_access", APPLE_MESSAGES_MCP_ALLOWED_ROOTS=str(folders["files"]))

    result = tools.messages_send_attachment("+15550000000", ESCAPES[escape](folders["files"], folders["private"]))

    assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
    assert folders["reached"] == []


@pytest.mark.parametrize("value", ["1", "true"], ids=["env-block", "claude-desktop-switch"])
def test_required_confirmation_without_forms_blocks_messages_sends(monkeypatch, value):
    _configure(monkeypatch, "full_access", APPLE_MESSAGES_MCP_CONFIRM_SENDS=value)
    bridge, outcomes = _sweep(monkeypatch)

    assert not bridge.sends()
    for action in MANAGE_ACTIONS:
        error = json.loads(outcomes[action])["result"]["error"]
        assert error["error_code"] == "CONFIRMATION_UNAVAILABLE"
        assert "APPLE_MESSAGES_MCP_CONFIRM_SENDS" in error["message"]
        assert 'turn off "Ask before sending messages"' in error["suggestion"]


def test_attachment_tool_refuses_fifo_and_relative_paths(monkeypatch, folders) -> None:
    import os

    _configure(monkeypatch, "full_access", APPLE_MESSAGES_MCP_ALLOWED_ROOTS=str(folders["files"]))
    fifo = folders["files"] / "named-pipe"
    os.mkfifo(fifo)
    monkeypatch.chdir(folders["files"])

    fifo_result = tools.messages_send_attachment("+15550000000", str(fifo))
    rel_result = tools.messages_send_attachment("+15550000000", "shared.txt")

    assert fifo_result.ok is False and fifo_result.error.error_code == "FILE_NOT_FOUND"
    assert rel_result.ok is False and rel_result.error.error_code == "INVALID_INPUT"
    assert folders["reached"] == []


def test_attachment_tool_stages_privately_and_fails_closed_while_text_send_works(monkeypatch, tmp_path) -> None:
    import stat

    home = tmp_path / "home"
    allowed = (tmp_path / "allowed").resolve()
    allowed.mkdir()
    sample = allowed / "note.txt"
    sample.write_text("verified-content")

    sent_scripts: list[str] = []

    def fake_run(command, **kwargs):
        script = command[-1]
        if "every file transfer" in script:
            output = f"t-1\t{sample.name}\tfinished\n" if sent_scripts else ""
            return subprocess.CompletedProcess(command, 0, output, "")
        sent_scripts.append(script)
        return subprocess.CompletedProcess(command, 0, "iMessage", "")

    monkeypatch.setattr(subprocess, "run", fake_run)

    # Normal text message works with no attachment roots configured.
    _configure(monkeypatch, "full_access")
    text_result = tools.messages_send_message("+15550000000", "hello")
    assert text_result.ok is True and text_result.sent is True
    assert len(sent_scripts) == 1

    # Missing staging directory fails closed when opted in.
    sent_scripts.clear()
    _configure(monkeypatch, "full_access", APPLE_MESSAGES_MCP_ALLOWED_ROOTS=str(allowed))
    stage_fail = tools.messages_send_attachment("+15550000000", str(sample))
    assert stage_fail.ok is False and stage_fail.error.error_code == "STAGING_FAILED"
    assert sent_scripts == []

    # With private staging available, verified bytes are staged privately and sent.
    (home / "Library" / "Messages" / "Attachments").mkdir(parents=True)
    ok_result = tools.messages_send_attachment("+15550000000", str(sample))
    assert ok_result.ok is True and ok_result.sent is True
    assert len(sent_scripts) == 1
    staged_path = Path(next(line.split('"')[1] for line in sent_scripts[0].splitlines() if "send POSIX file" in line))
    assert staged_path != sample
    assert staged_path.read_text() == "verified-content"
    assert stat.S_IMODE(staged_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(staged_path.stat().st_mode) == 0o600
