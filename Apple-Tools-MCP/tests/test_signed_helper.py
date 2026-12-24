"""Calendar, Reminders and Contacts with the signed helper on and off.

Both helpers are fakes over one shared file of items. The fake signed helper reads the file
once at its start, so it keeps an old cache on purpose: an old answer after a write would show.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from apple_calendar_mcp import calendar_bridge
from apple_calendar_mcp import tools as calendar_tools
from apple_calendar_mcp.calendar_bridge import CalendarBridge, CalendarBridgeError
from apple_contacts_mcp import contacts_bridge
from apple_contacts_mcp import tools as contacts_tools
from apple_contacts_mcp.contacts_bridge import AppleContactsBridge
from apple_mcp_common import signed_helper
from apple_reminders_mcp import reminders_bridge
from apple_reminders_mcp import tools as reminders_tools
from apple_reminders_mcp.reminders_bridge import RemindersBridge, RemindersBridgeError

ANSWERS = '''#!{python}
import json, os, sys
from pathlib import Path
folder = Path({folder!r})
STATUS = {{"ok": True, "status": "authorized", "accessible": True, "can_read_events": True, "can_write_events": True, "tcc_client": "Built-in"}}

def answer(command, args, title):
    event = {{"event_id": "e1", "title": title, "calendar_id": "c1", "calendar_name": "Home", "start": "2026-01-01T10:00:00Z", "end": "2026-01-01T11:00:00Z", "all_day": False}}
    reminder = {{"reminder_id": "r1", "title": title, "list_id": "l1", "list_name": "Home", "completed": False}}
    contact = {{"contact_id": "p1", "name": title, "phones": [{{"label": "", "value": "+15550000000"}}], "emails": []}}
    calendar = {{"calendar_id": "c1", "title": "Home", "allows_content_modifications": True}}
    if command.endswith("-reminder-list"):
        return {{"list_id": "l1", "title": title, "created": True, "deleted": True, "object_id": "l1"}}
    if command.startswith("delete"):
        return {{"deleted": True, "object_id": args[0]}}
    if command.endswith("_contact") and command != "get_contact":
        return {{"contact_id": "p1", "name": title, "created": True, "updated": True}}
    return {{
        "calendar-access-status": STATUS, "reminders-access-status": STATUS, "permission_check": STATUS,
        "list-calendar-calendars": {{"items": [calendar]}},
        "list-calendar-events": {{"items": [event]}},
        "get-calendar-events": {{"items": [{{"event_id": "e1", "found": True, "event": event}}]}},
        "list-reminder-lists": {{"items": [{{"list_id": "l1", "title": title, "allows_content_modifications": True}}]}},
        "list-reminders": {{"items": [reminder]}},
        "list_contacts": {{"items": [contact], "total": 1}},
        "search_contacts": {{"items": [contact]}},
        "lookup_handles": {{"items": [contact]}},
        "get_contact": {{"found": True, "contact": contact}},
    }}.get(command) or (event if "event" in command else reminder)
'''
BUILT_IN = ANSWERS + '''
command, *args = sys.argv[1:]
if command.startswith(("create", "update", "delete", "set-")):
    (folder / "title").write_text("new")
print(json.dumps(answer(command, args, (folder / "title").read_text())))
'''
SIGNED = ANSWERS + '''
old_cache = (folder / "title").read_text()
access = json.loads((folder / "access").read_text())
apps = {apps!r}
with (folder / "signed").open("a") as log:
    for line in sys.stdin:
        request = json.loads(line)
        command, args = request["command"], request["args"]
        print(command, file=log, flush=True)
        reply = {{"id": request["id"]}}
        if command == "status":
            reply["result"] = {{"protocol_version": 1, "access": access}}
        elif access[apps[command]] != "allowed":
            reply["refused"] = "access"
        elif args == ["gone"]:
            reply["error"] = {{"error_code": "EVENT_NOT_FOUND" if "event" in command else "REMINDER_NOT_FOUND", "message": "None.", "suggestion": "List."}}
        else:
            reply["result"] = answer(command, args, old_cache)
        print(json.dumps(reply), flush=True)
'''
ALLOWED = {"Calendar": "allowed", "Reminders": "allowed", "Contacts": "allowed"}


class Mac:
    """The two fake helpers, and what was started or asked."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.launched: list[tuple[str, ...]] = []
        for name, code in (("built-in", BUILT_IN), ("helper", SIGNED)):
            (folder / name).write_text(code.format(python=sys.executable, folder=str(folder), apps=signed_helper.APPS))
            (folder / name).chmod(0o755)
        (folder / "title").write_text("old")
        self.allow(ALLOWED)
        source = folder / "source.swift"
        source.write_text("")
        self.calendar = CalendarBridge(source, folder)
        self.reminders = RemindersBridge(source, folder)
        self.contacts = AppleContactsBridge(folder, helper_source=source, helper_build_dir=folder)

    def allow(self, access: dict[str, str]) -> None:
        (self.folder / "access").write_text(json.dumps(access))

    def signed(self) -> list[str]:
        log = self.folder / "signed"
        return [command for command in log.read_text().split() if command != "status"] if log.exists() else []

    def title(self, app: str) -> str:
        """Read one item the way a tool does."""
        if app == "Calendar":
            return self.calendar.list_events("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z")[0].title
        if app == "Reminders":
            return self.reminders.list_reminders()[0].title
        return self.contacts.list_contacts()[0].name


@pytest.fixture
def mac(tmp_path, monkeypatch):
    mac = Mac(tmp_path)
    real = subprocess.Popen

    def popen(command, **options):
        mac.launched.append((Path(command[0]).name, *command[1:2]))
        return real(command, **options)

    monkeypatch.setattr(subprocess, "Popen", popen)
    for module in (calendar_bridge, reminders_bridge, contacts_bridge):
        monkeypatch.setattr(module, "ensure_helper_bundle", lambda *_: tmp_path / "built-in")
    monkeypatch.setattr(CalendarBridge, "_readable_helpers", set())
    monkeypatch.setattr(calendar_tools, "_bridge", lambda: mac.calendar)
    monkeypatch.setattr(reminders_tools, "_bridge", lambda: mac.reminders)
    monkeypatch.setattr(contacts_tools, "_bridge", lambda: mac.contacts)
    monkeypatch.setattr(signed_helper, "executable", lambda: tmp_path / "helper")
    monkeypatch.setattr(signed_helper, "_helper", signed_helper.SignedHelper())
    monkeypatch.setenv("APPLE_MCP_SIGNED_HELPER", "1")
    yield mac
    signed_helper._helper._stop()


HEALTH = {"Calendar": calendar_tools.calendar_health, "Reminders": reminders_tools.reminders_health, "Contacts": contacts_tools.contacts_health}
READS = {
    "Calendar": [
        (lambda mac: mac.title("Calendar"), "list-calendar-events"),
        (lambda mac: mac.calendar.list_calendars(), "list-calendar-calendars"),
        (lambda mac: mac.calendar.get_event("e1"), "get-calendar-event"),
        (lambda mac: mac.calendar.get_events(["e1"]), "get-calendar-events"),
    ],
    "Reminders": [
        (lambda mac: mac.title("Reminders"), "list-reminders"),
        (lambda mac: mac.reminders.list_lists(), "list-reminder-lists"),
        (lambda mac: mac.reminders.get_reminder("r1"), "get-reminder"),
    ],
    "Contacts": [
        (lambda mac: mac.title("Contacts"), "list_contacts"),
        (lambda mac: mac.contacts.search_contacts("old"), "search_contacts"),
        (lambda mac: mac.contacts.get_contact("p1"), "get_contact"),
        (lambda mac: mac.contacts.lookup_handles(["+15550000000"]), "lookup_handles"),
    ],
}
WRITES = {
    "Calendar": {
        "create": lambda mac: mac.calendar.create_event(title="x", calendar_id="c1", start_iso="2026-01-01T10:00:00Z", end_iso="2026-01-01T11:00:00Z"),
        "update": lambda mac: mac.calendar.update_event("e1", title="x"),
        "delete": lambda mac: mac.calendar.delete_event("e1"),
    },
    "Reminders": {
        "create": lambda mac: mac.reminders.create_reminder(title="x", list_id="l1"),
        "update": lambda mac: mac.reminders.update_reminder("r1", title="x"),
        "complete": lambda mac: mac.reminders.set_completed("r1", True),
        "delete": lambda mac: mac.reminders.delete_reminder("r1"),
        "create list": lambda mac: mac.reminders.create_list("x"),
        "delete list": lambda mac: mac.reminders.delete_list("l1"),
    },
    "Contacts": {
        "create": lambda mac: mac.contacts.create_contact(first_name="x"),
        "update": lambda mac: mac.contacts.update_contact("p1", first_name="x"),
        "delete": lambda mac: mac.contacts.delete_contact("p1"),
    },
}
EVERY_WRITE = [(app, name) for app, writes in WRITES.items() for name in writes]


def test_off_starts_only_the_built_in_helpers_as_before(mac, monkeypatch) -> None:
    monkeypatch.delenv("APPLE_MCP_SIGNED_HELPER")
    monkeypatch.setattr(signed_helper, "executable", lambda: pytest.fail("looked for the signed helper"))
    expected = []
    for app, reads in READS.items():
        for read, command in reads:
            read(mac)
            # Calendar checks access next to its two list reads.
            expected += [("built-in", "calendar-access-status")] * (app == "Calendar" and command.startswith("list")) + [("built-in", command)]
        for write in WRITES[app].values():
            write(mac)
        assert "signed_helper" not in HEALTH[app]().model_dump()
    expected += [("built-in", command) for command in (
        "calendar-access-status", "list-calendar-calendars", "create-calendar-event", "update-calendar-event", "delete-calendar-event", "calendar-access-status",
        "create-reminder", "update-reminder", "set-reminder-completed", "delete-reminder", "create-reminder-list", "delete-reminder-list", "reminders-access-status",
        "create_contact", "update_contact", "get_contact", "delete_contact", "permission_check",
    )]
    assert sorted(mac.launched) == sorted(expected)


@pytest.mark.parametrize("app", READS)
def test_on_every_read_comes_from_one_signed_process(mac, app) -> None:
    for read, command in READS[app]:
        assert read(mac)
        assert mac.signed()[-1] == command
    assert mac.launched == [("helper",)]
    assert "In use" in HEALTH[app]().signed_helper


@pytest.mark.parametrize(("app", "write"), EVERY_WRITE)
def test_a_write_uses_the_built_in_helper_and_the_next_read_is_new(mac, app, write) -> None:
    assert mac.title(app) == "old"
    WRITES[app][write](mac)
    assert mac.title(app) == "new"
    assert any(name == "built-in" and command.startswith(("create", "update", "delete", "set-")) for name, command in (item for item in mac.launched if len(item) == 2))
    assert not any(command.startswith(("create", "update", "delete", "set-")) for command in mac.signed())


@pytest.mark.parametrize("app", READS)
def test_a_write_that_fails_may_still_have_happened(mac, monkeypatch, app) -> None:
    assert mac.title(app) == "old"
    (mac.folder / "title").write_text("new")
    broken = mac.folder / "broken"
    broken.write_text("#!/bin/sh\nexit 1\n")
    broken.chmod(0o755)
    for module in (calendar_bridge, reminders_bridge, contacts_bridge):
        monkeypatch.setattr(module, "ensure_helper_bundle", lambda *_: broken)
    monkeypatch.setattr(CalendarBridge, "_run_jxa", lambda *_, **__: {})
    with pytest.raises(Exception, match=r".+"):
        WRITES[app]["update"](mac)
    assert mac.title(app) == "new"


def test_a_calendar_change_through_automation_also_counts_as_a_write(mac, monkeypatch) -> None:
    assert mac.title("Calendar") == "old"
    monkeypatch.setattr(mac.calendar, "_run_jxa", lambda *_, **__: (mac.folder / "title").write_text("new") and {"deleted": True})
    mac.calendar.delete_event("applescript::e1")
    assert mac.title("Calendar") == "new"


@pytest.mark.parametrize("app", READS)
@pytest.mark.parametrize("problem", ["missing", "not_asked", "denied"])
def test_the_built_in_helper_answers_when_the_signed_one_cannot(mac, monkeypatch, app, problem) -> None:
    if problem == "missing":
        monkeypatch.setattr(signed_helper, "executable", lambda: None)
    else:
        mac.allow({**ALLOWED, app: problem})
    assert mac.title(app) == "old"
    assert any(item[0] == "built-in" for item in mac.launched)
    health = HEALTH[app]()
    assert "The built-in helper answers instead" in health.signed_helper
    assert health.ok


def test_not_found_does_not_start_the_built_in_helper_or_open_calendar(mac, monkeypatch) -> None:
    monkeypatch.setattr(mac.calendar, "_run_jxa", lambda *_, **__: pytest.fail("opened Calendar"))
    with pytest.raises(CalendarBridgeError) as event:
        mac.calendar.get_event("gone")
    with pytest.raises(RemindersBridgeError) as reminder:
        mac.reminders.get_reminder("gone")
    assert (event.value.error_code, reminder.value.error_code) == ("EVENT_NOT_FOUND", "REMINDER_NOT_FOUND")
    assert mac.launched == [("helper",)]


def test_message_names_work_before_the_built_in_helper_is_built(mac) -> None:
    assert not mac.contacts.helper_built()
    assert contacts_tools.contacts_lookup_handles(["+15550000000"]).contacts
    mac.allow({**ALLOWED, "Contacts": "denied"})
    signed_helper.wrote()
    assert contacts_tools.contacts_lookup_handles(["+15550000000"]).error.error_code == "HELPER_NOT_BUILT"
    assert all(item == ("helper",) for item in mac.launched)
