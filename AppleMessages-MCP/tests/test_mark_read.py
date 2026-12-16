"""messages_mark_conversation_read runs one named Shortcut and checks chat.db, with no real process or database."""

from __future__ import annotations

import subprocess

import pytest

from apple_messages_mcp import tools
from apple_messages_mcp.config import load_settings
from apple_messages_mcp.mark_read_bridge import MarkReadBridge
from apple_messages_mcp.models import ConversationRecord, ParticipantRecord


class FakeDB:
    def __init__(self, counts: list[int], display_name: str | None = "+15551234567") -> None:
        self.counts = counts
        self.display_name = display_name
        self.reads = 0

    def get_conversation(self, chat_id: str, limit: int = 50, offset: int = 0) -> ConversationRecord:
        count = self.counts[min(self.reads, len(self.counts) - 1)]
        self.reads += 1
        return ConversationRecord(
            chat_id=chat_id,
            guid=chat_id,
            display_name=self.display_name,
            service_name="iMessage",
            participants=[ParticipantRecord(handle_id="+15551234567", address="+15551234567")],
            unread_count=count,
            messages=[],
        )


class FakeShortcuts:
    """Records shortcuts CLI calls in place of subprocess.run."""

    def __init__(self, listing: str = "Other\nMark Messages Conversation Read\n", run_code: int = 0, hang: bool = False) -> None:
        self.listing = listing
        self.run_code = run_code
        self.hang = hang
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, args, *, input=None, timeout=None, **kwargs):
        self.calls.append((list(args), input))
        if args[1] == "list":
            return subprocess.CompletedProcess(args, 0, self.listing, "")
        if self.hang:
            raise subprocess.TimeoutExpired(args, timeout)
        return subprocess.CompletedProcess(args, self.run_code, "", "Messages could not find that conversation" if self.run_code else "")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a test reached a real process: {args!r}")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(tools.time, "sleep", lambda _seconds: None)
    monkeypatch.setenv("APPLE_MESSAGES_MCP_SAFETY_MODE", "safe_manage")
    monkeypatch.delenv("APPLE_MESSAGES_MCP_MARK_READ_SHORTCUT", raising=False)
    monkeypatch.delenv("APPLE_MESSAGES_MCP_CONFIRM_SENDS", raising=False)
    load_settings.cache_clear()
    yield
    load_settings.cache_clear()


def _wire(monkeypatch, db: FakeDB, shortcuts: FakeShortcuts) -> None:
    monkeypatch.setattr(tools, "_db_bridge", lambda: db)
    monkeypatch.setattr(subprocess, "run", shortcuts)


def test_runs_named_shortcut_with_conversation_on_stdin(monkeypatch) -> None:
    db, shortcuts = FakeDB([2, 0]), FakeShortcuts()
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1", conversation_name="Alice")

    assert result.ok is True
    assert (result.unread_before, result.unread_after, result.marked_read, result.shortcut_ran) == (2, 0, True, True)
    assert shortcuts.calls == [
        (["shortcuts", "list"], None),
        (["shortcuts", "run", "--", "Mark Messages Conversation Read"], "Alice"),
    ]


def test_defaults_to_chat_name_and_honors_configured_shortcut(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_MESSAGES_MCP_MARK_READ_SHORTCUT", "-My Mark Read")
    load_settings.cache_clear()
    db, shortcuts = FakeDB([1, 0]), FakeShortcuts(listing="-My Mark Read\n")
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1")

    assert result.marked_read is True
    assert shortcuts.calls[-1] == (["shortcuts", "run", "--", "-My Mark Read"], "+15551234567")


def test_already_read_runs_nothing(monkeypatch) -> None:
    db, shortcuts = FakeDB([0]), FakeShortcuts()
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1")

    assert (result.marked_read, result.shortcut_ran) == (True, False)
    assert shortcuts.calls == []


def test_polls_until_chat_db_catches_up(monkeypatch) -> None:
    db, shortcuts = FakeDB([3, 3, 1, 0]), FakeShortcuts()
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1")

    assert result.marked_read is True
    assert db.reads == 4


def test_reports_unread_left_after_polling(monkeypatch) -> None:
    db, shortcuts = FakeDB([3]), FakeShortcuts()
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1")

    assert (result.marked_read, result.unread_after) == (False, 3)
    assert "conversation_name" in result.note
    assert db.reads == 1 + tools._MARK_READ_CHECKS


def test_missing_shortcut_is_reported_without_running(monkeypatch) -> None:
    db, shortcuts = FakeDB([1]), FakeShortcuts(listing="Mark Messages Conversation Read Copy\n")
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1")

    assert result.error.error_code == "SHORTCUT_MISSING"
    assert "APPLE_MESSAGES_MCP_MARK_READ_SHORTCUT" in result.error.suggestion
    assert [args[1] for args, _ in shortcuts.calls] == ["list"]


@pytest.mark.parametrize(
    ("shortcuts", "code"),
    [(FakeShortcuts(run_code=1), "SHORTCUT_FAILED"), (FakeShortcuts(hang=True), "SHORTCUT_TIMEOUT")],
)
def test_shortcut_failures_map_to_errors(monkeypatch, shortcuts, code) -> None:
    _wire(monkeypatch, FakeDB([1]), shortcuts)

    result = tools.messages_mark_conversation_read("chat-1")

    assert result.error.error_code == code


def test_missing_cli_is_reported(monkeypatch) -> None:
    def no_cli(*args, **kwargs):
        raise FileNotFoundError("shortcuts")

    monkeypatch.setattr(tools, "_db_bridge", lambda: FakeDB([1]))
    monkeypatch.setattr(subprocess, "run", no_cli)

    assert tools.messages_mark_conversation_read("chat-1").error.error_code == "SHORTCUTS_CLI_NOT_FOUND"


def test_safe_readonly_blocks_before_reading_or_running(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_MESSAGES_MCP_SAFETY_MODE", "safe_readonly")
    load_settings.cache_clear()
    db, shortcuts = FakeDB([1]), FakeShortcuts()
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1")

    assert result.error.error_code == "WRITE_BLOCKED"
    assert db.reads == 0 and shortcuts.calls == []


def test_blank_name_is_rejected(monkeypatch) -> None:
    db, shortcuts = FakeDB([1], display_name=None), FakeShortcuts()
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1", conversation_name="  ")

    assert result.error.error_code == "INVALID_INPUT"
    assert shortcuts.calls == []


def test_bridge_matches_whole_shortcut_names_only(monkeypatch) -> None:
    shortcuts = FakeShortcuts(listing="  Mark Messages Conversation Read  \n")
    monkeypatch.setattr(subprocess, "run", shortcuts)

    MarkReadBridge("Mark Messages Conversation Read").ensure_installed()


@pytest.mark.parametrize("name", ["Alice\nBob", "Alice‮boB", "x" * 201])
def test_names_that_cannot_be_shown_safely_are_rejected(monkeypatch, name) -> None:
    db, shortcuts = FakeDB([1]), FakeShortcuts()
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1", conversation_name=name)

    assert result.error.error_code == "INVALID_INPUT"
    assert shortcuts.calls == []


def test_confirmation_without_a_form_runs_nothing(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_MESSAGES_MCP_CONFIRM_SENDS", "1")
    load_settings.cache_clear()
    db, shortcuts = FakeDB([1]), FakeShortcuts()
    _wire(monkeypatch, db, shortcuts)

    result = tools.messages_mark_conversation_read("chat-1")

    assert result.error.error_code == "CONFIRMATION_UNAVAILABLE"
    assert shortcuts.calls == []
