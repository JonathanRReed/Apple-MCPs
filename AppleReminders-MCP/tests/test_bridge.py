import json
import subprocess
import time
from pathlib import Path

import pytest

from apple_reminders_mcp import reminders_bridge
from apple_reminders_mcp.reminders_bridge import RemindersBridge, RemindersBridgeError


@pytest.mark.parametrize("deleted", [True, False])
def test_delete_list_maps_swift_object_id(monkeypatch, deleted) -> None:
    bridge = RemindersBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        assert command == "delete-reminder-list"
        assert args == ("list-qa",)
        return {"deleted": deleted, "object_id": "list-qa"}

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    result = bridge.delete_list("list-qa")
    assert result.ok is True
    assert result.list_id == "list-qa"
    assert result.deleted is deleted


def test_list_lists_normalizes_payload(monkeypatch) -> None:
    bridge = RemindersBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        assert command == "list-reminder-lists"
        return {
            "items": [
                {
                    "list_id": "list-1",
                    "title": "Chores",
                    "source_title": "iCloud",
                    "allows_content_modifications": True,
                    "color_hex": "#D9A69F",
                }
            ]
        }

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    lists = bridge.list_lists()

    assert len(lists) == 1
    assert lists[0].title == "Chores"


def test_create_reminder_rejects_subtask_parent(monkeypatch) -> None:
    bridge = RemindersBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))

    try:
        bridge.create_reminder(title="Child", list_id="list-1", parent_reminder_id="x-apple-reminder://parent")
    except RemindersBridgeError as exc:
        assert exc.error_code == "SUBTASKS_UNSUPPORTED"
    else:
        raise AssertionError("Expected RemindersBridgeError")



def test_execution_uses_the_path_returned_by_ensure(monkeypatch, tmp_path):
    bridge = RemindersBridge(tmp_path / "source.swift", tmp_path / "helper")
    selected = tmp_path / "chosen-version"

    def ensure():
        bridge.helper_binary = tmp_path / "other-version"
        return selected

    def run_helper(command, *, timeout):
        assert command[0] == str(selected)
        return subprocess.CompletedProcess(command, 0, '{"ok":true}', "")

    monkeypatch.setattr(bridge, "_ensure_helper", ensure)
    monkeypatch.setattr(reminders_bridge, "run_helper", run_helper)
    assert bridge._run_helper("test") == {"ok": True}


@pytest.mark.parametrize("write", [False, True])
def test_reminders_helper_reports_timeout(monkeypatch, tmp_path, write):
    bridge = RemindersBridge(tmp_path / "source.swift", tmp_path)
    monkeypatch.setattr(bridge, "_ensure_helper", lambda: tmp_path / "helper")

    def run_helper(command, *, timeout):
        assert timeout > 60
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(reminders_bridge, "run_helper", run_helper)
    with pytest.raises(RemindersBridgeError) as failure:
        if write:
            bridge.set_completed("reminder-id", True)
        else:
            bridge.list_lists()

    assert failure.value.error_code == "HELPER_TIMEOUT"
    assert ("outcome is unknown" in failure.value.message) is write
    if write:
        assert "List or fetch" in failure.value.suggestion
        assert "before retrying" in failure.value.suggestion


@pytest.fixture
def chicago_timezone(monkeypatch):
    try:
        with monkeypatch.context() as context:
            context.setenv("TZ", "America/Chicago")
            time.tzset()
            yield
    finally:
        time.tzset()


@pytest.mark.parametrize(
    ("given", "sent"),
    [
        ("2026-12-23T17:00:00", "2026-12-23T17:00:00-06:00"),
        ("2026-07-23T17:00:00", "2026-07-23T17:00:00-05:00"),
        ("2026-07-23 17:00", "2026-07-23T17:00:00-05:00"),
        ("2026-12-23T17:00:00Z", "2026-12-23T17:00:00Z"),
        ("2026-12-23T17:00:00+01:00", "2026-12-23T17:00:00+01:00"),
        ("2026-12-23", "2026-12-23"),
        ("tomorrow", "tomorrow"),
        (None, None),
    ],
)
def test_dates_without_an_offset_use_the_local_offset_on_that_date(monkeypatch, chicago_timezone, given, sent) -> None:
    bridge = RemindersBridge(Path("/tmp/source.swift"), Path("/tmp/helper"))
    requests: list[dict[str, object]] = []

    def fake_run_helper(command: str, *args: str) -> dict[str, object]:
        requests.append(json.loads(args[-1]))
        return {"items": [], "reminder_id": "r1", "title": "Water plants", "list_id": "list-1", "list_name": "Home"}

    monkeypatch.setattr(bridge, "_run_helper", fake_run_helper)
    bridge.create_reminder(title="Water plants", list_id="list-1", due_date=given, remind_at=given)
    bridge.update_reminder("r1", due_date=given, remind_at=given)
    bridge.list_reminders(due_after=given, due_before=given)

    created, updated, listed = requests
    assert (created["due_date"], created["remind_at"]) == (sent, sent)
    assert (updated.get("due_date"), updated.get("remind_at")) == (sent, sent)
    assert (listed["due_after"], listed["due_before"]) == (sent, sent)
