"""Security boundaries of the Notes server, proven against its real tool registration.

The Notes bridge is replaced by a recorder before any tool runs, and
``subprocess`` is replaced by a refusing stub, so osascript and Notes cannot be
reached. A blocked write is proven by the bridge write method never being called.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from typing import Any

import pytest
from mcp import Client

from apple_notes_mcp import tools
from apple_notes_mcp.config import load_settings
from apple_notes_mcp.models import FolderInfo, NoteDetail
from apple_notes_mcp.notes_bridge import AppleNotesBridge
from apple_notes_mcp.permissions import MANAGE_ACTIONS, READ_ACTIONS, SAFETY_ENV_VAR

UNLISTED_READ_ONLY_TOOLS = {
    "notes_permission_guide",
    "notes_recheck_permissions",
    "notes_list_prompts",
    "notes_get_prompt",
    "search_tools",
    "get_tool_info",
}
WRITE_METHODS = {"create_note", "update_note", "append_to_note", "delete_note", "move_note", "create_folder", "rename_folder", "delete_folder"}
ARGUMENTS: dict[str, Any] = {"title": "T", "folder_id": "work", "note_id": "work", "folder_name": "Work", "account_name": "iCloud"}
EXTRA_ARGUMENTS: dict[str, dict[str, Any]] = {"notes_append_to_note": {"body_text": "appended"}}

# note_id -> (account, folder_id, folder_name). "blank" is a note whose folder
# Notes did not report; the bridge normalizes that to "" (see notes_bridge._normalize_summary).
NOTES = {
    "work": ("iCloud", "work", "Work"),
    "private": ("iCloud", "private", "Private"),
    "blank": ("iCloud", "", ""),
    "gmail-work": ("Gmail", "gmail-work", "Work"),
}
FOLDERS = [
    FolderInfo(folder_id="work", name="Work", account_id="icloud", account_name="iCloud"),
    FolderInfo(folder_id="private", name="Private", account_id="icloud", account_name="iCloud"),
    FolderInfo(folder_id="gmail-work", name="Work", account_id="gmail", account_name="Gmail"),
]


class BridgeReached(AssertionError):
    pass


def _note(note_id: str) -> NoteDetail:
    account, folder_id, folder_name = NOTES[note_id]
    return NoteDetail(
        note_id=note_id,
        title="Title",
        account_id=account.lower(),
        account_name=account,
        folder_id=folder_id,
        folder_name=folder_name,
        body_html="<div>Title</div>",
    )


class RecordingBridge:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            if name == "list_folders":
                return list(FOLDERS)
            if name == "get_note":
                return _note(args[0] if args else kwargs["note_id"])
            if name in {"list_notes", "search_notes", "list_accounts"}:
                return []
            raise BridgeReached(f"Notes bridge write reached: {name}")

        return method

    def writes(self) -> list[str]:
        return [name for name in self.calls if name in WRITE_METHODS]


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a test reached a real process: {args!r}")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    for name in ("APPLE_NOTES_MCP_ALLOWED_ACCOUNTS", "APPLE_NOTES_MCP_ALLOWED_FOLDERS"):
        monkeypatch.delenv(name, raising=False)
    load_settings.cache_clear()
    bridge = RecordingBridge()
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    yield bridge
    load_settings.cache_clear()


def _configure(monkeypatch, mode: str, **env: str) -> None:
    monkeypatch.setenv("APPLE_NOTES_MCP_SAFETY_MODE", mode)
    for name, value in env.items():
        monkeypatch.setenv(f"APPLE_NOTES_MCP_{name}", value)
    load_settings.cache_clear()


def _arguments(tool) -> dict[str, Any]:
    schema = tool.input_schema
    arguments: dict[str, Any] = {}
    for name in schema.get("required", []):
        spec = schema["properties"][name]
        kinds = {option.get("type") for option in spec.get("anyOf", [spec])}
        arguments[name] = ARGUMENTS.get(name, ["x"] if "array" in kinds else 1 if "integer" in kinds else "x")
    arguments.update(EXTRA_ARGUMENTS.get(tool.name, {}))
    return arguments


def _mutating(tool) -> bool:
    return tool.annotations is None or tool.annotations.read_only_hint is not True


def _sweep() -> dict[str, str]:
    outcomes: dict[str, str] = {}

    async def run() -> None:
        async with Client(tools.mcp) as client:
            for tool in (await client.list_tools()).tools:
                if _mutating(tool):
                    result = await client.call_tool(tool.name, _arguments(tool))
                    outcomes[tool.name] = json.dumps(result.structured_content, default=str)

    asyncio.run(run())
    return outcomes


def test_every_registered_tool_is_classified() -> None:
    registered = {tool.name: tool for tool in asyncio.run(tools.mcp.list_tools())}
    for name, tool in registered.items():
        if _mutating(tool):
            assert name in MANAGE_ACTIONS, f"{name} writes but is not gated by apple_notes_mcp.permissions"
        else:
            assert name in READ_ACTIONS | UNLISTED_READ_ONLY_TOOLS, f"{name} is registered but not classified"
    assert set(registered) >= MANAGE_ACTIONS | READ_ACTIONS


def test_safe_readonly_reaches_no_notes_write(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "safe_readonly")
    outcomes = _sweep()
    assert set(outcomes) == MANAGE_ACTIONS
    assert isolated.writes() == []
    for name, text in outcomes.items():
        assert "WRITE_BLOCKED" in text and SAFETY_ENV_VAR in text, f"{name}: {text[:300]}"


@pytest.mark.parametrize("mode", ["safe_manage", "full_access"])
def test_manage_modes_reach_every_write_including_delete(monkeypatch, isolated, mode) -> None:
    # Control for the sweep above, and the documented "full_access: same as safe_manage".
    _configure(monkeypatch, mode)
    _sweep()
    assert set(isolated.writes()) == WRITE_METHODS


# Each write a note or folder outside the allowlist could reach, including a note
# whose folder Notes did not report ("blank"): None never reaches the check here,
# because the bridge normalizes missing metadata to "" and "" is not allowed.
BLOCKED_WRITES = {
    "create-in-other-folder": lambda: tools.notes_create_note("T", "private"),
    "create-in-other-account": lambda: tools.notes_create_note("T", "gmail-work"),
    "update-other-folder": lambda: tools.notes_update_note("private", title="New"),
    "update-unreported-folder": lambda: tools.notes_update_note("blank", title="New"),
    "append-other-folder": lambda: tools.notes_append_to_note("private", body_text="x"),
    "append-unreported-folder": lambda: tools.notes_append_to_note("blank", body_text="x"),
    "append-other-account": lambda: tools.notes_append_to_note("gmail-work", body_text="x"),
    "delete-other-folder": lambda: tools.notes_delete_note("private"),
    "delete-unreported-folder": lambda: tools.notes_delete_note("blank"),
    "move-out-of-scope": lambda: tools.notes_move_note("work", "private"),
    "move-into-scope": lambda: tools.notes_move_note("private", "work"),
    "move-to-other-account": lambda: tools.notes_move_note("work", "gmail-work"),
    "create-folder-other-name": lambda: tools.notes_create_folder("Secrets", "iCloud"),
    "create-folder-other-account": lambda: tools.notes_create_folder("Work", "Gmail"),
    "create-folder-under-other-parent": lambda: tools.notes_create_folder("Work", "iCloud", parent_folder_id="private"),
    "rename-other-folder": lambda: tools.notes_rename_folder("private", "Work"),
    "rename-folder-out-of-scope": lambda: tools.notes_rename_folder("work", "Elsewhere"),
    "delete-other-folder-entirely": lambda: tools.notes_delete_folder("private"),
}


@pytest.mark.parametrize("case", sorted(BLOCKED_WRITES))
def test_notes_allowlists_block_writes_before_the_bridge(monkeypatch, isolated, case) -> None:
    _configure(monkeypatch, "full_access", ALLOWED_ACCOUNTS="iCloud", ALLOWED_FOLDERS="Work")

    result = BLOCKED_WRITES[case]()

    assert result.ok is False
    assert result.error.error_code in {"FOLDER_BLOCKED", "ACCOUNT_BLOCKED"}, result.error
    assert isolated.writes() == []


def test_notes_allowlists_still_allow_the_listed_folder(monkeypatch, isolated) -> None:
    _configure(monkeypatch, "safe_manage", ALLOWED_ACCOUNTS="iCloud", ALLOWED_FOLDERS="Work")
    with pytest.raises(BridgeReached):
        tools.notes_append_to_note("work", body_text="x")
    assert isolated.writes() == ["append_to_note"]


@pytest.mark.parametrize("note_id", ["private", "blank", "gmail-work"])
def test_notes_allowlists_hide_out_of_scope_reads(monkeypatch, isolated, note_id) -> None:
    _configure(monkeypatch, "safe_manage", ALLOWED_ACCOUNTS="iCloud", ALLOWED_FOLDERS="Work")
    for result in (tools.notes_get_note(note_id), tools.notes_list_attachments(note_id)):
        assert result.ok is False and result.error.error_code in {"FOLDER_BLOCKED", "ACCOUNT_BLOCKED"}


def test_missing_folder_metadata_is_normalized_to_blank_not_none(tmp_path) -> None:
    # The allowlist check lets None through; this is why notes never carry None.
    bridge = AppleNotesBridge(tmp_path)
    summary = bridge._normalize_summary({"note_id": "n1", "title": "T", "folder_id": "", "account_name": None, "folder_name": None})
    assert summary.folder_name == "" and summary.account_name == ""
