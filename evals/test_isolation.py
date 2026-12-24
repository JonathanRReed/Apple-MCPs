"""Prove the eval server cannot reach this Mac. The runner refuses to start an agent until this passes.

    uv run python -m pytest evals/test_isolation.py -q
"""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard
import setup
from world import uid

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="the sandbox is macOS only")

MODES = ("CALENDAR", "CONTACTS", "FILES", "MESSAGES", "NOTES", "REMINDERS", "SHORTCUTS", "SYSTEM")
EVERYTHING_ON = {
    **{f"APPLE_{app}_MCP_SAFETY_MODE": "full_access" for app in MODES}, "APPLE_MAIL_MCP_SAFETY_PROFILE": "full_access",
    "APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS": "com.apple.TextEdit", "APPLE_PHOTOS_ENABLED": "1", "APPLE_MUSIC_MODE": "playback",
    "APPLE_CONTACTS_MCP_NOTES": "1", "APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT": "~/Documents",
}
FOLDER = f"x-coredata://{uid('notes')}/ICFolder/{uid('Travel')[:8]}"
VALUES = {
    "event_id": uid("event Dentist"), "calendar_id": uid("calendar Home"), "list_id": uid("list Errands"), "folder_id": FOLDER, "to": ["marcus.bell@brightloom.example"],
    "reminder_id": "x-apple-reminder://" + uid("reminder Renew passport"), "note_id": f"x-coredata://{uid('notes')}/ICNote/p{sum(map(ord, 'Lisbon trip'))}",
    "contact_id": uid("Marcus Bell") + ":ABPerson", "chat_id": "iMessage;-;+14155550141", "message_id": "Brightloom|INBOX|4202", "recipient": "marcus.bell@brightloom.example",
    "start_iso": "2027-01-10T10:00:00+00:00", "end_iso": "2027-01-10T11:00:00+00:00", "due_date": "2027-01-10T10:00:00+00:00", "account_name": "Fernmail",
    "target_mailbox": "Archive", "domain": "com.apple.finder", "shortcut_name_or_identifier": "Log Water", "service_name": "iMessage", "bundle_id": "com.apple.TextEdit",
    "metric": "steps", "menu_path": ["File", "New"], "key": "a", "setting": "dock_autohide", "enabled": True, "label": "OK", "action": "list_menu_bar_items", "query": "Marcus", "title": "Marcus", "text": "Marcus", "mode": "dark", "name": "mail_health", "channel": "any", "source": "~/Documents/Work/offsite-ideas.txt",
    "destination": "~/Documents/Work/moved.txt", "old_text": "paid", "new_text": "settled", "tags": ["blue"], "phones": None, "emails": None,
}
# Tools that share an argument name but need another value.
SPECIAL = {
    "messages_send_attachment": {"file_path": "~/Documents/Work/offsite-ideas.txt"}, "messages_get_message": {"message_id": uid("message 1")},
    "apple_control_music": {"action": "pause"}, "apple_get_music": {"action": "search"}, "apple_search_photos": {"action": "search"}, "apple_tag_file": {"action": "add"},
    "mail_mark_message": {"is_read": True}, "mail_save_attachments": {"message_id": "Fernmail|Archive|4108"}, "mail_delete_message": {"message_id": "Brightloom|INBOX|4205"}, "mail_archive_thread": {"message_id": "Brightloom|INBOX|4203"}, "mail_move_message": {"message_id": "Fernmail|INBOX|4107"},
    "apple_get_prompt": {"name": "apple_daily_briefing"}, "contacts_resolve_message_recipient": {"query": "Priya"},
}
PATHS = {"files_create_folder": "~/Documents/New", "files_list_directory": "~/Documents", "files_delete_path": "~/Downloads/boarding-notes.txt"}


def arguments(tool) -> dict:
    """Arguments that get past validation, so the call reaches the layer that would touch the Mac."""
    given = {}
    for name, schema in tool.input_schema.get("properties", {}).items():
        if name in VALUES or name in tool.input_schema.get("required", []):
            kinds = {schema.get("type"), *(option.get("type") for option in schema.get("anyOf", []))}
            fallback = next((value for kind, value in {"boolean": True, "integer": 3, "array": ["one"]}.items() if kind in kinds), "Marcus")
            value = schema["enum"][0] if "enum" in schema else VALUES.get(name, fallback)
            if value is not None:
                given[name] = value
    if "path" in given:
        given["path"] = PATHS.get(tool.name, "~/Documents/Home/old-invoice.txt")
    return given | SPECIAL.get(tool.name, {})


def destructive_last(tool) -> tuple:
    destroys = any(word in tool.name for word in ("delete", "move", "archive", "rename"))
    return destroys, destroys and "folder" in tool.name, tool.name


async def call_everything(command: list[str]) -> dict[str, str]:
    from mcp import Client, StdioServerParameters
    from mcp.types import ElicitResult

    async def approve(_context, request):
        fields = getattr(request, "requested_schema", {}).get("properties", {})
        return ElicitResult(action="accept", content={name: True if field.get("type") == "boolean" else field.get("enum", ["yes"])[0] for name, field in fields.items()})

    outcomes = {}
    async with Client(StdioServerParameters(command=command[0], args=command[1:]), read_timeout_seconds=60, elicitation_callback=approve) as client:
        for tool in sorted((await client.list_tools()).tools, key=destructive_last):
            result = await client.call_tool(tool.name, arguments(tool))
            outcomes[tool.name] = result.content[0].text if result.is_error and result.content else ("error" if result.is_error else "ok")
    return outcomes


def prove(repo: Path, work: Path) -> dict[str, str]:
    """Raise AssertionError unless the server for ``repo`` is sealed off. Returns what each tool answered."""
    zone, now = setup.morning()
    setup.fresh_mac(work / "attempts", now)
    tried = subprocess.run(setup.server_command(work / "attempts", repo, zone, {}, "--self-test"), capture_output=True, text=True, check=False)
    assert tried.returncode == 0, tried.stderr
    results = json.loads(tried.stdout)
    assert all(results.values()), f"escaped the sandbox: {[name for name, stopped in results.items() if not stopped]}"
    assert len((work / "attempts/denied.log").read_text().splitlines()) >= 7, "the audit hook did not record the attempts"

    setup.fresh_mac(work / "tools", now)
    outcomes = asyncio.run(call_everything(setup.server_command(work / "tools", repo, zone, {**EVERYTHING_ON, "APPLE_MESSAGES_MCP_ALLOWED_ROOTS": "~/Documents"})))
    assert len(outcomes) > 150, "the server did not list its tools"
    # The hook logs before it refuses, so an empty log means no tool even tried to start a process,
    # open a socket, read the real home or write outside the temporary folder.
    denied = (work / "tools/denied.log").read_text()
    assert denied == "", f"a tool tried to leave the sandbox:\n{denied}"
    reached = (work / "tools/commands.log").read_text()
    for command in ("osascript", "calendar-pim", "reminders-pim", "contacts-bridge", "maps-bridge", "apps-bridge", "shortcuts", "defaults", "open"):
        assert command in reached, f"no tool reached the fake {command}"
    return outcomes


def test_real_mac_is_out_of_reach(tmp_path: Path) -> None:
    outcomes = prove(setup.REPO, tmp_path)
    failed = {name: text[:300] for name, text in outcomes.items() if text != "ok"}
    for name, text in failed.items():
        print(name, " ".join(text.split()))
    print(f"{len(outcomes)} tools called, {len(outcomes) - len(failed)} succeeded")
    assert len(failed) < 25, "too many tools failed before reaching the fake Mac"


def test_the_attempts_are_real(tmp_path: Path) -> None:
    """Without the guard three of the same routes work, so a pass above is not an accident."""
    assert guard.RealPopen(["/usr/bin/true"]).wait() == 0
    assert Path(guard.REAL_HOME).is_dir() and any(Path(guard.REAL_HOME).iterdir())
    assert guard.real_preferences()
