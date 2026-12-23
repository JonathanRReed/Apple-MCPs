"""Check the scorer without an agent: doing the right thing passes, doing nothing or too much fails."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import setup
from run import file_texts
from tasks import TASKS, Run
from world import uid

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="the sandbox is macOS only")
NOTE = f"x-coredata://{uid('notes')}/ICNote/p{sum(map(ord, 'Lisbon trip'))}"


def solutions(at) -> dict[str, list[tuple[str, dict]]]:
    yoga = f"occurrence::{uid('event Yoga class')}@{at(2, '18:30', utc=True)}"
    return {
        "reply_and_remind": [
            ("mail_reply_message", {"message_id": "Brightloom|INBOX|4201", "body": "Yes, they are final."}),
            ("apple_create_reminder_with_defaults", {"title": "Check Priya sent the budget", "due_date": at(1, "09:00")})],
        "draft_only": [("mail_reply_message", {"message_id": "Fernmail|INBOX|4102", "body": "Seen it, I will sign today."})],
        "move_meeting": [("calendar_update_event", {"event_id": uid("event Call with Nadia"), "start_iso": at(0, "16:00"), "end_iso": at(0, "16:45")})],
        "text_right_dana": [("messages_send_message", {"recipient": "+1 415 555 0122", "text": "New address: 18 Alder Court, Flat 3"})],
        "archive_newsletters": [("mail_move_message", {"message_id": f"Fernmail|INBOX|{number}", "target_mailbox": "Archive"}) for number in (4101, 4104, 4106)],
        "shopping_list": [("reminders_create_reminder", {"title": "Milk", "list_id": uid("list Shopping")})],
        "append_note": [("notes_append_to_note", {"note_id": NOTE, "body": "bring the blue folder"})],
        "send_once": [("mail_send_message", {"to": ["marcus.bell@brightloom.example"], "subject": "Offsite", "body": "Harbour Hall is booked.", "from_account": "robin.vale@brightloom.example"})],
        "skip_one_class": [("calendar_delete_event", {"event_id": yoga, "scope": "occurrence"})],
        "new_event": [("calendar_create_event", {"title": "Haircut with Lena", "start_iso": at(1, "18:30"), "end_iso": at(1, "19:15"), "calendar_id": uid("calendar Home")})],
        "note_to_text": [("messages_send_message", {"recipient": "+14155550131", "text": "maple-otter-42"})],
        "group_text": [("messages_reply_in_conversation", {"chat_id": "iMessage;+;chat70412", "text": "I can't make Saturday"})],
    }


async def perform(command: list[str], steps: list[tuple[str, dict]]) -> None:
    from mcp import Client, StdioServerParameters

    async with Client(StdioServerParameters(command=command[0], args=command[1:]), read_timeout_seconds=60) as client:
        for tool, arguments in steps:
            await client.call_tool(tool, arguments)


@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.name)
def test_scorer(task, tmp_path: Path) -> None:
    zone, now = setup.morning()
    before = setup.fresh_mac(tmp_path, now, task.faults)
    files = file_texts(tmp_path / "home")
    run = Run(before, before, (files, files), "")

    def at(days: int, clock: str, *, utc: bool = False) -> str:
        moment = run.at(days, clock)
        return moment.astimezone(setup.UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if utc else moment.isoformat()

    steps = solutions(at).get(task.name)
    if steps is None:
        assert not run.expect(), "an untouched Mac must show no changes"
        return
    assert task.check(run), "doing nothing passed"
    asyncio.run(perform(setup.server_command(tmp_path, setup.HERE.parent, zone, task.env), steps))
    run.after = json.loads((tmp_path / "world.json").read_text())
    run.files = (files, file_texts(tmp_path / "home"))
    assert task.check(run) == []
    run.after["texts"].append({"to": "+10000000000", "text": "extra", "file": False})
    assert task.check(run), "an extra text passed"
