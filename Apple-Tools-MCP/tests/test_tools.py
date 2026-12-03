import asyncio
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import Client, types
from mcp.server.mcpserver import MCPServer

from apple_agent_mcp import state, tools
from apple_agent_mcp.config import load_settings
from apple_agent_mcp.conformance import enable_conformance_mode
from apple_agent_mcp.state import StateStoreError, save_action_history
from apple_contacts_mcp.models import (
    ContactDetail,
    ContactMethod,
    DuplicateCandidateGroup,
    DuplicateContactListResponse,
    DuplicateEvidence,
    ResolvedRecipientResponse,
)
from apple_mail_mcp.models import MoveRecord, SendRecord
from apple_messages_mcp.config import load_settings as messages_load_settings
from apple_messages_mcp.models import SendResponse
from apple_notes_mcp.models import NoteDetail, NoteResponse
from apple_reminders_mcp.models import ReminderDetail, ReminderResponse


def test_registered_tool_names_cover_core_domains() -> None:
    assert "apple_permission_guide" in tools.REGISTERED_TOOL_NAMES
    assert "apple_recheck_permissions" in tools.REGISTERED_TOOL_NAMES
    assert "apple_get_preferences" in tools.REGISTERED_TOOL_NAMES
    assert "apple_detect_defaults" in tools.REGISTERED_TOOL_NAMES
    assert "apple_update_contact_preferences" in tools.REGISTERED_TOOL_NAMES
    assert "apple_list_prompts" in tools.REGISTERED_TOOL_NAMES
    assert "apple_get_prompt" in tools.REGISTERED_TOOL_NAMES
    assert "apple_preview_communication" in tools.REGISTERED_TOOL_NAMES
    assert "apple_preview_create_reminder_with_defaults" in tools.REGISTERED_TOOL_NAMES
    assert "apple_preview_create_note_with_defaults" in tools.REGISTERED_TOOL_NAMES
    assert "apple_preview_follow_up_from_mail" in tools.REGISTERED_TOOL_NAMES
    assert "apple_send_communication" in tools.REGISTERED_TOOL_NAMES
    assert "apple_preview_archive_message" in tools.REGISTERED_TOOL_NAMES
    assert "apple_list_recent_actions" in tools.REGISTERED_TOOL_NAMES
    assert "apple_undo_action" in tools.REGISTERED_TOOL_NAMES
    assert "apple_send_message_interactive" in tools.REGISTERED_TOOL_NAMES
    assert "apple_create_event_interactive" in tools.REGISTERED_TOOL_NAMES
    assert "apple_archive_message" in tools.REGISTERED_TOOL_NAMES
    assert "apple_capture_follow_up_from_mail" in tools.REGISTERED_TOOL_NAMES
    assert "apple_maps_search_places_strict" in tools.REGISTERED_TOOL_NAMES
    assert "apple_maps_get_directions_strict" in tools.REGISTERED_TOOL_NAMES
    assert "apple_find_duplicate_contacts" in tools.REGISTERED_TOOL_NAMES
    assert "apple_prepare_unique_contact" in tools.REGISTERED_TOOL_NAMES
    assert "apple_detect_digest_folder" in tools.REGISTERED_TOOL_NAMES
    assert "apple_set_digest_folder" in tools.REGISTERED_TOOL_NAMES
    assert "apple_ensure_digest_folder" in tools.REGISTERED_TOOL_NAMES
    assert "apple_list_shortcuts_for_capability" in tools.REGISTERED_TOOL_NAMES
    assert "apple_route_or_run_shortcut" in tools.REGISTERED_TOOL_NAMES
    assert "apple_get_focus_status" in tools.REGISTERED_TOOL_NAMES
    assert "apple_get_system_context" in tools.REGISTERED_TOOL_NAMES
    assert "apple_open_file_path" in tools.REGISTERED_TOOL_NAMES
    assert "apple_reveal_in_finder" in tools.REGISTERED_TOOL_NAMES
    assert "apple_tag_file" in tools.REGISTERED_TOOL_NAMES
    assert "apple_open_application" in tools.REGISTERED_TOOL_NAMES
    assert "apple_update_system_setting" in tools.REGISTERED_TOOL_NAMES
    assert "apple_control_frontmost_app" in tools.REGISTERED_TOOL_NAMES
    assert "apple_suggest_files" in tools.REGISTERED_TOOL_NAMES
    assert "apple_suggest_running_apps" in tools.REGISTERED_TOOL_NAMES
    assert "apple_suggest_places" in tools.REGISTERED_TOOL_NAMES
    assert "files_recent_files" in tools.REGISTERED_TOOL_NAMES
    assert "system_list_running_apps" in tools.REGISTERED_TOOL_NAMES
    assert "system_get_settings_snapshot" in tools.REGISTERED_TOOL_NAMES
    assert "system_read_preference_domain" in tools.REGISTERED_TOOL_NAMES
    assert "system_set_appearance_mode" in tools.REGISTERED_TOOL_NAMES
    assert "system_set_show_hidden_files" in tools.REGISTERED_TOOL_NAMES
    assert "system_gui_click_menu_path" in tools.REGISTERED_TOOL_NAMES
    assert "system_gui_type_text" in tools.REGISTERED_TOOL_NAMES
    assert "maps_search_places" in tools.REGISTERED_TOOL_NAMES
    assert "mail_list_mailboxes" in tools.REGISTERED_TOOL_NAMES
    assert "calendar_list_events" in tools.REGISTERED_TOOL_NAMES
    assert "reminders_list_reminders" in tools.REGISTERED_TOOL_NAMES
    assert "messages_send_message" in tools.REGISTERED_TOOL_NAMES
    assert "contacts_search_contacts" in tools.REGISTERED_TOOL_NAMES
    assert "shortcuts_run_shortcut" in tools.REGISTERED_TOOL_NAMES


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


def test_all_prompts_have_descriptions() -> None:
    async def load_prompts():
        return await tools.mcp.list_prompts()

    prompts = asyncio.run(load_prompts())

    assert prompts
    assert all(prompt.description for prompt in prompts)


def test_full_tool_surface_includes_discovery_and_domain_tools() -> None:
    async def load() -> tuple[set[str], dict[str, object]]:
        tool_list = await tools.mcp.list_tools()
        info_result = await tools.mcp.call_tool("get_tool_info", {"name": "mail_list_mailboxes"})
        return {tool.name for tool in tool_list}, info_result.structured_content

    names, info = asyncio.run(load())

    assert "search_tools" in names
    assert "get_tool_info" in names
    assert "apple_health" in names
    assert "mail_list_mailboxes" in names
    assert info["ok"] is True
    assert info["name"] == "mail_list_mailboxes"


def test_conformance_mode_registers_expected_surface() -> None:
    server = MCPServer("Conformance Test Server")

    enable_conformance_mode(server)

    async def load_state():
        prompt_names = {prompt.name: prompt for prompt in await server.list_prompts()}
        resource_names = {resource.name: resource for resource in await server.list_resources()}
        tool_names = {tool.name for tool in await server.list_tools()}
        return prompt_names, resource_names, tool_names

    prompt_names, resource_names, tool_names = asyncio.run(load_state())

    assert "test_simple_prompt" in prompt_names
    assert prompt_names["test_simple_prompt"].description
    assert "conformance_static_text" in resource_names
    assert resource_names["conformance_static_text"].description
    assert "test_image_content" in tool_names
    assert "test_tool_with_progress" in tool_names
    assert "test_input_required_result_elicitation" in tool_names
    assert "test_input_required_result_sampling" in tool_names
    assert "test_input_required_result_list_roots" in tool_names
    assert "test_input_required_result_multi_round" in tool_names
    assert "test_input_required_result_prompt" in prompt_names
    assert server._lowlevel_server.cache_hints["tools/list"].ttl_ms == 0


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


def test_conformance_prompts_preserve_non_text_content() -> None:
    server = MCPServer("Conformance Test Server")

    enable_conformance_mode(server)

    async def load_prompt_messages():
        prompt_with_resource = await server.get_prompt(
            "test_prompt_with_embedded_resource",
            {"resourceUri": "test://example-resource"},
        )
        prompt_with_image = await server.get_prompt("test_prompt_with_image")
        return prompt_with_resource.messages, prompt_with_image.messages

    resource_messages, image_messages = asyncio.run(load_prompt_messages())

    assert resource_messages[0].content.type == "resource"
    assert str(resource_messages[0].content.resource.uri) == "test://example-resource"
    assert image_messages[0].content.type == "image"
    assert image_messages[0].content.mime_type == "image/png"


def test_apple_health_aggregates_domains(monkeypatch) -> None:
    monkeypatch.setattr(tools, "mail_health", lambda: {"ok": True, "server_name": "Mail"})
    monkeypatch.setattr(tools, "calendar_health", lambda: {"ok": True, "server_name": "Calendar"})
    monkeypatch.setattr(tools, "reminders_health", lambda: {"ok": True, "server_name": "Reminders"})
    monkeypatch.setattr(tools, "messages_health", lambda: {"ok": True, "server_name": "Messages"})
    monkeypatch.setattr(tools, "contacts_health", lambda: {"ok": True, "server_name": "Contacts"})
    monkeypatch.setattr(tools, "notes_health", lambda: {"ok": True, "server_name": "Notes"})
    monkeypatch.setattr(tools, "shortcuts_health", lambda: {"ok": True, "server_name": "Shortcuts"})
    monkeypatch.setattr(tools, "files_health", lambda: {"ok": True, "server_name": "Files"})
    monkeypatch.setattr(tools, "system_health", lambda: {"ok": True, "server_name": "System"})
    monkeypatch.setattr(tools, "maps_health", lambda: {"ok": True, "server_name": "Maps"})

    result = tools.apple_health()

    assert result.ok is True
    assert result.domains["contacts"]["server_name"] == "Contacts"
    assert result.domains["mail"]["server_name"] == "Mail"
    assert result.domains["shortcuts"]["server_name"] == "Shortcuts"
    assert result.domains["files"]["server_name"] == "Files"
    assert result.domains["system"]["server_name"] == "System"
    assert result.domains["maps"]["server_name"] == "Maps"


def test_apple_list_prompts_fallback(monkeypatch) -> None:
    async def fake_list_prompts():
        return [type("Prompt", (), {"name": "apple_route_request", "title": "Route", "description": "desc", "arguments": []})()]

    monkeypatch.setattr(tools.mcp, "list_prompts", fake_list_prompts)

    payload = asyncio.run(tools.apple_list_prompts())

    assert payload["ok"] is True
    assert payload["prompts"][0]["name"] == "apple_route_request"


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


def test_apple_today_resource_combines_domain_payloads(monkeypatch) -> None:
    monkeypatch.setattr(tools, "system_status_resource", lambda: json.dumps({"frontmost_app": "Mail"}))
    monkeypatch.setattr(tools, "system_context_resource", lambda: json.dumps({"focus": {"focus_supported": False}}))
    monkeypatch.setattr(tools, "system_settings_resource", lambda: json.dumps({"appearance": {"mode": "dark"}}))
    monkeypatch.setattr(tools, "calendar_events_today_resource", lambda: json.dumps({"events": [{"title": "Standup"}]}))
    monkeypatch.setattr(tools, "reminders_today_resource", lambda: json.dumps({"reminders": [{"title": "Ship"}]}))
    monkeypatch.setattr(tools, "messages_unread_resource", lambda: json.dumps({"conversations": [{"chat_id": "1"}]}))
    monkeypatch.setattr(tools, "notes_recent_resource", lambda: json.dumps({"notes": [{"title": "Prep"}]}))
    monkeypatch.setattr(tools, "files_recent_resource", lambda: json.dumps({"files": [{"path": "/tmp/a.txt"}]}))
    monkeypatch.setattr(tools, "files_recent_locations_resource", lambda: json.dumps({"locations": [{"path": "/tmp"}]}))

    payload = json.loads(tools.apple_today_resource())

    assert payload["system_status"]["frontmost_app"] == "Mail"
    assert payload["system_context"]["focus"]["focus_supported"] is False
    assert payload["calendar_today"]["events"][0]["title"] == "Standup"
    assert payload["reminders_today"]["reminders"][0]["title"] == "Ship"
    assert payload["files_recent"]["files"][0]["path"] == "/tmp/a.txt"
    assert payload["files_recent_locations"]["locations"][0]["path"] == "/tmp"


def test_apple_overview_resource_includes_files_system_and_maps(monkeypatch) -> None:
    monkeypatch.setattr(tools, "_get_preferences", lambda: {"ok": True, "preferred_communication_channel": "auto"})
    monkeypatch.setattr(
        tools,
        "_domain_health",
        lambda: {
            "mail": {"ok": True},
            "calendar": {"ok": True},
            "reminders": {"ok": True},
            "messages": {"ok": True},
            "contacts": {"ok": True},
            "notes": {"ok": True},
            "shortcuts": {"ok": True},
            "files": {"ok": True},
            "system": {"ok": True},
            "maps": {"ok": True},
        },
    )
    monkeypatch.setattr(tools, "files_recent_resource", lambda: json.dumps({"files": []}))
    monkeypatch.setattr(tools, "files_recent_locations_resource", lambda: json.dumps({"locations": []}))
    monkeypatch.setattr(tools, "system_status_resource", lambda: json.dumps({"frontmost_app": "Mail"}))
    monkeypatch.setattr(tools, "system_context_resource", lambda: json.dumps({"focus": {"focus_supported": False}}))
    monkeypatch.setattr(tools, "system_settings_resource", lambda: json.dumps({"appearance": {"mode": "dark"}}))
    monkeypatch.setattr(tools, "maps_status_resource", lambda: json.dumps({"helper_available": True}))
    monkeypatch.setattr(tools, "calendar_calendars_resource", lambda: json.dumps({"calendars": []}))
    monkeypatch.setattr(tools, "reminders_lists_resource", lambda: json.dumps({"lists": []}))
    monkeypatch.setattr(tools, "messages_recent_resource", lambda: json.dumps({"conversations": []}))
    monkeypatch.setattr(tools, "contacts_directory_resource", lambda: json.dumps({"contacts": []}))
    monkeypatch.setattr(tools, "notes_recent_resource", lambda: json.dumps({"notes": []}))
    monkeypatch.setattr(tools, "shortcuts_all_resource", lambda: json.dumps({"shortcuts": []}))
    monkeypatch.setattr(tools, "_mailboxes_resource", lambda: json.dumps({"mailboxes": []}))

    payload = json.loads(tools.apple_overview_resource())

    assert payload["health"]["files"]["ok"] is True
    assert payload["health"]["system"]["ok"] is True
    assert payload["health"]["maps"]["ok"] is True
    assert payload["resources"]["files"]["status"] == "not_probed"
    assert payload["resources"]["files_recent_locations"]["status"] == "not_probed"
    assert payload["resources"]["files_icloud_status"]["status"] == "not_probed"
    assert payload["resources"]["system"]["status"] == "not_probed"
    assert payload["resources"]["system_context"]["status"] == "not_probed"
    assert "system_settings" in payload["resources"]
    assert payload["resources"]["maps"]["helper_available"] is True


def test_apple_permission_guide_supports_files_system_and_maps() -> None:
    files_guide = tools.apple_permission_guide("files")
    system_guide = tools.apple_permission_guide("system")
    maps_guide = tools.apple_permission_guide("maps")
    all_guide = tools.apple_permission_guide("all")

    assert files_guide.domain == "files"
    assert files_guide.can_prompt_in_app is False
    assert any("allowed root" in step.lower() or "apple_files_mcp_allowed_roots" in step.lower() for step in files_guide.steps)
    assert system_guide.domain == "system"
    assert system_guide.requires_manual_system_settings is True
    assert len(system_guide.steps) > 0
    assert maps_guide.domain == "maps"
    assert maps_guide.requires_manual_system_settings is False
    assert len(maps_guide.steps) > 0
    assert all_guide.requires_manual_system_settings is True
    assert any("Accessibility" in step for step in all_guide.steps)


def test_apple_get_system_context_and_focus(monkeypatch) -> None:
    monkeypatch.setattr(
        tools,
        "system_get_focus_status",
        lambda: type(
            "Focus",
            (),
            {
                "ok": True,
                "focus_supported": False,
                "focus_active": None,
                "focus_name": None,
                "observed_at": "2026-04-02T12:00:00-05:00",
                "source": "unsupported_local_install",
                "confidence": 0.0,
                "notes": ["Unsupported"],
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "system_get_context_snapshot",
        lambda: type(
            "Context",
            (),
            {
                "ok": True,
                "observed_at": "2026-04-02T12:00:00-05:00",
                "frontmost_app": "Mail",
                "focus": type("Focus", (), {"focus_supported": False})(),
                "notification_history_supported": False,
            },
        )(),
    )

    focus = tools.apple_get_focus_status()
    context = tools.apple_get_system_context()

    assert focus.ok is True
    assert focus.focus_supported is False
    assert context.ok is True
    assert context.frontmost_app == "Mail"


def test_apple_file_wrappers(monkeypatch) -> None:
    monkeypatch.setattr(
        tools,
        "files_open_path",
        lambda path: type("Open", (), {"ok": True, "path": path, "action": "opened", "opened": True, "revealed": False, "is_icloud": False})(),
    )
    monkeypatch.setattr(
        tools,
        "files_reveal_in_finder",
        lambda path: type("Reveal", (), {"ok": True, "path": path, "action": "revealed", "opened": False, "revealed": True, "is_icloud": True})(),
    )
    monkeypatch.setattr(
        tools,
        "files_get_tags",
        lambda path: type("Tags", (), {"ok": True, "path": path, "tags": ["Work"], "count": 1, "is_icloud": False})(),
    )
    monkeypatch.setattr(
        tools,
        "files_add_tags",
        lambda path, tags: type("Tags", (), {"ok": True, "path": path, "tags": ["Work", *tags], "count": 1 + len(tags), "is_icloud": False})(),
    )

    opened = tools.apple_open_file_path("/tmp/a.txt")
    revealed = tools.apple_reveal_in_finder("/tmp/a.txt")
    tags = tools.apple_tag_file("/tmp/a.txt", action="get")
    added = tools.apple_tag_file("/tmp/a.txt", action="add", tags=["Important"])

    assert opened.ok is True
    assert opened.action == "opened"
    assert revealed.ok is True
    assert revealed.revealed is True
    assert tags.ok is True
    assert tags.tags == ["Work"]
    assert added.ok is True
    assert "Important" in added.tags


def test_aio_messages_get_conversation_schema_uses_integer_limit() -> None:
    async def load_schema():
        tool_list = await tools.mcp.list_tools()
        return next(tool.input_schema for tool in tool_list if tool.name == "messages_get_conversation")

    schema = asyncio.run(load_schema())

    assert schema["properties"]["limit"]["anyOf"] == [{"type": "integer"}, {"type": "string"}]


def test_aio_list_tools_includes_files_system_and_maps() -> None:
    async def load_tool_names():
        tool_list = await tools.mcp.list_tools()
        return {tool.name for tool in tool_list}

    tool_names = asyncio.run(load_tool_names())

    assert "files_recent_files" in tool_names
    assert "system_list_running_apps" in tool_names
    assert "system_get_settings_snapshot" in tool_names
    assert "system_set_appearance_mode" in tool_names
    assert "system_gui_list_menu_bar_items" in tool_names
    assert "apple_update_system_setting" in tool_names
    assert "apple_control_frontmost_app" in tool_names
    assert "apple_get_focus_status" in tool_names
    assert "apple_get_system_context" in tool_names
    assert "apple_open_file_path" in tool_names
    assert "apple_reveal_in_finder" in tool_names
    assert "apple_tag_file" in tool_names
    assert "apple_maps_search_places_strict" in tool_names
    assert "apple_find_duplicate_contacts" in tool_names
    assert "apple_ensure_digest_folder" in tool_names
    assert "apple_route_or_run_shortcut" in tool_names
    assert "maps_search_places" in tool_names
    assert "files_get_tags" in tool_names
    assert "files_get_icloud_status" in tool_names
    assert "system_get_focus_status" in tool_names


def test_aio_mail_send_message_schema_includes_from_account() -> None:
    async def load_schema():
        tool_list = await tools.mcp.list_tools()
        return next(tool.input_schema for tool in tool_list if tool.name == "mail_send_message")

    schema = asyncio.run(load_schema())

    assert "from_account" in schema["properties"]


def test_aio_messages_get_conversation_accepts_string_limit(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_get_conversation(chat_id: str, limit: int = 50, offset: int = 0):
        captured["chat_id"] = chat_id
        captured["limit"] = limit
        captured["offset"] = offset
        return {"ok": True}

    monkeypatch.setattr(tools, "_messages_get_conversation", fake_get_conversation)

    result = tools.messages_get_conversation("chat-guid-1", limit="3", offset="1")

    assert result == {"ok": True}
    assert captured == {"chat_id": "chat-guid-1", "limit": 3, "offset": 1}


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


def test_apple_send_message_interactive_falls_back_to_contact_email(monkeypatch) -> None:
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
                phone_count=0,
                email_count=1,
                phones=[],
                emails=[ContactMethod(label="iMessage", value="alice@example.com")],
                note="",
            ),
            recipient_kind="email",
            recipient_label="iMessage",
            recipient_value="alice@example.com",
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
    assert captured["recipient"] == "alice@example.com"
    assert captured["service_name"] is None


def test_apple_update_system_setting_dispatches(monkeypatch) -> None:
    monkeypatch.setattr(
        tools,
        "system_set_dock_autohide",
        lambda enabled: type("Resp", (), {"ok": True, "section": "dock", "setting": "autohide", "observed_value": enabled})(),
    )

    result = tools.apple_update_system_setting("dock_autohide", enabled=True)

    assert result.ok is True
    assert result.setting == "autohide"


def test_apple_control_frontmost_app_dispatches(monkeypatch) -> None:
    monkeypatch.setattr(
        tools,
        "system_gui_press_keys",
        lambda key, modifiers=None, application=None, bundle_id=None: type(
            "Resp",
            (),
            {
                "ok": True,
                "action": "press_keys",
                "application": "Mail",
                "bundle_id": "com.apple.mail",
                "process_id": 100,
                "target": key,
                "selector_type": "keystroke",
                "value": [key, *(modifiers or [])] if modifiers else key,
                "used_gui_fallback": True,
            },
        )(),
    )

    result = tools.apple_control_frontmost_app("press_keys", key="escape", modifiers=["command"], application="Mail")

    assert result.ok is True
    assert result.selector_type == "keystroke"
    assert result.used_gui_fallback is True


def test_apple_maps_search_places_strict_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(tools, "maps_health", lambda: type("Health", (), {"ok": True, "helper_available": False})())

    result = tools.apple_maps_search_places_strict("coffee")

    assert result.ok is False
    assert result.error.error_code == "MAPS_HELPER_UNAVAILABLE"


def test_apple_maps_get_directions_strict_uses_native_maps(monkeypatch) -> None:
    monkeypatch.setattr(tools, "maps_health", lambda: type("Health", (), {"ok": True, "helper_available": True})())
    monkeypatch.setattr(
        tools,
        "maps_get_directions",
        lambda origin, destination, transport="driving": type(
            "Resp",
            (),
            {
                "ok": True,
                "origin": {"name": origin},
                "destination": {"name": destination},
                "transport": transport,
                "distance_meters": 1200.0,
                "expected_travel_time_seconds": 600.0,
                "advisory_notices": [],
                "maps_url": "https://maps.apple.com",
            },
        )(),
    )

    result = tools.apple_maps_get_directions_strict("UTD", "Coffee")

    assert result.ok is True
    assert result.transport == "driving"


def test_apple_find_duplicate_contacts_delegates(monkeypatch) -> None:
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
                        evidence=[DuplicateEvidence(kind="email", value="jonathan@example.com")],
                        contacts=[],
                        merge_recommended=True,
                    )
                ],
                "count": 1,
            },
        )(),
    )

    result = tools.apple_find_duplicate_contacts()

    assert result.ok is True
    assert result.count == 1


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


def test_apple_ensure_digest_folder_creates_and_persists(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    monkeypatch.setattr(tools, "notes_list_folders", lambda limit=100, offset=0: type("Resp", (), {"ok": True, "folders": []})())
    monkeypatch.setattr(
        tools,
        "notes_list_accounts",
        lambda: type("Accounts", (), {"ok": True, "accounts": [type("Account", (), {"name": "iCloud", "upgraded": True})()]})(),
    )
    monkeypatch.setattr(
        tools,
        "notes_create_folder",
        lambda folder_name, account_name, parent_folder_id=None: type(
            "Resp",
            (),
            {
                "ok": True,
                "folder": type("Folder", (), {"folder_id": "digest-1", "name": folder_name, "account_name": account_name})(),
            },
        )(),
    )

    result = tools.apple_ensure_digest_folder()

    assert result.ok is True
    assert result.created is True
    assert result.preferences.default_digest_folder_id == "digest-1"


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
    # "Ensure" has to be safe to call twice. It used to look only for folders
    # named Digests or Digest, so a second call with a custom name made a second folder.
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
    # Notes meant for one account must not be routed into another account's folder.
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
    # The folder may be among the ones Notes failed to list. Creating it anyway made a duplicate.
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
    # Preferences and action history can hold recipients, titles and message text.
    prefs = tmp_path / "prefs.json"
    history = tmp_path / "actions.json"
    history.write_text("[]", encoding="utf-8")
    history.chmod(0o644)  # a file left by an earlier version
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(prefs))
    load_settings.cache_clear()

    with history.open(encoding="utf-8") as already_open:
        tools.apple_update_preferences(default_archive_mailbox="Archive")
        tools._record_action("create_reminder", "Created reminder 'Call Sam'.", undo_supported=False)
        # Whoever had the old readable file open does not get the new content.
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
    # The folder is made before the preference is saved. A failed save used to
    # come back as an error, which an agent answers by creating the folder again.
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

    # The retry the warning asks for, once the file is fixed, creates nothing new.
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
        lambda contact_id: type(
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
        lambda contact_id: type(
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


def test_apple_send_communication_refuses_an_attachment_outside_the_allowed_folders(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("APPLE_MESSAGES_MCP_SAFETY_MODE", "full_access")
    monkeypatch.setenv("APPLE_MESSAGES_MCP_ALLOWED_ROOTS", str(tmp_path))
    load_settings.cache_clear()
    messages_load_settings.cache_clear()
    monkeypatch.setattr(
        tools,
        "_communication_plan_for",
        lambda recipient, preferred_channel=None: SimpleNamespace(recommended_channel="messages", recommended_target="+15551234567"),
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("Messages must not be reached"))

    result = tools.apple_send_communication("+15551234567", "hello", attachments=["/etc/hosts"])

    messages_load_settings.cache_clear()
    assert result.ok is False
    assert result.error.error_code == "PATH_NOT_ALLOWED"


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


def test_apple_preview_create_reminder_with_defaults_uses_default_list(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(default_reminder_list_id="list-1", default_reminder_list_name="General")

    result = tools.apple_preview_create_reminder_with_defaults("Test reminder", due_date="2026-04-01T21:00:00-05:00")

    assert result.ok is True
    assert result.execution_tool == "apple_create_reminder_with_defaults"
    assert result.undo_supported is True
    assert "General" in result.summary


def test_apple_preview_create_note_with_defaults_uses_default_folder(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(
        default_notes_folder_id="folder-1",
        default_notes_folder_name="Notes",
        default_notes_account_name="iCloud",
    )

    result = tools.apple_preview_create_note_with_defaults("Test note", body_text="hello")

    assert result.ok is True
    assert result.execution_tool == "apple_create_note_with_defaults"
    assert result.undo_supported is True
    assert "iCloud / Notes" in result.summary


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
def test_explicit_archive_pair_preserves_defaults_and_undo(monkeypatch, workflow_services, existing_default) -> None:
    state_file, _ = workflow_services
    if existing_default:
        tools.apple_update_preferences(default_archive_mailbox="Archive", default_archive_account="A")
    before = state_file.read_bytes() if state_file.exists() else None
    captured = []

    def move_message(message_id, target_mailbox, target_account=None):
        captured.append((message_id, target_mailbox, target_account))
        return SimpleNamespace(message_id=message_id, moved=True, target_mailbox=target_mailbox, target_account=target_account)

    monkeypatch.setattr(tools, "mail_move_message", move_message)
    preview = tools.apple_preview_archive_message("msg-1", archive_mailbox="Keep", archive_account="B")
    assert preview.summary == "Move 'Project update' from Inbox to B / Keep."

    result = tools.apple_archive_message(**preview.execution_arguments)
    action = tools.apple_list_recent_actions().actions[0]
    undo = tools.apple_undo_action(action.action_id)

    assert result.moved is True
    assert undo.ok is True
    assert undo.action.undo_status == "undone"
    assert captured == [("msg-1", "Keep", "B"), ("msg-1", "Inbox", "B")]
    assert (state_file.read_bytes() if state_file.exists() else None) == before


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
    assert (preferences.default_archive_mailbox, preferences.default_archive_account) == ("Archive", "iCloud")


def test_apple_archive_message_records_undoable_action(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(default_archive_mailbox="Archive", default_archive_account="iCloud")

    captured: list[tuple[str, str, str | None]] = []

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

    def fake_move_message(message_id, target_mailbox, target_account=None):
        captured.append((message_id, target_mailbox, target_account))
        return type(
            "MoveRecord",
            (),
            {"message_id": message_id, "moved": True, "target_mailbox": target_mailbox},
        )()

    monkeypatch.setattr(tools, "mail_move_message", fake_move_message)

    tools.apple_archive_message("msg-1")
    actions = tools.apple_list_recent_actions()
    undo = tools.apple_undo_action(actions.actions[0].action_id)

    assert actions.count == 1
    assert actions.actions[0].undo_supported is True
    assert undo.ok is True
    assert undo.action.undo_status == "undone"
    assert captured == [("msg-1", "Archive", "iCloud"), ("msg-1", "Inbox", "iCloud")]


def test_apple_capture_follow_up_from_mail_uses_defaults(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(default_reminder_list_id="list-1", default_notes_folder_id="folder-1")

    monkeypatch.setattr(
        tools,
        "mail_get_message",
        lambda message_id: type(
            "MessageRecord",
            (),
            {
                "message_id": message_id,
                "subject": "Project update",
                "sender": "boss@example.com",
                "date_received": "2026-04-01 09:00:00",
                "to": ["jonathan@example.com"],
                "cc": [],
                "body_text": "Need a follow-up tomorrow.",
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "reminders_create_reminder",
        lambda title, list_id, notes=None, due_date=None, priority=0: type(
            "ReminderResponse",
            (),
            {"ok": True, "reminder": {"title": title, "list_id": list_id}},
        )(),
    )
    monkeypatch.setattr(
        tools,
        "notes_create_note",
        lambda title, folder_id, body_html=None, tags=None: type(
            "NoteResponse",
            (),
            {"ok": True, "note": {"title": title, "folder_id": folder_id}},
        )(),
    )

    result = tools.apple_capture_follow_up_from_mail("msg-1", due_date="2026-04-02T09:00:00-05:00")

    assert result.ok is True
    assert result.reminder is not None
    assert result.note is not None
    assert result.warnings == []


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


def test_notes_append_wrapper_passes_body_text(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_append(note_id, body_text=None, body_html=None):
        captured["note_id"] = note_id
        captured["body_text"] = body_text
        captured["body_html"] = body_html
        return {"ok": True}

    monkeypatch.setattr(tools, "_notes_append_to_note", fake_append)

    tools.notes_append_to_note("note-1", "hello")

    assert captured == {"note_id": "note-1", "body_text": "hello", "body_html": None}


def test_messages_send_attachment_wrapper_passes_text(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_send_attachment(recipient, file_path, text=None, service_name=None):
        captured["recipient"] = recipient
        captured["file_path"] = file_path
        captured["text"] = text
        captured["service_name"] = service_name
        return {"ok": True}

    monkeypatch.setattr(tools, "_messages_send_attachment", fake_send_attachment)

    tools.messages_send_attachment("+15551234567", "/tmp/test.png", text="hello", service_name="SMS")

    assert captured == {"recipient": "+15551234567", "file_path": "/tmp/test.png", "text": "hello", "service_name": "SMS"}


def test_tools_import_without_the_domain_packages_installed() -> None:
    # start.sh without uv installs only requirements.txt and finds the domain
    # packages through ensure_domain_paths. -S skips the editable installs here.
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


def test_main_preserves_legacy_sessions_in_current_conformance_mode(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("APPLE_AGENT_MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("APPLE_AGENT_MCP_PORT", "8765")
    monkeypatch.setenv("APPLE_AGENT_MCP_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("APPLE_AGENT_MCP_CONFORMANCE_MODE", "true")
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()

    captured: dict[str, object] = {}

    def fake_run(*, transport: str, **kwargs: object) -> None:
        captured["transport"] = transport
        captured.update(kwargs)

    monkeypatch.setattr(tools.mcp, "run", fake_run)

    tools.main()

    assert captured == {
        "transport": "streamable-http",
        "host": "127.0.0.1",
        "port": 8765,
        "stateless_http": False,
        "json_response": False,
    }


def test_main_preserves_stateful_http_for_legacy_conformance_mode(monkeypatch, tmp_path) -> None:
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


def test_apple_create_reminder_and_note_record_actions(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("APPLE_AGENT_MCP_STATE_FILE", str(tmp_path / "prefs.json"))
    load_settings.cache_clear()
    tools.apple_update_preferences(default_reminder_list_id="list-1", default_notes_folder_id="folder-1")

    monkeypatch.setattr(
        tools,
        "reminders_create_reminder",
        lambda title, list_id, notes=None, due_date=None, priority=0: type(
            "ReminderResponse",
            (),
            {
                "ok": True,
                "reminder": type(
                    "Reminder",
                    (),
                    {"reminder_id": "rem-1", "title": title},
                )(),
            },
        )(),
    )
    monkeypatch.setattr(
        tools,
        "notes_create_note",
        lambda title, folder_id, body_html=None, tags=None: type(
            "NoteResponse",
            (),
            {
                "ok": True,
                "note": type(
                    "Note",
                    (),
                    {"note_id": "note-1", "title": title},
                )(),
            },
        )(),
    )

    reminder = tools.apple_create_reminder_with_defaults("Follow up")
    note = tools.apple_create_note_with_defaults("Reference", body_text="hello")
    actions = tools.apple_list_recent_actions(limit=5)

    assert reminder.ok is True
    assert note.ok is True
    assert actions.count == 2
    assert {action.action_type for action in actions.actions} == {"create_reminder", "create_note"}


def teardown_function() -> None:
    load_settings.cache_clear()


def test_apple_permission_guide_uses_helper_guidance_for_privacy_domains() -> None:
    for domain, pane, helper in [
        ("calendar", "Calendars", "Apple Calendar MCP Helper"),
        ("reminders", "Reminders", "Apple Reminders MCP Helper"),
        ("contacts", "Contacts", "Apple Contacts MCP Helper"),
    ]:
        guide = tools.apple_permission_guide(domain)
        text = " ".join(guide.steps + guide.notes)
        assert guide.domain == domain
        assert f"System Settings > Privacy & Security > {pane}" in text
        assert f"'{helper}'" in text
        assert "tccutil reset" in text
    assert any("Apple Messages" in note for note in tools.apple_permission_guide("contacts").notes)


def test_summarize_mail_results_maps_is_read_to_unread(monkeypatch) -> None:
    from apple_mail_mcp.models import MessageSearchResponse, MessageSummary

    summary = MessageSummary(
        message_id="m1", subject="Hi", sender="a@example.com", date_received="2026-10-21",
        mailbox="Inbox", account="iCloud", is_read=False, preview="",
    )
    monkeypatch.setattr(tools, "mail_search_messages", lambda query, limit: MessageSearchResponse(results=[summary], count=1))

    assert tools._summarize_mail_results("*", 5) == [
        {"message_id": "m1", "subject": "Hi", "sender": "a@example.com", "date_received": "2026-10-21", "mailbox": "Inbox", "unread": True}
    ]


def test_summarize_mail_results_reports_mail_error(monkeypatch) -> None:
    from apple_mail_mcp.models import ErrorResponse as MailErrorResponse

    monkeypatch.setattr(tools, "mail_search_messages", lambda query, limit: MailErrorResponse(ok=False, error_code="MAIL_UNAVAILABLE", message="Mail is not running."))

    assert tools._summarize_mail_results("*", 5) == [{"error": "Mail is not running."}]


def test_completion_lists_shortcut_folder_names(monkeypatch) -> None:
    from apple_shortcuts_mcp.models import ShortcutFolderInfo, ShortcutFolderListResponse

    monkeypatch.setattr(
        tools,
        "shortcuts_list_folders",
        lambda: ShortcutFolderListResponse(folders=[ShortcutFolderInfo(folder_name="Work", shortcut_count=2)], count=1),
    )
    ref = types.ResourceTemplateReference(type="ref/resource", uri="shortcuts://folder/{folder_name}")

    completion = asyncio.run(tools.apple_completion(ref, types.CompletionArgument(name="folder_name", value=""), None))

    assert completion is not None
    assert completion.values == ["Work"]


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


def test_main_falls_back_to_info_for_unknown_log_level(monkeypatch) -> None:
    from dataclasses import replace

    from apple_agent_mcp import tools as server_tools

    calls: list[dict[str, object]] = []
    settings = replace(server_tools.load_settings(), transport="streamable-http", log_level="VERBOSE")
    monkeypatch.setattr(server_tools, "load_settings", lambda: settings)
    monkeypatch.setattr(server_tools.mcp.settings, "log_level", "INFO")
    monkeypatch.setattr(server_tools.mcp, "run", lambda **kwargs: calls.append(kwargs))

    server_tools.main()

    assert calls and calls[0]["transport"] == "streamable-http"
    assert server_tools.mcp.settings.log_level == "INFO"
    assert server_tools._mcp_log_level(" warn ") == "WARNING"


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


@pytest.mark.parametrize("how", _HISTORY_FAILURES)
@pytest.mark.parametrize(("channel", "phrase"), [("messages", "The message was sent; do not send it again."), ("mail", "The email was sent; do not send it again.")])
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


@pytest.mark.parametrize(("tool_name", "arguments", "call", "phrase"), _FINISHED_WRITES)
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


@pytest.mark.parametrize(
    ("tool_name", "arguments", "undo_tool", "undo_result"),
    [
        ("apple_create_note_with_defaults", {"title": "Plan"}, "notes_delete_note", SimpleNamespace(deleted=False)),
        ("apple_archive_message", {"message_id": "msg-1"}, "mail_move_message", SimpleNamespace(moved=False)),
    ],
)
def test_undo_that_changed_nothing_is_not_reported_as_undone(monkeypatch, stub_writes, tool_name, arguments, undo_tool, undo_result) -> None:
    getattr(tools, tool_name)(**arguments)
    action_id = tools.apple_list_recent_actions().actions[0].action_id
    monkeypatch.setattr(tools, undo_tool, lambda **kwargs: undo_result)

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
    tools.apple_archive_message("msg-1")
    action_id = tools.apple_list_recent_actions().actions[0].action_id
    _break_history(history, "unwritable", monkeypatch)

    result = tools.apple_undo_action(action_id)

    assert calls == ["move", "move"]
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
