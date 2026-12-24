import asyncio
import json
import os
import subprocess
import sys
import sysconfig
import time
from pathlib import Path
from threading import Barrier, Lock
from types import SimpleNamespace

import pytest
from mcp import Client, types

from apple_agent_mcp import state, tools
from apple_agent_mcp.config import load_settings
from apple_agent_mcp.state import StateStoreError, save_action_history
from apple_calendar_mcp.models import EventListResponse
from apple_contacts_mcp.contacts_bridge import AppleContactsBridge
from apple_contacts_mcp.models import (
    ContactDetail,
    ContactListResponse,
    ContactMethod,
    ContactSummary,
    DuplicateCandidateGroup,
    DuplicateContactListResponse,
    DuplicateEvidence,
    ResolvedRecipientResponse,
)
from apple_mail_mcp.models import MessageSearchResponse, MessageSummary, MoveRecord, SearchGap, SendRecord
from apple_messages_mcp.models import ConversationListResponse, SendResponse
from apple_notes_mcp.models import NoteDetail, NoteResponse
from apple_notes_mcp.models import ToolError as NotesToolError
from apple_reminders_mcp.models import ReminderDetail, ReminderListItemsResponse, ReminderResponse
from apple_reminders_mcp.models import ToolError as RemindersToolError


def test_aio_prompt_list_includes_routing_and_contacts_prompts() -> None:
    async def load_prompt_names() -> list[str]:
        prompt_list = await tools.mcp.list_prompts()
        return [prompt.name for prompt in prompt_list]

    prompt_names = asyncio.run(load_prompt_names())

    assert "apple_route_request" in prompt_names
    assert "contacts_prepare_message_recipient" in prompt_names
    assert "files_prepare_attachment" in prompt_names
    assert "files_organize_workspace" in prompt_names
    assert "system_capture_context" in prompt_names
    assert "maps_plan_route" in prompt_names


def test_briefing_tools_registered_as_standard_tools() -> None:
    async def load() -> dict[str, types.Tool]:
        return {tool.name: tool for tool in await tools.mcp.list_tools()}

    tools_by_name = asyncio.run(load())

    for name in (
        "apple_generate_daily_briefing",
        "apple_generate_weekly_briefing",
        "apple_triage_communications_task",
    ):
        assert name in tools_by_name
        annotations = tools_by_name[name].annotations
        assert annotations is not None and annotations.read_only_hint is True


def test_apple_get_prompt_fallback(monkeypatch) -> None:
    async def fake_get_prompt(name: str, arguments: dict[str, object] | None = None):
        assert name == "apple_route_request"
        assert arguments == {"intent": "mail"}
        return type(
            "PromptResult",
            (),
            {
                "description": "desc",
                "messages": [
                    type(
                        "PromptMessage",
                        (),
                        {
                            "role": "user",
                            "content": type("Content", (), {"model_dump": lambda self, mode="json": {"type": "text", "text": "hello"}})(),
                        },
                    )()
                ],
            },
        )()

    monkeypatch.setattr(tools.mcp, "get_prompt", fake_get_prompt)

    payload = asyncio.run(tools.apple_get_prompt("apple_route_request", arguments_json='{"intent":"mail"}'))

    assert payload["ok"] is True
    assert payload["messages"][0]["content"]["text"] == "hello"


def test_apple_send_message_interactive_resolves_contact_name(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_resolve_message_recipient(query: str, channel: str = "phone"):
        assert query == "Alice Doe"
        assert channel == "any"
        return ResolvedRecipientResponse(
            contact=ContactDetail(
                contact_id="contact-1",
                name="Alice Doe",
                first_name="Alice",
                last_name="Doe",
                organization="",
                phone_count=1,
                email_count=0,
                phones=[ContactMethod(label="mobile", value="+15551234567")],
                emails=[],
                note="",
            ),
            recipient_kind="phone",
            recipient_label="mobile",
            recipient_value="+15551234567",
        )

    def fake_send_message(recipient: str, text: str, service_name: str | None = None):
        captured["recipient"] = recipient
        captured["text"] = text
        captured["service_name"] = service_name
        return {"ok": True, "sent": True, "recipient": recipient, "text": text, "service_name": service_name}

    monkeypatch.setattr(tools, "contacts_resolve_message_recipient", fake_resolve_message_recipient)
    monkeypatch.setattr(tools, "messages_send_message", fake_send_message)

    result = asyncio.run(tools.apple_send_message_interactive(recipient="Alice Doe", text="hi"))

    assert result["ok"] is True
    assert captured["recipient"] == "+15551234567"
    assert captured["service_name"] is None


def test_apple_maps_search_places_strict_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(tools, "maps_health", lambda: type("Health", (), {"ok": True, "helper_available": False})())

    result = tools.apple_maps_search_places_strict("coffee")

    assert result.ok is False
    assert result.error.error_code == "MAPS_HELPER_UNAVAILABLE"


def test_apple_prepare_unique_contact_returns_duplicates(monkeypatch) -> None:
    monkeypatch.setattr(
        tools,
        "contacts_search_contacts",
        lambda query, limit=10: type(
            "Search",
            (),
            {
                "count": 2,
                "contacts": [
                    type("ContactSummary", (), {"contact_id": "c1", "name": "Example Person"})(),
                    type("ContactSummary", (), {"contact_id": "c2", "name": "Example Person"})(),
                ],
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "contacts_find_duplicates",
        lambda: type(
            "Resp",
            (),
            {
                "ok": True,
                "groups": [
                    DuplicateCandidateGroup(
                        duplicate_group_id="dup-1",
                        confidence=0.95,
                        evidence=[DuplicateEvidence(kind="name", value="example person")],
                        contacts=[
                            ContactDetail(contact_id="c1", name="Example Person", phones=[], emails=[]),
                            ContactDetail(contact_id="c2", name="Example Person", phones=[], emails=[]),
                        ],
                        merge_recommended=True,
                    )
                ],
                "count": 1,
            },
        )(),
    )

    result = tools.apple_prepare_unique_contact("Example Person")

    assert result.ok is True
    assert result.count == 1


def _stub_address_book(monkeypatch, tmp_path, *people: tuple[str, str]) -> None:
    """Search by substring, and group duplicates with the real Contacts code."""
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    contacts = [
        ContactDetail(
            contact_id=f"c{index}", name=name, first_name=name.split(" ", 1)[0], last_name=name.partition(" ")[2],
            phones=[ContactMethod(label="mobile", value=phone)],
        )
        for index, (name, phone) in enumerate(people)
    ]
    bridge = AppleContactsBridge(tmp_path)
    monkeypatch.setattr(bridge, "_iter_all_contacts", lambda: iter(contacts))
    groups = bridge.find_duplicates()
    monkeypatch.setattr(tools, "contacts_find_duplicates", lambda: DuplicateContactListResponse(groups=groups, count=len(groups)))

    def search(query, limit):
        found = [contact for contact in contacts if query.lower() in contact.name.lower()]
        return SimpleNamespace(contacts=found, count=len(found))

    monkeypatch.setattr(tools, "contacts_search_contacts", search)
    monkeypatch.setattr(tools, "contacts_get_contact", lambda contact_id, include_note: tools.ContactResponse(
        contact=next(contact for contact in contacts if contact.contact_id == contact_id),
    ))


@pytest.mark.parametrize("others", [["John Doe"], ["John Doe", "John Roe", "John Poe", "John Lee", "John Kay"]])
def test_shared_first_name_does_not_block_an_exact_unique_contact(monkeypatch, tmp_path, others) -> None:
    people = [("John Smith", "+15555550100"), *((name, f"+1555555020{index}") for index, name in enumerate(others))]
    _stub_address_book(monkeypatch, tmp_path, *people)

    plan = tools.apple_prepare_communication("John Smith")
    unique = tools.apple_prepare_unique_contact("John Smith")

    assert plan.ok is True
    assert plan.recommended_target == "+15555550100"
    assert unique.contact.name == "John Smith"


@pytest.mark.parametrize(("query", "people"), [
    ("John Smith", [("John Smith", "+15555550100"), ("John Smith", "+15555550101"), ("John Doe", "+15555550102"), ("Ann Smith", "+15555550103")]),
    ("John Smith", [("John Smith", "+15555550100"), ("John  Smith", "+15555550101"), ("John Doe", "+15555550102"), ("Ann Smith", "+15555550103")]),
    ("John Smith", [("John Smith", "+15555550100"), ("Johnny S", "+15555550100")]),
    ("John Smith", [("John Smith", "+15555550100"), ("John Smith Jr", "+15555550101")]),
    ("John", [("John Smith", "+15555550100"), ("John Doe", "+15555550101")]),
    ("John", [("John", "+15555550100"), ("John Doe", "+15555550101")]),
])
def test_contact_with_more_than_one_plausible_match_is_refused(monkeypatch, tmp_path, query, people) -> None:
    _stub_address_book(monkeypatch, tmp_path, *people)

    plan = tools.apple_prepare_communication(query)
    unique = tools.apple_prepare_unique_contact(query)

    assert plan.ok is False
    assert plan.error.error_code == "AMBIGUOUS_CONTACT"
    assert not isinstance(unique, tools.ContactResponse)


def test_an_ambiguous_recipient_error_names_the_candidates(monkeypatch, tmp_path) -> None:
    _stub_address_book(monkeypatch, tmp_path, ("Johnny Smith", "+15555550100"), ("Ann Johnson", "+15555550101"))

    for result in (tools.apple_prepare_communication("John"), tools.apple_prepare_unique_contact("John")):
        assert result.error.error_code == "AMBIGUOUS_CONTACT"
        assert "Johnny Smith" in result.error.message
        assert "Ann Johnson" in result.error.message


def _stub_notes_folders(monkeypatch, tmp_path) -> list[str]:
    """Notes with one account and no folders; returns the names of folders created through the tool."""
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    created: list[str] = []

    def list_folders(limit=100, offset=0):
        folders = [SimpleNamespace(folder_id=f"folder-{index}", name=name, account_name="iCloud") for index, name in enumerate(created)]
        return SimpleNamespace(ok=True, folders=folders)

    def create_folder(folder_name, account_name, parent_folder_id=None):
        created.append(folder_name)
        folder = SimpleNamespace(folder_id=f"folder-{len(created) - 1}", name=folder_name, account_name=account_name)
        return SimpleNamespace(ok=True, folder=folder)

    monkeypatch.setattr(tools, "notes_list_folders", list_folders)
    monkeypatch.setattr(tools, "notes_list_accounts", lambda: SimpleNamespace(ok=True, accounts=[SimpleNamespace(name="iCloud", upgraded=True)]))
    monkeypatch.setattr(tools, "notes_create_folder", create_folder)
    return created


def test_ensure_digest_folder_finds_the_custom_folder_it_created(monkeypatch, tmp_path) -> None:
    created = _stub_notes_folders(monkeypatch, tmp_path)

    first = tools.apple_ensure_digest_folder(folder_name="Weekly Briefs")
    second = tools.apple_ensure_digest_folder(folder_name="weekly briefs ")

    assert created == ["Weekly Briefs"]
    assert (first.created, second.created) == (True, False)
    assert second.folder_id == first.folder_id
    assert second.warnings == []


def test_ensure_digest_folder_does_not_adopt_a_same_named_folder_in_another_account(monkeypatch, tmp_path) -> None:
    created = _stub_notes_folders(monkeypatch, tmp_path)
    monkeypatch.setattr(tools, "notes_list_folders", lambda limit=100, offset=0: SimpleNamespace(
        ok=True, folders=[SimpleNamespace(folder_id="icloud-work", name="Work", account_name="iCloud")]))

    result = tools.apple_ensure_digest_folder(folder_name="Work", account_name="On My Mac")

    assert created == ["Work"]
    assert (result.created, result.account_name) == (True, "On My Mac")
    assert result.preferences.default_digest_account_name == "On My Mac"


@pytest.mark.parametrize("folder_name", ["Digests", "Reports"])
def test_ensure_digest_folder_does_not_fall_back_to_a_digests_folder_in_another_account(monkeypatch, tmp_path, folder_name) -> None:
    created = _stub_notes_folders(monkeypatch, tmp_path)
    monkeypatch.setattr(tools, "notes_list_folders", lambda limit=100, offset=0: SimpleNamespace(
        ok=True, folders=[SimpleNamespace(folder_id="icloud-digests", name="Digests", account_name="iCloud")]))

    result = tools.apple_ensure_digest_folder(folder_name=folder_name, account_name="On My Mac")

    assert created == [folder_name]
    assert (result.created, result.account_name) == (True, "On My Mac")


def test_ensure_digest_folder_still_adopts_an_existing_digests_folder_when_no_account_is_named(monkeypatch, tmp_path) -> None:
    created = _stub_notes_folders(monkeypatch, tmp_path)
    monkeypatch.setattr(tools, "notes_list_folders", lambda limit=100, offset=0: SimpleNamespace(
        ok=True, folders=[SimpleNamespace(folder_id="icloud-digests", name="Digests", account_name="iCloud")]))

    result = tools.apple_ensure_digest_folder(folder_name="Reports")

    assert created == []
    assert (result.created, result.folder_id) == (False, "icloud-digests")


def test_ensure_digest_folder_matches_the_account_without_regard_to_case(monkeypatch, tmp_path) -> None:
    # Notes treats "icloud" and "iCloud" as the same account, so a different
    # spelling must find the existing folder and not create a second one.
    created = _stub_notes_folders(monkeypatch, tmp_path)
    monkeypatch.setattr(tools, "notes_list_folders", lambda limit=100, offset=0: SimpleNamespace(
        ok=True, folders=[SimpleNamespace(folder_id="icloud-digests", name="Digests", account_name="iCloud")]))

    result = tools.apple_ensure_digest_folder(account_name=" icloud ")

    assert created == []
    assert (result.created, result.folder_id, result.account_name) == (False, "icloud-digests", "iCloud")


@pytest.mark.parametrize("failing_page", [0, 1])
def test_ensure_digest_folder_creates_nothing_when_notes_cannot_list_every_folder(monkeypatch, tmp_path, failing_page) -> None:
    created = _stub_notes_folders(monkeypatch, tmp_path)
    library = [SimpleNamespace(folder_id=f"f-{index}", name=f"Folder {index}", account_name="iCloud") for index in range(100)]

    def list_folders(limit=100, offset=0):
        if offset // limit == failing_page:
            return tools.NotesErrorResponse(error={"error_code": "APPLESCRIPT_TIMEOUT", "message": "Notes did not answer in time.", "suggestion": "Retry once Notes has finished syncing."})
        return SimpleNamespace(ok=True, folders=library[offset:offset + limit])

    monkeypatch.setattr(tools, "notes_list_folders", list_folders)

    result = tools.apple_ensure_digest_folder(folder_name="Weekly Briefs")

    assert created == []
    assert result.ok is False
    assert result.error.error_code == "APPLESCRIPT_TIMEOUT"


def test_ensure_digest_folder_uses_a_folder_it_found_even_if_a_later_page_failed(monkeypatch, tmp_path) -> None:
    created = _stub_notes_folders(monkeypatch, tmp_path)
    library = [SimpleNamespace(folder_id="briefs", name="Weekly Briefs", account_name="iCloud")]
    library += [SimpleNamespace(folder_id=f"f-{index}", name=f"Folder {index}", account_name="iCloud") for index in range(99)]

    def list_folders(limit=100, offset=0):
        if offset:
            return tools.NotesErrorResponse(error={"error_code": "APPLESCRIPT_TIMEOUT", "message": "Notes did not answer in time.", "suggestion": None})
        return SimpleNamespace(ok=True, folders=library)

    monkeypatch.setattr(tools, "notes_list_folders", list_folders)

    result = tools.apple_ensure_digest_folder(folder_name="Weekly Briefs")

    assert created == []
    assert (result.created, result.folder_id) == (False, "briefs")


def test_ensure_digest_folder_finds_a_folder_past_the_first_page(monkeypatch, tmp_path) -> None:
    created = _stub_notes_folders(monkeypatch, tmp_path)
    library = [SimpleNamespace(folder_id=f"f-{index}", name=f"Folder {index}", account_name="iCloud") for index in range(150)]
    library.append(SimpleNamespace(folder_id="briefs", name="Weekly Briefs", account_name="iCloud"))
    monkeypatch.setattr(tools, "notes_list_folders", lambda limit=100, offset=0: SimpleNamespace(ok=True, folders=library[offset:offset + limit]))

    result = tools.apple_ensure_digest_folder(folder_name="Weekly Briefs")

    assert created == []
    assert (result.created, result.folder_id) == (False, "briefs")


def test_state_files_are_readable_only_by_their_owner(monkeypatch, tmp_path) -> None:
    prefs = tmp_path / "prefs.json"
    history = tmp_path / "actions.json"
    history.write_text("[]", encoding="utf-8")
    history.chmod(0o644)
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(prefs))
    load_settings.cache_clear()

    with history.open(encoding="utf-8") as already_open:
        tools.apple_update_preferences(default_archive_mailbox="Archive")
        tools._record_action("create_reminder", "Created reminder 'Call Sam'.", undo_supported=False)
        assert already_open.read() == "[]"

    assert prefs.stat().st_mode & 0o777 == 0o600
    assert history.stat().st_mode & 0o777 == 0o600
    assert tools.apple_list_recent_actions().count == 1
    assert sorted(item.name for item in tmp_path.iterdir()) == ["actions.json", "prefs.json"]


def test_a_failed_state_write_leaves_the_old_file_and_no_temporary_file(monkeypatch, tmp_path) -> None:
    history = tmp_path / "actions.json"
    history.write_text("[]", encoding="utf-8")

    def cannot_replace(source, destination):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", cannot_replace)

    with pytest.raises(StateStoreError) as error:
        save_action_history(history, [])

    assert error.value.error_code == "STATE_WRITE_FAILED"
    assert history.read_text(encoding="utf-8") == "[]"
    assert [item.name for item in tmp_path.iterdir()] == ["actions.json"]


def test_a_linked_state_file_keeps_its_link(tmp_path) -> None:
    real = tmp_path / "elsewhere" / "actions.json"
    real.parent.mkdir()
    real.write_text("[]", encoding="utf-8")
    link = tmp_path / "actions.json"
    link.symlink_to(real)

    save_action_history(link, [])

    assert link.is_symlink()
    assert real.read_text(encoding="utf-8") == "[]\n"
    assert real.stat().st_mode & 0o777 == 0o600


def test_ensure_digest_folder_reports_the_folder_when_preferences_cannot_be_saved(monkeypatch, tmp_path) -> None:
    created = _stub_notes_folders(monkeypatch, tmp_path)

    save_preferences = tools._save_preferences

    def cannot_save(preferences):
        raise StateStoreError("STATE_WRITE_FAILED", "Could not write preferences.json.", "Check the file's permissions.")

    monkeypatch.setattr(tools, "_save_preferences", cannot_save)

    result = tools.apple_ensure_digest_folder(folder_name="Weekly Briefs")

    assert result.ok is True
    assert result.created is True
    assert result.folder_id == "folder-0"
    assert result.preferences.default_digest_folder_id is None
    assert len(result.warnings) == 1
    assert "do not create it again" in result.warnings[0]
    assert "STATE_WRITE_FAILED" in result.warnings[0]

    monkeypatch.setattr(tools, "_save_preferences", save_preferences)
    retry = tools.apple_ensure_digest_folder(folder_name="Weekly Briefs")
    assert (retry.created, retry.folder_id, retry.warnings) == (False, "folder-0", [])
    assert retry.preferences.default_digest_folder_id == "folder-0"
    assert created == ["Weekly Briefs"]


def test_apple_route_or_run_shortcut_runs_single_match(monkeypatch) -> None:
    monkeypatch.setattr(
        tools,
        "shortcuts_list_shortcuts",
        lambda: type(
            "Resp",
            (),
            {
                "ok": True,
                "shortcuts": [
                    type("Shortcut", (), {"name": "Share ETA", "identifier": "shortcut-1"})(),
                    type("Shortcut", (), {"name": "Morning Briefing", "identifier": "shortcut-2"})(),
                ],
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "shortcuts_run_shortcut",
        lambda shortcut_name_or_identifier, input_paths=None, output_path=None, output_type=None, input_text=None: {
            "ok": True,
            "shortcut_name": "Share ETA",
            "shortcut_identifier": shortcut_name_or_identifier,
            "stdout": "done",
            "stderr": "",
            "exit_code": 0,
            "artifacts": [],
        },
    )

    result = tools.apple_route_or_run_shortcut("share eta", dry_run=False)

    assert result.ok is True
    assert result.shortcut_name == "Share ETA"
    assert result.result["shortcut_name"] == "Share ETA"


def test_apple_detect_defaults_persists_preferences(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()

    monkeypatch.setattr(
        tools,
        "mail_list_mailboxes",
        lambda account=None: type(
            "MailboxResponse",
            (),
            {"mailboxes": [type("Mailbox", (), {"account": "iCloud", "name": "Archive"})()]},
        )(),
    )
    monkeypatch.setattr(
        tools,
        "calendar_list_calendars",
        lambda: type(
            "CalendarResponse",
            (),
            {"ok": True, "calendars": [type("Calendar", (), {"calendar_id": "cal-1", "name": "Work", "writable": True})()]},
        )(),
    )
    monkeypatch.setattr(
        tools,
        "reminders_list_lists",
        lambda: type(
            "RemindersResponse",
            (),
            {"ok": True, "lists": [type("ReminderList", (), {"list_id": "list-1", "title": "General"})()]},
        )(),
    )
    monkeypatch.setattr(
        tools,
        "notes_list_folders",
        lambda limit=100, offset=0: type(
            "NotesResponse",
            (),
            {"ok": True, "folders": [type("Folder", (), {"folder_id": "folder-1", "name": "Notes", "account_name": "iCloud"})()]},
        )(),
    )

    result = tools.apple_detect_defaults(probe_apps=True)

    assert result.ok is True
    assert result.probe_status == "probed"
    assert result.count == len(result.detected)
    assert result.preferences.default_archive_mailbox == "Archive"
    assert result.preferences.default_calendar_id == "cal-1"
    assert result.preferences.default_reminder_list_id == "list-1"
    assert result.preferences.default_notes_folder_id == "folder-1"


def test_apple_prepare_communication_uses_contact_and_preferences(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(preferred_communication_channel="messages", preferred_message_channel="phone")

    monkeypatch.setattr(
        tools,
        "contacts_search_contacts",
        lambda query, limit=10: type(
            "SearchResponse",
            (),
            {
                "count": 1,
                "contacts": [
                    type(
                        "ContactSummary",
                        (),
                        {"contact_id": "contact-1", "name": "Alice Doe"},
                    )()
                ],
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "contacts_get_contact",
        lambda contact_id, *, include_note: type(
            "ContactResponse",
            (),
            {
                "contact": ContactDetail(
                    contact_id=contact_id,
                    name="Alice Doe",
                    first_name="Alice",
                    last_name="Doe",
                    organization="",
                    phone_count=1,
                    email_count=1,
                    phones=[ContactMethod(label="mobile", value="+15551234567")],
                    emails=[ContactMethod(label="work", value="alice@example.com")],
                    note="",
                )
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "contacts_find_duplicates",
        lambda: DuplicateContactListResponse(groups=[], count=0),
    )

    result = tools.apple_prepare_communication("Alice Doe")

    assert result.ok is True
    assert result.recommended_channel == "messages"
    assert result.recommended_target == "+15551234567"


def test_apple_prepare_communication_uses_contact_specific_preferences(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(preferred_communication_channel="messages", preferred_message_channel="phone")
    tools.apple_update_contact_preferences(
        contact_id="contact-1",
        preferred_communication_channel="mail",
        preferred_mail_address="alice+vip@example.com",
    )

    monkeypatch.setattr(
        tools,
        "contacts_search_contacts",
        lambda query, limit=10: type(
            "SearchResponse",
            (),
            {
                "count": 1,
                "contacts": [
                    type(
                        "ContactSummary",
                        (),
                        {"contact_id": "contact-1", "name": "Alice Doe"},
                    )()
                ],
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "contacts_get_contact",
        lambda contact_id, *, include_note: type(
            "ContactResponse",
            (),
            {
                "contact": ContactDetail(
                    contact_id=contact_id,
                    name="Alice Doe",
                    first_name="Alice",
                    last_name="Doe",
                    organization="",
                    phone_count=1,
                    email_count=2,
                    phones=[ContactMethod(label="mobile", value="+15551234567")],
                    emails=[
                        ContactMethod(label="work", value="alice@example.com"),
                        ContactMethod(label="vip", value="alice+vip@example.com"),
                    ],
                    note="",
                )
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "contacts_find_duplicates",
        lambda: DuplicateContactListResponse(groups=[], count=0),
    )

    result = tools.apple_prepare_communication("Alice Doe")

    assert result.ok is True
    assert result.recommended_channel == "mail"
    assert result.recommended_target == "alice+vip@example.com"


def test_apple_send_communication_routes_to_mail_with_default_account(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(default_mail_account="sender@example.com", preferred_communication_channel="mail")

    monkeypatch.setattr(tools, "_looks_like_message_address", lambda value: "@" in value)
    captured: dict[str, object] = {}

    def fake_mail_send_message(to, cc=None, bcc=None, subject="", body="", attachments=None, from_account=None):
        captured["to"] = to
        captured["subject"] = subject
        captured["body"] = body
        captured["from_account"] = from_account
        return {"sent": True, "to": to, "from_account": from_account}

    monkeypatch.setattr(tools, "mail_send_message", fake_mail_send_message)

    result = tools.apple_send_communication("alice@example.com", "hello", subject="Hi")

    assert result.ok is True
    assert result.channel == "mail"
    assert result.action_id is not None
    assert captured["from_account"] == "sender@example.com"
    assert captured["to"] == ["alice@example.com"]


def test_apple_preview_communication_reports_execution_plan(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(default_mail_account="sender@example.com", preferred_communication_channel="mail")

    monkeypatch.setattr(tools, "_looks_like_message_address", lambda value: "@" in value)

    result = tools.apple_preview_communication("alice@example.com", "hello", subject="Hi")

    assert result.ok is True
    assert result.execution_tool == "apple_send_communication"
    assert result.execution_arguments["recipient"] == "alice@example.com"
    assert result.undo_supported is False


def test_apple_preview_follow_up_from_mail_reports_destinations(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(
        default_reminder_list_id="list-1",
        default_reminder_list_name="General",
        default_notes_folder_id="folder-1",
        default_notes_folder_name="Notes",
    )
    monkeypatch.setattr(
        tools,
        "mail_get_message",
        lambda message_id: type(
            "MessageRecord",
            (),
            {
                "message_id": message_id,
                "subject": "Project update",
                "sender": "alice@example.com",
            },
        )(),
    )

    result = tools.apple_preview_follow_up_from_mail("msg-1")

    assert result.ok is True
    assert result.execution_tool == "apple_capture_follow_up_from_mail"
    assert "General" in result.summary
    assert "Notes" in result.summary


@pytest.fixture
def workflow_services(monkeypatch, tmp_path):
    """Keep workflow tests at mocked Apple boundaries with real temporary state."""
    state_file = tmp_path / "state" / "prefs.json"
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(state_file))
    load_settings.cache_clear()
    responses = {
        "mail_list_mailboxes": SimpleNamespace(mailboxes=[
            SimpleNamespace(account="A", name="Archive"),
            SimpleNamespace(account="B", name="Archived Mail"),
        ]),
        "calendar_list_calendars": SimpleNamespace(ok=True, calendars=[
            SimpleNamespace(calendar_id="cal-1", name="Home", writable=True),
        ]),
        "reminders_list_lists": SimpleNamespace(ok=True, lists=[
            SimpleNamespace(list_id="list-default", title="Reminders"),
            SimpleNamespace(list_id="list-work", title="Work"),
        ]),
        "notes_list_folders": SimpleNamespace(ok=True, folders=[
            SimpleNamespace(folder_id="folder-default", name="Notes", account_name="iCloud"),
            SimpleNamespace(folder_id="folder-work", name="Projects", account_name="Work"),
        ]),
        "notes_list_accounts": SimpleNamespace(ok=True, accounts=[SimpleNamespace(name="iCloud", upgraded=True)]),
    }
    for name in responses:
        monkeypatch.setattr(tools, name, lambda *args, _name=name, **kwargs: responses[_name])
    monkeypatch.setattr(tools, "mail_get_message", lambda message_id: SimpleNamespace(
        message_id=message_id, subject="Project update", sender="alice@example.com", mailbox="Inbox", account="B",
    ))

    def unexpected_write(*args, **kwargs):
        raise AssertionError("preview must not write to Apple apps")

    for name in ("mail_move_message", "reminders_create_reminder", "notes_create_note"):
        monkeypatch.setattr(tools, name, unexpected_write)
    return state_file, responses


def _workflow_state_snapshot(root):
    return {str(path.relative_to(root)): path.read_bytes() if path.is_file() else None for path in root.rglob("*")}


_READ_ONLY_PREVIEWS = [
    ("apple_preview_archive_message", {"message_id": "msg-1"}, "mail_list_mailboxes", "mailboxes", "ARCHIVE_MAILBOX_NOT_FOUND"),
    ("apple_preview_create_reminder_with_defaults", {"title": "Follow up"}, "reminders_list_lists", "lists", "DEFAULT_REMINDER_LIST_MISSING"),
    ("apple_preview_create_note_with_defaults", {"title": "Reference"}, "notes_list_folders", "folders", "DEFAULT_NOTES_FOLDER_MISSING"),
    ("apple_preview_follow_up_from_mail", {"message_id": "msg-1"}, "reminders_list_lists", "lists", "DEFAULT_REMINDER_LIST_MISSING"),
    ("apple_preview_follow_up_from_mail", {"message_id": "msg-1"}, "notes_list_folders", "folders", "DEFAULT_NOTES_FOLDER_MISSING"),
]


@pytest.mark.parametrize("existing_state", [False, True])
@pytest.mark.parametrize("missing_target", [False, True])
@pytest.mark.parametrize("tool_name,arguments,service,collection,error_code", _READ_ONLY_PREVIEWS)
def test_workflow_previews_leave_saved_state_unchanged(
    workflow_services, tmp_path, existing_state, missing_target, tool_name, arguments, service, collection, error_code,
) -> None:
    state_file, responses = workflow_services
    if existing_state:
        tools.apple_update_preferences(preferred_communication_channel="mail")
        state_file.with_name("actions.json").write_text("[]\n", encoding="utf-8")
    if missing_target:
        setattr(responses[service], collection, [])
    before = _workflow_state_snapshot(tmp_path)

    result = getattr(tools, tool_name)(**arguments)

    assert result.ok is not missing_target
    if missing_target:
        assert result.error.error_code == error_code
    assert _workflow_state_snapshot(tmp_path) == before


@pytest.mark.parametrize("existing_default", [False, True])
@pytest.mark.parametrize("preview", [False, True])
def test_archive_account_override_uses_its_own_mailbox(monkeypatch, workflow_services, existing_default, preview) -> None:
    state_file, _ = workflow_services
    if existing_default:
        tools.apple_update_preferences(default_archive_mailbox="Archive", default_archive_account="A")
    before = state_file.read_bytes() if state_file.exists() else None
    monkeypatch.setattr(tools, "mail_move_message", lambda message_id, target_mailbox, target_account=None: SimpleNamespace(
        message_id=message_id, moved=True, target_mailbox=target_mailbox, target_account=target_account,
    ))

    if preview:
        result = tools.apple_preview_archive_message("msg-1", archive_account="B")
        assert result.ok is True
        assert result.summary == "Move 'Project update' from Inbox to B / Archived Mail."
        assert result.execution_arguments == {"message_id": "msg-1", "archive_mailbox": None, "archive_account": "B"}
        assert result.undo_supported is False
    else:
        result = tools.apple_archive_message("msg-1", archive_account="B")
        assert (result.target_mailbox, result.target_account) == ("Archived Mail", "B")
        assert tools.apple_list_recent_actions().count == 1
    assert (state_file.read_bytes() if state_file.exists() else None) == before


@pytest.mark.parametrize("preview", [False, True])
def test_archive_account_without_archive_fails_closed(workflow_services, preview) -> None:
    state_file, responses = workflow_services
    tools.apple_update_preferences(default_archive_mailbox="Archive", default_archive_account="A")
    responses["mail_list_mailboxes"].mailboxes = [SimpleNamespace(account="A", name="Archive")]
    before = state_file.read_bytes()
    tool = tools.apple_preview_archive_message if preview else tools.apple_archive_message

    result = tool("msg-1", archive_account="B")

    assert result.ok is False
    assert result.error.error_code == "ARCHIVE_MAILBOX_NOT_FOUND"
    assert state_file.read_bytes() == before
    assert not state_file.with_name("actions.json").exists()


@pytest.mark.parametrize("existing_default", [False, True])
def test_explicit_archive_pair_records_non_undoable_move(monkeypatch, workflow_services, existing_default) -> None:
    state_file, _ = workflow_services
    if existing_default:
        tools.apple_update_preferences(default_archive_mailbox="Archive", default_archive_account="A")
    before = state_file.read_bytes() if state_file.exists() else None
    captured = []

    def move_message(message_id, target_mailbox, target_account=None):
        captured.append((message_id, target_mailbox, target_account))
        return MoveRecord(message_id=message_id, moved=True, target_mailbox=target_mailbox)

    monkeypatch.setattr(tools, "mail_move_message", move_message)
    preview = tools.apple_preview_archive_message("msg-1", archive_mailbox="Keep", archive_account="B")
    assert preview.summary == "Move 'Project update' from Inbox to B / Keep."

    result = tools.apple_archive_message(**preview.execution_arguments)
    action = state.load_action_history(state_file.with_name("actions.json"))[0]
    undo = tools.apple_undo_action(action.action_id)

    assert result.moved is True
    assert action.undo_supported is False
    assert action.undo_status == "not_supported"
    assert action.undo_arguments is None
    assert undo.ok is False
    assert undo.error.error_code == "UNDO_NOT_SUPPORTED"
    assert "cannot be undone automatically" in undo.error.message
    assert "Keep" in undo.error.message
    assert captured == [("msg-1", "Keep", "B")]
    assert (state_file.read_bytes() if state_file.exists() else None) == before


@pytest.mark.parametrize("move_fails", [False, True])
def test_archive_without_a_saved_default_stays_in_the_message_account(monkeypatch, workflow_services, move_fails) -> None:
    state_file, _ = workflow_services
    captured = []

    def move_message(message_id, target_mailbox, target_account=None):
        captured.append((target_mailbox, target_account))
        if move_fails:
            return tools.MailErrorResponse(ok=False, error_code="MOVE_FAILED", message="No.")
        return MoveRecord(message_id=message_id, moved=True, target_mailbox=target_mailbox)

    monkeypatch.setattr(tools, "mail_move_message", move_message)

    preview = tools.apple_preview_archive_message("msg-1")
    tools.apple_archive_message("msg-1")

    assert preview.summary == "Move 'Project update' from Inbox to B / Archived Mail."
    assert captured == [("Archived Mail", "B")]
    assert not state_file.exists()


@pytest.mark.parametrize("preview", [False, True])
def test_archive_never_falls_back_to_another_account(workflow_services, preview) -> None:
    _, responses = workflow_services
    responses["mail_list_mailboxes"].mailboxes = [SimpleNamespace(account="A", name="Archive")]
    tool = tools.apple_preview_archive_message if preview else tools.apple_archive_message

    result = tool("msg-1")

    assert result.ok is False
    assert result.error.error_code == "ARCHIVE_MAILBOX_NOT_FOUND"


@pytest.mark.parametrize(("saved", "expected"), [
    ({"default_archive_mailbox": "Archive", "default_archive_account": "A"}, ("Archive", "A")),
    ({"default_archive_mailbox": "Old Mail"}, ("Old Mail", None)),
    ({"default_archive_account": "A"}, ("Archive", "A")),
])
def test_archive_uses_the_default_the_user_saved(monkeypatch, workflow_services, saved, expected) -> None:
    state_file, _ = workflow_services
    tools.apple_update_preferences(**saved)
    before = state_file.read_bytes()
    captured = []

    def move_message(message_id, target_mailbox, target_account=None):
        captured.append((target_mailbox, target_account))
        return MoveRecord(message_id=message_id, moved=True, target_mailbox=target_mailbox)

    monkeypatch.setattr(tools, "mail_move_message", move_message)

    assert tools.apple_archive_message("msg-1").moved is True
    assert captured == [expected]
    assert state_file.read_bytes() == before


@pytest.mark.parametrize(("env", "arguments", "error_code"), [
    ({"APPLE_MAIL_MCP_SAFETY_PROFILE": "safe_readonly"}, {}, "SAFETY_POLICY_BLOCK"),
    ({"APPLE_MAIL_MCP_SAFETY_PROFILE": "safe_manage"}, {"archive_mailbox": "Outbox"}, "SAFETY_POLICY_BLOCK"),
    ({"APPLE_MAIL_MCP_CONFIRM_ACTIONS": "1"}, {"archive_mailbox": "Trash"}, "CONFIRMATION_UNAVAILABLE"),
])
def test_archive_preview_refuses_what_the_archive_would_refuse(monkeypatch, workflow_services, env, arguments, error_code) -> None:
    from apple_mail_mcp.tools import mail_move_message

    for name, value in env.items():
        monkeypatch.setenv(name, value)
    # The real move, on a bridge that cannot reach Mail.
    monkeypatch.setattr(tools, "mail_move_message", lambda *args, **kwargs: mail_move_message(*args, **kwargs, bridge=SimpleNamespace()))

    preview = tools.apple_preview_archive_message("msg-1", **arguments)
    archived = tools.apple_archive_message("msg-1", **arguments)

    assert preview.ok is False
    assert preview.error.error_code == error_code
    assert preview == archived


def test_saved_archive_account_scopes_default_detection(workflow_services) -> None:
    state_file, _ = workflow_services
    tools.apple_update_preferences(default_archive_account="B")

    result = tools.apple_detect_defaults(probe_apps=True)

    assert result.ok is True
    assert result.probe_status == "probed"
    assert result.count == len(result.detected)
    preferences = json.loads(state_file.read_text(encoding="utf-8"))
    assert (preferences["default_archive_mailbox"], preferences["default_archive_account"]) == ("Archived Mail", "B")


@pytest.mark.parametrize("target_id", ["list-work", "list-unknown"])
def test_explicit_reminder_preview_labels_selected_id(monkeypatch, workflow_services, target_id) -> None:
    state_file, _ = workflow_services
    tools.apple_update_preferences(default_reminder_list_id="list-default", default_reminder_list_name="Reminders")
    before = state_file.read_bytes()
    monkeypatch.setattr(tools, "reminders_create_reminder", lambda **kwargs: SimpleNamespace(
        ok=True, reminder={"reminder_id": "rem-1", "list_id": kwargs["list_id"], "title": kwargs["title"]},
    ))

    preview = tools.apple_preview_create_reminder_with_defaults("Follow up", list_id=target_id)

    assert preview.ok is True
    assert preview.summary == f"Create reminder 'Follow up' in {target_id}."
    assert preview.execution_arguments["list_id"] == target_id
    result = tools.apple_create_reminder_with_defaults(**preview.execution_arguments)
    assert result.reminder["list_id"] == target_id
    assert state_file.read_bytes() == before


@pytest.mark.parametrize("target_id", ["folder-work", "folder-unknown"])
def test_explicit_note_preview_labels_selected_id(monkeypatch, workflow_services, target_id) -> None:
    state_file, _ = workflow_services
    tools.apple_update_preferences(
        default_notes_folder_id="folder-default", default_notes_folder_name="Notes", default_notes_account_name="iCloud",
    )
    before = state_file.read_bytes()
    monkeypatch.setattr(tools, "notes_create_note", lambda **kwargs: SimpleNamespace(
        ok=True, note={"note_id": "note-1", "folder_id": kwargs["folder_id"], "title": kwargs["title"]},
    ))

    preview = tools.apple_preview_create_note_with_defaults("Reference", body_text="hello", folder_id=target_id)

    assert preview.ok is True
    assert preview.summary == f"Create note 'Reference' in {target_id}."
    assert preview.execution_arguments["folder_id"] == target_id
    result = tools.apple_create_note_with_defaults(**preview.execution_arguments)
    assert result.note["folder_id"] == target_id
    assert state_file.read_bytes() == before


def test_explicit_default_ids_keep_saved_destination_labels(workflow_services) -> None:
    state_file, _ = workflow_services
    tools.apple_update_preferences(
        default_reminder_list_id="list-default", default_reminder_list_name="Reminders",
        default_notes_folder_id="folder-default", default_notes_folder_name="Notes", default_notes_account_name="iCloud",
    )
    before = state_file.read_bytes()

    reminder = tools.apple_preview_create_reminder_with_defaults("Follow up", list_id="list-default")
    note = tools.apple_preview_create_note_with_defaults("Reference", folder_id="folder-default")

    assert reminder.summary == "Create reminder 'Follow up' in Reminders."
    assert note.summary == "Create note 'Reference' in iCloud / Notes."
    assert state_file.read_bytes() == before


@pytest.mark.parametrize("domain", ["reminder", "note"])
def test_defaulted_create_after_preview_still_persists_and_undoes(monkeypatch, workflow_services, domain) -> None:
    state_file, _ = workflow_services
    if domain == "reminder":
        preview = tools.apple_preview_create_reminder_with_defaults("Follow up")
        create_service, delete_service = "reminders_create_reminder", "reminders_delete_reminder"
        item_key, id_key, target_key, item_id, target_id = "reminder", "reminder_id", "list_id", "rem-1", "list-default"
    else:
        preview = tools.apple_preview_create_note_with_defaults("Reference", body_text="hello")
        create_service, delete_service = "notes_create_note", "notes_delete_note"
        item_key, id_key, target_key, item_id, target_id = "note", "note_id", "folder_id", "note-1", "folder-default"
    assert preview.ok is True
    assert not state_file.exists()
    monkeypatch.setattr(tools, create_service, lambda **kwargs: SimpleNamespace(
        ok=True, **{item_key: {id_key: item_id, target_key: kwargs[target_key], "title": kwargs["title"]}},
    ))
    monkeypatch.setattr(tools, delete_service, lambda **kwargs: SimpleNamespace(ok=True, deleted_id=kwargs[id_key]))

    result = getattr(tools, preview.execution_tool)(**preview.execution_arguments)
    action = tools.apple_list_recent_actions().actions[0]
    undo = tools.apple_undo_action(action.action_id)

    assert result.ok is True
    assert getattr(result, item_key)[target_key] == target_id
    preferences = json.loads(state_file.read_text(encoding="utf-8"))
    assert preferences["default_reminder_list_id" if domain == "reminder" else "default_notes_folder_id"] == target_id
    assert action.undo_tool == delete_service
    assert action.undo_arguments == {id_key: item_id}
    assert undo.ok is True
    assert undo.undo_result["deleted_id"] == item_id
    assert undo.action.undo_status == "undone"


def test_apple_archive_message_uses_detected_archive(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()

    monkeypatch.setattr(
        tools,
        "mail_list_mailboxes",
        lambda account=None: type(
            "MailboxResponse",
            (),
            {"mailboxes": [type("Mailbox", (), {"account": "iCloud", "name": "Archive"})()]},
        )(),
    )
    monkeypatch.setattr(
        tools,
        "mail_get_message",
        lambda message_id: type(
            "MessageRecord",
            (),
            {
                "message_id": message_id,
                "subject": "Project update",
                "mailbox": "Inbox",
                "account": "iCloud",
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "mail_move_message",
        lambda message_id, target_mailbox, target_account=None: type(
            "MoveRecord",
            (),
            {"message_id": message_id, "moved": True, "target_mailbox": target_mailbox},
        )(),
    )

    def fail_unrelated_default_detection():
        raise AssertionError("archive detection must not inspect unrelated Apple apps")

    monkeypatch.setattr(tools, "_pick_default_calendar", fail_unrelated_default_detection)

    result = tools.apple_archive_message("msg-1")

    assert result.moved is True
    assert result.target_mailbox == "Archive"
    preferences = tools.apple_get_preferences().preferences
    assert (preferences.default_archive_mailbox, preferences.default_archive_account) == (None, None)


def test_apple_event_collaboration_summary_counts_attendees(monkeypatch) -> None:
    monkeypatch.setattr(
        tools,
        "calendar_get_event",
        lambda event_id: type(
            "EventResponse",
            (),
            {
                "event": type(
                    "Event",
                    (),
                    {
                        "event_id": event_id,
                        "title": "Weekly sync",
                        "calendar_name": "Work",
                        "attendees": [
                            type("Attendee", (), {"model_dump": lambda self: {"email": "a@example.com", "status": "accepted"}})(),
                            type("Attendee", (), {"model_dump": lambda self: {"email": "b@example.com", "status": "pending"}})(),
                        ],
                    },
                )()
            },
        )(),
    )

    result = tools.apple_event_collaboration_summary("event-1")

    assert result.ok is True
    assert result.attendee_count == 2
    assert result.accepted_count == 1
    assert result.pending_count == 1


def test_tools_import_without_the_domain_packages_installed() -> None:
    root = Path(tools.__file__).resolve().parents[3]
    paths = [sysconfig.get_path("purelib"), str(root / "AppleMCPCommon" / "src"), str(root / "Apple-Tools-MCP" / "src")]
    code = f"import sys; sys.path[:0] = {paths!r}; import apple_agent_mcp.tools"
    completed = subprocess.run([sys.executable, "-I", "-S", "-c", code], capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr[-600:]


def test_main_uses_streamable_http_settings(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("APPLE_AGENT_MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("APPLE_AGENT_MCP_PORT", "8765")
    monkeypatch.setenv("APPLE_AGENT_MCP_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()

    captured: dict[str, object] = {}

    def fake_run(*, transport: str, **kwargs: object) -> None:
        captured["transport"] = transport
        captured.update(kwargs)
        captured["log_level"] = tools.mcp.settings.log_level

    monkeypatch.setattr(tools.mcp, "run", fake_run)

    tools.main()

    assert captured == {
        "transport": "streamable-http",
        "host": "127.0.0.1",
        "port": 8765,
        "log_level": "DEBUG",
        "stateless_http": False,
        "json_response": True,
    }


def test_resource_updates_use_current_subscription_api() -> None:
    class StubContext:
        def __init__(self) -> None:
            self.protocol_version = "2026-07-28"

            class StubSession:
                protocol_version = "2026-07-28"

            self.request_context = type("RequestContext", (), {"session": StubSession()})()
            self.updated: list[str] = []
            self.list_changed = False

        async def notify_resource_updated(self, uri: str) -> None:
            self.updated.append(uri)

        async def notify_resources_changed(self) -> None:
            self.list_changed = True

    context = StubContext()

    asyncio.run(tools._notify_apple_resource_updates(context, "apple://health", list_changed=True))

    assert context.updated == ["apple://health"]
    assert context.list_changed is True


def test_main_preserves_stateful_http_for_legacy_conformance_mode(monkeypatch, tmp_path) -> None:
    # Conformance mode installs test tools that must not persist into other tests.
    monkeypatch.setattr(tools, "mcp", tools.AppleToolsServer("Conformance test", env_prefix="APPLE_AGENT_MCP"))
    monkeypatch.setenv("APPLE_AGENT_MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("APPLE_AGENT_MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("APPLE_AGENT_MCP_PORT", "8765")
    monkeypatch.setenv("APPLE_AGENT_MCP_CONFORMANCE_MODE", "legacy")
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    captured: dict[str, object] = {}

    def fake_run(*, transport: str, **kwargs: object) -> None:
        captured["transport"] = transport
        captured.update(kwargs)

    monkeypatch.setattr(tools.mcp, "run", fake_run)
    tools.main()

    assert captured["stateless_http"] is False
    assert captured["json_response"] is False


def teardown_function() -> None:
    load_settings.cache_clear()


def test_summarize_mail_results_maps_is_read_to_unread(monkeypatch) -> None:
    from apple_mail_mcp.models import MessageSearchResponse, MessageSummary

    summary = MessageSummary(
        message_id="m1", subject="Hi", sender="a@example.com", date_received="2026-10-21",
        mailbox="Inbox", account="iCloud", is_read=False, preview="",
    )
    monkeypatch.setattr(tools, "_mail_search_messages", lambda **_: MessageSearchResponse(results=[summary], count=1))

    assert tools._mail_highlights(tools._search_highlights("*", 5), []) == [
        {"message_id": "m1", "subject": "Hi", "sender": "a@example.com", "date_received": "2026-10-21", "mailbox": "Inbox", "unread": True}
    ]


def test_summarize_mail_results_reports_mail_error(monkeypatch) -> None:
    from apple_mail_mcp.models import ErrorResponse as MailErrorResponse

    monkeypatch.setattr(tools, "_mail_search_messages", lambda **_: MailErrorResponse(ok=False, error_code="MAIL_UNAVAILABLE", message="Mail is not running."))

    assert tools._mail_highlights(tools._search_highlights("*", 5), []) == [{"error": "Mail is not running."}]


@pytest.fixture
def briefing_sources(monkeypatch):
    """Working fakes for everything the briefing and triage tools read."""
    reminders = [
        ReminderDetail(reminder_id="open", title="Open", list_id="l", list_name="L"),
        ReminderDetail(reminder_id="done", title="Done", list_id="l", list_name="L", completed=True),
    ]
    monkeypatch.setattr(tools, "calendar_list_events", lambda **kwargs: EventListResponse(events=[], count=0))
    monkeypatch.setattr(tools, "reminders_list_reminders", lambda limit, include_completed=True: ReminderListItemsResponse(
        reminders=[item for item in reminders if include_completed or not item.completed], count=0,
    ))
    monkeypatch.setattr(tools, "_mail_search_messages", lambda **_: MessageSearchResponse())
    monkeypatch.setattr(tools, "messages_list_conversations", lambda limit, offset: ConversationListResponse(conversations=[], count=0))
    for name in (
        "system_status_resource", "system_context_resource", "system_settings_resource", "calendar_events_today_resource",
        "reminders_today_resource", "messages_unread_resource", "notes_recent_resource",
    ):
        monkeypatch.setattr(tools, name, lambda: "{}")
    monkeypatch.setattr(tools, "recent_files_and_locations", lambda: ("{}", "{}"))
    monkeypatch.setattr(tools, "_health_sources", dict)


_BRIEFINGS = ["apple_generate_daily_briefing", "apple_generate_weekly_briefing", "apple_triage_communications_task"]


@pytest.mark.parametrize("tool_name", _BRIEFINGS)
def test_briefing_with_every_source_is_not_marked_incomplete(briefing_sources, tool_name) -> None:
    payload = getattr(tools, tool_name)()

    assert payload["failed_sources"] == []
    assert "ncomplete" not in payload["summary"]


def test_sources_are_read_together_but_one_app_is_never_read_twice_at_once() -> None:
    together = Barrier(2, timeout=5)
    in_notes = Lock()

    def mail() -> str:
        together.wait()  # breaks unless Notes is read at the same time
        raise RuntimeError("Mail is down")

    def notes_recent() -> str:
        with in_notes:
            together.wait()
            time.sleep(0.05)
            return "recent"

    def notes_health() -> str:
        assert in_notes.acquire(blocking=False), "two reads of Notes at once"
        in_notes.release()
        return "health"

    read = tools._read_together({"mail": mail, "notes_recent": notes_recent, "files": lambda: "files", "notes_health": notes_health})

    assert read == {
        "mail": {"ok": False, "error_code": "RuntimeError", "message": "Mail is down"},
        "notes_recent": "recent", "notes_health": "health", "files": "files",
    }


@pytest.mark.parametrize("tool_name", _BRIEFINGS)
def test_a_source_that_raises_is_named_and_the_others_are_kept(monkeypatch, briefing_sources, tool_name) -> None:
    def broken(**_):
        raise RuntimeError("Mail is down")

    monkeypatch.setattr(tools, "_mail_search_messages", broken)

    payload = getattr(tools, tool_name)()

    assert [(item["source"], item["message"]) for item in payload["failed_sources"]] == [("mail", "Mail is down")]
    assert payload.get("mail_highlights", payload.get("mail")) == [{"error": "Mail is down"}]


@pytest.mark.parametrize("tool_name", _BRIEFINGS)
def test_a_briefing_says_that_unread_mail_still_has_to_be_opened(monkeypatch, briefing_sources, tool_name) -> None:
    from apple_mail_mcp.models import MessageSummary

    mail = [MessageSummary(message_id=str(number), subject="Re: Budget", sender="", date_received="", mailbox="INBOX", account="Work", is_read=number == 3, preview="") for number in (1, 2, 3)]
    monkeypatch.setattr(tools, "_mail_search_messages", lambda **_: MessageSearchResponse(results=mail, count=3))

    assert "Open the unread ones (2) with mail_get_message" in getattr(tools, tool_name)()["summary"]
    monkeypatch.setattr(tools, "_mail_search_messages", lambda **_: MessageSearchResponse(results=mail[2:], count=1))
    assert "mail_get_message" not in getattr(tools, tool_name)()["summary"]


def test_daily_briefing_scans_recent_files_once(monkeypatch, briefing_sources) -> None:
    scans = []
    monkeypatch.setattr(tools, "recent_files_and_locations", lambda: scans.append(1) or ('{"files": []}', '{"locations": []}'))

    today = tools.apple_generate_daily_briefing()["today"]

    assert (today["files_recent"], today["files_recent_locations"], len(scans)) == ({"files": []}, {"locations": []}, 1)
    assert list(today) == sorted(today)


def test_weekly_briefing_leaves_out_completed_reminders(briefing_sources) -> None:
    payload = tools.apple_generate_weekly_briefing()

    assert [item["reminder_id"] for item in payload["reminders"]] == ["open"]


def test_weekly_briefing_names_the_sources_that_failed(monkeypatch, briefing_sources) -> None:
    def context_unavailable() -> str:
        raise RuntimeError("no context")

    monkeypatch.setattr(tools, "calendar_list_events", lambda **kwargs: tools.CalendarErrorResponse(
        error=tools.CalendarToolError(error_code="PERMISSION_DENIED", message="No Calendar access.", suggestion="Allow Calendar."),
    ))
    monkeypatch.setattr(tools, "reminders_list_reminders", lambda **kwargs: tools.RemindersErrorResponse(
        error=RemindersToolError(error_code="HELPER_FAILED", message="No Reminders."),
    ))
    monkeypatch.setattr(tools, "_mail_search_messages", lambda **_: tools.MailErrorResponse(ok=False, error_code="MAIL_DOWN", message="No Mail."))
    monkeypatch.setattr(tools, "system_context_resource", context_unavailable)

    payload = tools.apple_generate_weekly_briefing()

    assert payload["failed_sources"] == [
        {"source": "calendar", "error_code": "PERMISSION_DENIED", "message": "No Calendar access.", "suggestion": "Allow Calendar."},
        {"source": "reminders", "error_code": "HELPER_FAILED", "message": "No Reminders.", "suggestion": None},
        {"source": "mail", "error_code": "MAIL_DOWN", "message": "No Mail.", "suggestion": None},
        {"source": "system", "error_code": "RuntimeError", "message": "no context", "suggestion": None},
    ]
    assert "incomplete" in payload["summary"]
    assert "calendar, reminders, mail, system" in payload["summary"]
    assert payload["calendar_events"] == payload["reminders"] == []


def test_brief_daily_briefing_keeps_what_needs_attention_and_probes_nothing_else(monkeypatch, briefing_sources) -> None:
    def unexpected() -> str:
        raise AssertionError("read a section the short briefing leaves out")

    for name in ("_health_sources", "recent_files_and_locations", "system_settings_resource", "system_status_resource"):
        monkeypatch.setattr(tools, name, unexpected)
    people = [{"handle_id": str(number), "address": f"+1555000{number}", "display_name": "Ann" if number == 0 else None} for number in range(5)]
    chats = [{"chat_id": str(number), "guid": "g", "display_name": None, "participants": people, "unread_count": 1, "last_message_preview": "x" * 500} for number in range(30)]
    monkeypatch.setattr(tools, "messages_unread_resource", lambda: json.dumps({"conversations": chats, "count": 30}))
    monkeypatch.setattr(tools, "notes_recent_resource", lambda: json.dumps({"notes": [{"note_id": "n", "title": "T", "plaintext": "long", "capabilities": {}}], "count": 1}))
    monkeypatch.setattr(tools, "reminders_today_resource", lambda: json.dumps({"ok": False, "error_code": "HELPER_FAILED", "message": "No Reminders."}))

    payload = tools.apple_generate_daily_briefing(brief=True)

    unread = payload["today"]["messages_unread"]
    assert unread["count"] == 30 and len(unread["conversations"]) == 10
    assert unread["conversations"][0] == {"chat_id": "0", "participants": ["Ann", "+15550001", "+15550002"], "unread_count": 1, "last_message_preview": "x" * 100}
    assert payload["today"]["notes_recent"]["notes"] == [{"note_id": "n", "title": "T"}]
    assert [item["source"] for item in payload["failed_sources"]] == ["reminders"]
    assert payload["domain_health"] == {}


def test_daily_briefing_names_the_sources_that_failed(monkeypatch, briefing_sources) -> None:
    def no_calendar() -> str:
        raise RuntimeError("no calendar")

    monkeypatch.setattr(tools, "calendar_events_today_resource", no_calendar)
    monkeypatch.setattr(tools, "_mail_search_messages", lambda **_: tools.MailErrorResponse(ok=False, error_code="MAIL_DOWN", message="No Mail."))

    payload = tools.apple_generate_daily_briefing()

    assert [(item["source"], item["message"]) for item in payload["failed_sources"]] == [("calendar", "no calendar"), ("mail", "No Mail.")]
    assert "incomplete" in payload["summary"]
    assert payload["today"]["calendar_today"]["ok"] is False


def test_briefings_name_calendars_that_could_not_be_read(monkeypatch, briefing_sources) -> None:
    # SimpleNamespace: calendar event lists only gain this field in Apple-Calendar-MCP 1.4.0.
    monkeypatch.setattr(tools, "calendar_list_events", lambda **kwargs: SimpleNamespace(events=[], unread_calendars=["Work", "Family"]))
    monkeypatch.setattr(tools, "calendar_events_today_resource", lambda: json.dumps({"events": [], "unread_calendars": ["Work", "Family"]}))

    for tool in (tools.apple_generate_daily_briefing, tools.apple_generate_weekly_briefing):
        payload = tool()
        assert [item["source"] for item in payload["failed_sources"]] == ["calendar"]
        assert "Work, Family" in payload["failed_sources"][0]["message"]
        assert "incomplete" in payload["summary"]


@pytest.mark.parametrize("tool_name", _BRIEFINGS)
def test_briefings_name_the_mail_that_could_not_be_read(monkeypatch, briefing_sources, tool_name) -> None:
    gaps = [SearchGap("Work", "INBOX", "Mail did not answer in time."), SearchGap("Home", None, "No inbox was found.")]
    monkeypatch.setattr(tools, "_mail_search_messages", lambda **_: MessageSearchResponse(partial=True, not_searched=gaps))

    payload = getattr(tools, tool_name)()

    assert [(item["source"], item["error_code"]) for item in payload["failed_sources"]] == [("mail", "MAIL_PARTLY_READ")]
    message = payload["failed_sources"][0]["message"]
    assert "Work / INBOX: Mail did not answer in time." in message and "Home: No inbox was found." in message
    assert "incomplete" in payload["summary"]


def test_triage_names_the_sources_that_failed(monkeypatch, briefing_sources) -> None:
    error = {"error_code": "FULL_DISK_ACCESS", "message": "Cannot read chat.db.", "suggestion": "Grant Full Disk Access."}
    monkeypatch.setattr(tools, "messages_unread_resource", lambda: json.dumps({"ok": False, **error}))
    monkeypatch.setattr(tools, "messages_list_conversations", lambda limit, offset: tools.MessagesErrorResponse(error=tools.MessagesToolError(**error)))

    payload = tools.apple_triage_communications_task()

    assert payload["failed_sources"] == [{"source": "messages", **error}]
    assert "incomplete" in payload["summary"]
    assert payload["recent_conversations"] == []


@pytest.mark.parametrize("tool_name", _BRIEFINGS)
@pytest.mark.parametrize("mail_works", [True, False])
def test_briefing_types_keep_every_field(monkeypatch, briefing_sources, tool_name, mail_works) -> None:
    message = MessageSummary("id", "Hi", "a@example.com", "2026-01-01", "INBOX", "Work", False, "Hello")
    failure = tools.MailErrorResponse(ok=False, error_code="MAIL_DOWN", message="No Mail.")
    monkeypatch.setattr(tools, "_mail_search_messages", lambda **_: MessageSearchResponse(results=[message]) if mail_works else failure)

    result = asyncio.run(tools.mcp.call_tool(tool_name, {}))

    assert result.is_error is False
    assert result.structured_content == json.loads(result.content[0].text)
    assert len(result.structured_content["failed_sources"]) == (0 if mail_works else 1)


def test_apple_get_prompt_reports_input_required(monkeypatch) -> None:
    async def fake_get_prompt(name: str, arguments: dict[str, object] | None = None):
        return types.InputRequiredResult(
            input_requests={
                "user_context": types.ElicitRequest(
                    params=types.ElicitRequestFormParams(message="Context?", requested_schema={"type": "object", "properties": {}})
                )
            }
        )

    monkeypatch.setattr(tools.mcp, "get_prompt", fake_get_prompt)

    payload = asyncio.run(tools.apple_get_prompt("test_input_required_result_prompt"))

    assert isinstance(payload, tools.AppleErrorResponse)
    assert payload.error.error_code == "PROMPT_INPUT_REQUIRED"


def _break_history(path, how, monkeypatch) -> str:
    """Break actions.json the way a real failure would, returning the expected error code."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if how == "corrupt":
        path.write_text("{not json", encoding="utf-8")
        return "STATE_INVALID_JSON"
    if how == "not_utf8":
        path.write_bytes(b"\xff\xfe\x00")
        return "STATE_INVALID_JSON"
    if how == "wrong_shape":
        path.write_text("{}", encoding="utf-8")
        return "STATE_INVALID_SHAPE"
    if how == "too_deep":
        path.write_text("[" * 200000 + "]" * 200000, encoding="utf-8")
        return "STATE_INVALID_JSON"
    if how == "huge_number":
        path.write_text("[" + "1" * 5000 + "]", encoding="utf-8")
        return "STATE_INVALID_JSON"
    if how == "unreadable":
        path.mkdir()
        return "STATE_READ_FAILED"
    if how == "blocked":
        real_exists = Path.exists

        def exists(self, *args, **kwargs):
            if self == path:
                raise PermissionError(13, "Permission denied")
            return real_exists(self, *args, **kwargs)

        monkeypatch.setattr(Path, "exists", exists)
        return "STATE_READ_FAILED"
    if how == "unencodable":
        def dumps(value, **kwargs):
            if isinstance(value, list):
                raise RecursionError("maximum recursion depth exceeded")
            return json.dumps(value, **kwargs)

        monkeypatch.setattr(state, "json", SimpleNamespace(dumps=dumps, loads=json.loads, JSONDecodeError=json.JSONDecodeError))
        return "STATE_WRITE_FAILED"

    def fail_write(*args, **kwargs):
        raise StateStoreError("STATE_WRITE_FAILED", f"Failed to write assistant action history to '{path}'.", "Check filesystem permissions and retry.")

    monkeypatch.setattr(tools, "save_action_history", fail_write)
    return "STATE_WRITE_FAILED"


_HISTORY_FAILURES = ["corrupt", "not_utf8", "too_deep", "huge_number", "wrong_shape", "unreadable", "blocked", "unencodable", "unwritable"]


def _assert_warns_not_to_repeat(warnings, phrase, error_code) -> None:
    assert len(warnings) == 1
    assert phrase in warnings[0]
    assert error_code in warnings[0]
    assert "actions.json" in warnings[0]
    assert "retry" not in warnings[0].lower()


@pytest.fixture
def stub_sends(monkeypatch, tmp_path):
    """Route both channels to stubs and count sends, with real temporary state."""
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("Apple apps must not be reached"))
    sends: list[str] = []

    def send_message(recipient, text):
        sends.append("messages")
        return SendResponse(sent=True, recipient=recipient, text=text)

    def send_mail(to, subject="", body="", attachments=None, from_account=None):
        sends.append("mail")
        return SendRecord(subject=subject, to=to)

    monkeypatch.setattr(tools, "messages_send_message", send_message)
    monkeypatch.setattr(tools, "mail_send_message", send_mail)
    monkeypatch.setattr(
        tools,
        "_communication_plan_for",
        lambda recipient, preferred_channel=None: SimpleNamespace(recommended_channel=preferred_channel, recommended_target=recipient),
    )
    return tmp_path / "actions.json", sends


@pytest.mark.parametrize(
    ("channel", "phrase", "how"),
    [("messages", "The message was sent; do not send it again.", how) for how in _HISTORY_FAILURES]
    + [("mail", "The email was sent; do not send it again.", how) for how in ["corrupt", "unwritable"]],
)
def test_send_reports_success_when_history_cannot_be_saved(monkeypatch, stub_sends, channel, phrase, how) -> None:
    history, sends = stub_sends
    error_code = _break_history(history, how, monkeypatch)

    result = tools.apple_send_communication("alice@example.com", "hello", preferred_channel=channel)

    assert sends == [channel]
    assert result.ok is True
    assert result.channel == channel
    assert result.action_id is None
    assert result.result
    _assert_warns_not_to_repeat(result.warnings, phrase, error_code)


@pytest.mark.parametrize("channel", ["messages", "mail"])
def test_send_records_history_without_a_warning_when_it_can(stub_sends, channel) -> None:
    _, sends = stub_sends

    result = tools.apple_send_communication("alice@example.com", "hello", preferred_channel=channel)

    assert sends == [channel]
    assert result.action_id == tools.apple_list_recent_actions().actions[0].action_id
    assert result.warnings == []


def test_send_still_fails_before_sending_when_preferences_are_corrupt(stub_sends, tmp_path) -> None:
    _, sends = stub_sends
    (tmp_path / "prefs.json").write_text("{not json", encoding="utf-8")

    result = tools.apple_send_communication("alice@example.com", "hello", preferred_channel="mail")

    assert sends == []
    assert result.ok is False
    assert result.error.error_code == "STATE_INVALID_JSON"


def _reminder_response(**kwargs) -> ReminderResponse:
    return ReminderResponse(reminder=ReminderDetail(reminder_id="rem-1", title=kwargs["title"], list_id=kwargs["list_id"], list_name="Reminders"))


def _note_response(**kwargs) -> NoteResponse:
    return NoteResponse(note=NoteDetail(note_id="note-1", title=kwargs["title"], account_id="acct-1", account_name="iCloud", folder_id=kwargs["folder_id"], folder_name="Notes"))


def _counted(calls, name, result):
    def call(*args, **kwargs):
        calls.append(name)
        return result(*args, **kwargs)

    return call


@pytest.fixture
def stub_writes(monkeypatch, workflow_services):
    """Stub the archive, reminder, and note writes on top of the workflow services."""
    state_file, _ = workflow_services
    tools.apple_update_preferences(
        default_reminder_list_id="list-default", default_notes_folder_id="folder-default", default_archive_mailbox="Archive", default_archive_account="A",
    )
    calls: list[str] = []
    monkeypatch.setattr(tools, "reminders_create_reminder", _counted(calls, "reminder", _reminder_response))
    monkeypatch.setattr(tools, "notes_create_note", _counted(calls, "note", _note_response))
    monkeypatch.setattr(tools, "mail_move_message", _counted(calls, "move", lambda message_id, target_mailbox, target_account=None: MoveRecord(message_id=message_id, moved=True, target_mailbox=target_mailbox)))
    return state_file.with_name("actions.json"), calls


_FINISHED_WRITES = [
    ("apple_archive_message", {"message_id": "msg-1"}, "move", "The message was moved; do not move it again."),
    ("apple_create_reminder_with_defaults", {"title": "Follow up"}, "reminder", "The reminder was created; do not create it again."),
    ("apple_create_note_with_defaults", {"title": "Reference"}, "note", "The note was created; do not create it again."),
]


@pytest.mark.parametrize("how", _HISTORY_FAILURES)
@pytest.mark.parametrize(("tool_name", "arguments", "call", "phrase"), _FINISHED_WRITES)
def test_finished_write_reports_success_when_history_cannot_be_saved(monkeypatch, stub_writes, tool_name, arguments, call, phrase, how) -> None:
    history, calls = stub_writes
    error_code = _break_history(history, how, monkeypatch)

    result = getattr(tools, tool_name)(**arguments)

    assert calls == [call]
    assert not isinstance(result, tools.AppleErrorResponse)
    _assert_warns_not_to_repeat(result.warnings, phrase, error_code)


@pytest.mark.parametrize(("tool_name", "arguments", "call", "phrase"), _FINISHED_WRITES[:1])
def test_history_warning_reaches_mcp_clients(stub_writes, tool_name, arguments, call, phrase) -> None:
    history, calls = stub_writes
    history.write_text("{not json", encoding="utf-8")

    async def run():
        async with Client(tools.mcp) as client:
            return await client.call_tool(tool_name, arguments)

    response = asyncio.run(run())

    assert calls == [call]
    assert response.is_error is False
    _assert_warns_not_to_repeat(response.structured_content["result"]["warnings"], phrase, "STATE_INVALID_JSON")


def test_finished_write_omits_warnings_when_history_is_saved(stub_writes) -> None:
    for tool_name, arguments, _, _ in _FINISHED_WRITES:
        assert not hasattr(getattr(tools, tool_name)(**arguments), "warnings")


def test_follow_up_keeps_what_it_created_when_history_cannot_be_saved(monkeypatch, stub_writes) -> None:
    history, calls = stub_writes
    history.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(tools, "mail_get_message", lambda message_id: SimpleNamespace(
        message_id=message_id, subject="Project update", sender="alice@example.com", date_received="2026-04-01 09:00:00", to=[], cc=[], body_text="Hello",
    ))

    result = tools.apple_capture_follow_up_from_mail("msg-1")

    assert calls == ["reminder", "note"]
    assert result.reminder["reminder"]["reminder_id"] == "rem-1"
    assert result.note["note"]["note_id"] == "note-1"
    assert len(result.warnings) == 2
    assert "The reminder was created; do not create it again." in result.warnings[0]
    assert "The note was created; do not create it again." in result.warnings[1]


@pytest.fixture
def follow_up_message(monkeypatch):
    monkeypatch.setattr(tools, "mail_get_message", lambda message_id: SimpleNamespace(
        message_id=message_id, subject="Project update", sender="alice@example.com", date_received="2026-04-01 09:00:00", to=[], cc=[], body_text="Hello",
    ))


def _fail_reminder(monkeypatch) -> None:
    monkeypatch.setattr(tools, "reminders_create_reminder", lambda **kwargs: tools.RemindersErrorResponse(
        error=RemindersToolError(error_code="HELPER_FAILED", message="Reminders is unavailable.", suggestion="Open Reminders."),
    ))


def _fail_note(monkeypatch) -> None:
    monkeypatch.setattr(tools, "notes_create_note", lambda **kwargs: tools.NotesErrorResponse(
        error=NotesToolError(error_code="NOTES_FAILED", message="Notes is unavailable.", suggestion="Open Notes."),
    ))


def test_follow_up_fails_when_nothing_was_saved(monkeypatch, stub_writes, follow_up_message) -> None:
    _fail_reminder(monkeypatch)
    _fail_note(monkeypatch)

    async def run():
        async with Client(tools.mcp) as client:
            return await client.call_tool("apple_capture_follow_up_from_mail", {"message_id": "msg-1"})

    response = asyncio.run(run())

    assert response.is_error is True
    error = response.structured_content["result"]["error"]
    assert error["error_code"] == "FOLLOW_UP_NOT_SAVED"
    assert "Reminders is unavailable." in error["message"]
    assert "Notes is unavailable." in error["message"]
    assert "Open Reminders. Open Notes." in error["suggestion"]


def test_follow_up_fails_when_the_only_requested_item_was_not_saved(monkeypatch, stub_writes, follow_up_message) -> None:
    _fail_note(monkeypatch)

    result = tools.apple_capture_follow_up_from_mail("msg-1", create_reminder=False)

    assert result.ok is False
    assert result.error.error_code == "FOLLOW_UP_NOT_SAVED"


def test_follow_up_with_nothing_requested_is_an_error(stub_writes, follow_up_message) -> None:
    result = tools.apple_capture_follow_up_from_mail("msg-1", create_reminder=False, create_note=False)

    assert result.ok is False
    assert "Set create_reminder or create_note to true" in result.error.suggestion


@pytest.mark.parametrize(("fail", "saved", "missing"), [(_fail_note, "reminder", "note"), (_fail_reminder, "note", "reminder")])
def test_follow_up_labels_a_partial_result(monkeypatch, stub_writes, follow_up_message, fail, saved, missing) -> None:
    fail(monkeypatch)

    result = tools.apple_capture_follow_up_from_mail("msg-1")

    assert result.ok is True
    assert result.partial is True
    assert getattr(result, saved) is not None
    assert getattr(result, missing) is None
    assert f"The {missing} was not saved" in result.warnings[-1]
    assert f"create_{saved}=false" in result.warnings[-1]


def test_complete_follow_up_is_not_partial(stub_writes, follow_up_message) -> None:
    result = tools.apple_capture_follow_up_from_mail("msg-1")

    assert result.partial is False
    assert result.warnings == []


def test_undo_that_changed_nothing_is_not_reported_as_undone(monkeypatch, stub_writes) -> None:
    tools.apple_create_note_with_defaults(title="Plan")
    action_id = tools.apple_list_recent_actions().actions[0].action_id
    monkeypatch.setattr(tools, "notes_delete_note", lambda **kwargs: SimpleNamespace(deleted=False))

    result = tools.apple_undo_action(action_id)

    assert result.ok is False
    assert result.error.error_code == "UNDO_FAILED"
    assert tools.apple_list_recent_actions().actions[0].undo_status == "failed"


def test_undo_that_changed_nothing_never_says_undone_when_history_is_broken(monkeypatch, stub_writes) -> None:
    history, _ = stub_writes
    tools.apple_create_note_with_defaults(title="Plan")
    action_id = tools.apple_list_recent_actions().actions[0].action_id
    monkeypatch.setattr(tools, "notes_delete_note", lambda **kwargs: SimpleNamespace(deleted=False))
    _break_history(history, "unwritable", monkeypatch)

    result = tools.apple_undo_action(action_id)

    assert result.ok is False
    assert "undone" not in result.error.message


def test_undo_reports_success_when_history_cannot_be_updated(monkeypatch, stub_writes) -> None:
    history, calls = stub_writes
    tools.apple_create_note_with_defaults(title="Plan")
    action_id = tools.apple_list_recent_actions().actions[0].action_id
    monkeypatch.setattr(tools, "notes_delete_note", _counted(calls, "delete", lambda **kwargs: SimpleNamespace(deleted=True)))
    _break_history(history, "unwritable", monkeypatch)

    result = tools.apple_undo_action(action_id)

    assert calls == ["note", "delete"]
    assert result.ok is True
    assert result.action.undo_status == "undone"
    _assert_warns_not_to_repeat(result.warnings, "The action was undone; do not undo it again.", "STATE_WRITE_FAILED")


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda message_id: tools.mail_reply_message(message_id, "Thanks"), id="mail_reply_message"),
        pytest.param(lambda message_id: tools.mail_forward_message(message_id, ["x@example.com"]), id="mail_forward_message"),
        pytest.param(lambda message_id: tools.mail_reply_latest_in_thread(message_id, "Thanks"), id="mail_reply_latest_in_thread"),
    ],
)
def test_hidden_reply_or_forward_to_a_drafts_message_is_refused_without_reaching_mail(monkeypatch, call) -> None:
    # Apple-MCPs issue #110. The unified server calls the Mail package's
    # tools, so it must hand back the same refusal and start no script.
    from apple_mail_mcp import mail_bridge
    from apple_mail_mcp.mail_bridge import encode_message_id

    monkeypatch.setenv("APPLE_MAIL_MCP_SAFETY_PROFILE", "safe_manage")
    monkeypatch.setenv("APPLE_MAIL_MCP_VISIBLE_DRAFTS", "false")
    started: list[list[str]] = []
    monkeypatch.setattr(mail_bridge, "run", lambda command, **kwargs: started.append(command) or pytest.fail("Mail must not be reached"))

    result = call(encode_message_id("iCloud", "Drafts", "42"))

    assert started == []
    assert result.ok is False
    assert result.error_code == "DRAFT_SOURCE_UNSUPPORTED"
    assert "mail_compose_draft" in result.suggestion


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda: tools.mail_search_messages("invoice", limit="many"), id="mail_search_messages"),
        pytest.param(lambda: tools.mail_get_thread("id-1", limit="many"), id="mail_get_thread"),
        pytest.param(lambda: tools.mail_reply_latest_in_thread("id-1", "Thanks", limit="many"), id="mail_reply_latest_in_thread"),
        pytest.param(lambda: tools.mail_archive_thread("id-1", limit="many"), id="mail_archive_thread"),
        pytest.param(lambda: tools.messages_get_conversation("chat-1", limit="many"), id="messages_get_conversation"),
    ],
)
def test_delegated_tool_reports_a_bad_limit_as_invalid_input(monkeypatch, call) -> None:
    from apple_mail_mcp import mail_bridge
    from apple_messages_mcp import tools as messages_tools

    monkeypatch.setattr(mail_bridge, "run", lambda command, **kwargs: pytest.fail("Mail must not be reached"))
    monkeypatch.setattr(messages_tools, "_db_bridge", lambda: pytest.fail("chat.db must not be read"))

    result = call()

    assert result.ok is False
    assert getattr(result, "error", result).error_code == "INVALID_INPUT"


def test_concurrent_action_history_updates_preserve_every_record_and_fsync(monkeypatch, tmp_path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    prefs = tmp_path / "prefs.json"
    history = tmp_path / "actions.json"
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(prefs))
    load_settings.cache_clear()

    fsync_calls: list[int] = []
    real_fsync = os.fsync

    def record_fsync(fd: int) -> None:
        fsync_calls.append(fd)
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", record_fsync)

    def write_one(index: int) -> str:
        record = tools._record_action(
            "create_reminder",
            f"Created reminder {index}",
            undo_supported=True,
            undo_tool="reminders_delete_reminder",
            undo_arguments={"reminder_id": f"rem-{index}"},
            result={"reminder_id": f"rem-{index}", "list_name": "Work", "created": True},
        )
        return record.action_id

    with ThreadPoolExecutor(max_workers=8) as pool:
        recorded_ids = list(pool.map(write_one, range(24)))

    stored = state.load_action_history(history)
    assert len(stored) == 24
    assert {item.action_id for item in stored} == set(recorded_ids)
    assert history.stat().st_mode & 0o777 == 0o600
    assert len(fsync_calls) >= 24
    assert sorted(item.name for item in tmp_path.iterdir()) == ["actions.json"]


def test_action_history_minimizes_sensitive_payloads_and_redacts_legacy_records(monkeypatch, stub_sends, tmp_path) -> None:
    from apple_notes_mcp.models import NoteDetail, NoteResponse
    from apple_reminders_mcp.models import ReminderDetail, ReminderResponse

    history, _ = stub_sends
    monkeypatch.setattr(
        tools,
        "reminders_create_reminder",
        lambda **kwargs: ReminderResponse(
            reminder=ReminderDetail(
                reminder_id="rem-secret",
                title=kwargs["title"],
                list_id="list-work",
                list_name="Work",
                notes="PRIVATE_REMINDER_NOTE",
            )
        ),
    )
    monkeypatch.setattr(
        tools,
        "notes_create_note",
        lambda **kwargs: NoteResponse(
            note=NoteDetail(
                note_id="note-secret",
                title=kwargs["title"],
                account_id="acct-1",
                account_name="iCloud",
                folder_id="folder-work",
                folder_name="Work",
                body_html="<div>PRIVATE_NOTE_BODY</div>",
            )
        ),
    )

    tools.apple_send_communication("alice@example.com", "PRIVATE_MESSAGE_TEXT", preferred_channel="messages")
    tools.apple_create_reminder_with_defaults("Task", list_id="list-work", notes="PRIVATE_REMINDER_NOTE")
    tools.apple_create_note_with_defaults("Doc", folder_id="folder-work", body_text="PRIVATE_NOTE_BODY")

    raw_on_disk = history.read_text(encoding="utf-8")
    for secret in ("PRIVATE_MESSAGE_TEXT", "PRIVATE_REMINDER_NOTE", "PRIVATE_NOTE_BODY"):
        assert secret not in raw_on_disk

    legacy = [
        {
            "action_id": "legacy-msg",
            "action_type": "send_communication",
            "created_at": "2026-01-01T00:00:00Z",
            "summary": "Sent a Messages communication to +15550000000.",
            "undo_supported": False,
            "undo_status": "not_supported",
            "result": {
                "channel": "messages",
                "target": "+15550000000",
                "payload": {"sent": True, "text": "LEGACY_SECRET_TEXT", "attachment_path": "/Users/test/private.pdf"},
            },
        }
    ]
    history.write_text(json.dumps(legacy), encoding="utf-8")

    listed = tools.apple_list_recent_actions(limit=10)
    assert listed.count == 1
    serialized = json.dumps(listed.model_dump())
    assert "LEGACY_SECRET_TEXT" not in serialized
    assert "/Users/test/private.pdf" not in serialized
    assert listed.actions[0].result["channel"] == "messages"
    assert listed.actions[0].result["has_attachment"] is True


def test_list_recent_actions_enforces_current_domain_allowlists(monkeypatch, tmp_path) -> None:
    from apple_notes_mcp import config as notes_config
    from apple_reminders_mcp import config as reminders_config

    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()

    tools._record_action(
        "create_reminder",
        "Created reminder 'Work item'.",
        undo_supported=True,
        undo_tool="reminders_delete_reminder",
        undo_arguments={"reminder_id": "r1"},
        result={"reminder_id": "r1", "list_name": "Work", "created": True},
    )
    tools._record_action(
        "create_reminder",
        "Created reminder 'Private item'.",
        undo_supported=True,
        undo_tool="reminders_delete_reminder",
        undo_arguments={"reminder_id": "r2"},
        result={"reminder_id": "r2", "list_name": "Private", "created": True},
    )
    tools._record_action(
        "create_note",
        "Created note 'Private note'.",
        undo_supported=True,
        undo_tool="notes_delete_note",
        undo_arguments={"note_id": "n1"},
        result={"note_id": "n1", "account_name": "iCloud", "folder_name": "Secret", "created": True},
    )

    monkeypatch.setenv("APPLE_REMINDERS_MCP_ALLOWED_LISTS", "Work")
    monkeypatch.setenv("APPLE_NOTES_MCP_ALLOWED_FOLDERS", "Public")
    reminders_config.load_settings.cache_clear()
    notes_config.load_settings.cache_clear()
    try:
        listed = tools.apple_list_recent_actions(limit=10)
        assert [item.result.get("reminder_id") for item in listed.actions] == ["r1"]
    finally:
        monkeypatch.delenv("APPLE_REMINDERS_MCP_ALLOWED_LISTS", raising=False)
        monkeypatch.delenv("APPLE_NOTES_MCP_ALLOWED_FOLDERS", raising=False)
        reminders_config.load_settings.cache_clear()
        notes_config.load_settings.cache_clear()


def test_send_communication_rejects_control_characters_in_target(monkeypatch, stub_sends) -> None:
    _, sends = stub_sends
    result = tools.apple_send_communication("alice@example.com\x1dbob@example.com", "hello", preferred_channel="mail")
    assert result.ok is False
    assert result.error.error_code == "INVALID_INPUT"
    assert sends == []


def test_a_limit_on_duplicate_contacts_says_what_it_left_out(monkeypatch, tmp_path) -> None:
    pairs = [("Ann Smith", "+15555550100"), ("Ann Smith", "+15555550100"), ("Bo Lee", "+15555550101"), ("Bo Lee", "+15555550102")]
    _stub_address_book(monkeypatch, tmp_path, *pairs)

    everything = tools.apple_find_duplicate_contacts()
    first = tools.apple_find_duplicate_contacts(limit=1)

    assert (everything.count, everything.has_more) == (2, False)
    assert (first.count, first.has_more, first.groups) == (1, True, everything.groups[:1])


def test_suggestions_keep_what_the_search_found(monkeypatch) -> None:
    # A search can match on more than the text shown: a company, an email address, or a kind of place.
    person = ContactSummary(contact_id="1", name="Ann Lee", organization="Brightloom")
    monkeypatch.setattr(tools, "contacts_search_contacts", lambda **_: ContactListResponse(contacts=[person], count=1))
    monkeypatch.setattr(tools, "apple_maps_search_places_strict", lambda **_: SimpleNamespace(places=[SimpleNamespace(name="Corner Cafe", address="1 High St")]))

    assert tools.apple_suggest_contacts("brightloom").count == 1
    assert tools.apple_suggest_places("coffee near me").suggestions == ["Corner Cafe / 1 High St"]


def test_likely_shortcuts_share_a_word_with_the_request(monkeypatch) -> None:
    names = ["Water Plants", "Log Water", "Open Garage"]
    monkeypatch.setattr(tools, "shortcuts_list_shortcuts", lambda: SimpleNamespace(shortcuts=[SimpleNamespace(name=name) for name in names]))

    assert tools.apple_list_shortcuts_for_capability("log water intake").suggestions == ["Log Water", "Water Plants"]
    assert tools.apple_list_shortcuts_for_capability("garage").suggestions == ["Open Garage"]


def test_suggestions_say_when_an_app_could_not_be_read(monkeypatch) -> None:
    refused = tools._apple_error_response("PERMISSION_DENIED", "macOS denied access.")
    monkeypatch.setattr(tools, "calendar_list_calendars", lambda: tools.CalendarErrorResponse(error=refused.error.model_dump()))
    monkeypatch.setattr(tools, "mail_list_mailboxes", lambda: tools.MailErrorResponse(ok=False, error_code="PERMISSION_DENIED", message="macOS denied access."))

    for suggest in (tools.apple_suggest_calendars, tools.apple_suggest_mailboxes):
        assert (suggest().count, suggest().error) == (0, "macOS denied access.")
