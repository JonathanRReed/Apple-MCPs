"""Tool metadata contract for every Apple server.

Apple-Tools-MCP must expose delegated tools with exactly the metadata of the
standalone server that implements them, and every server's annotations must
follow the MCP spec definitions consistently.
"""

from __future__ import annotations

import asyncio

import jsonschema
import pytest
from mcp import types
from mcp.server.mcpserver import MCPServer

from apple_agent_mcp import tools as unified
from apple_mcp_common.server import AppleMCPServer

DISCOVERY_TOOLS = {"search_tools", "get_tool_info"}

DESTRUCTIVE_ACTIONS = {
    "delete", "send", "run", "update", "set", "remove", "move", "archive", "reply", "forward",
    "rename", "undo", "mark", "complete", "uncomplete", "control", "click", "press", "type", "choose", "tag",
}
OPEN_WORLD_ACTIONS = {"send", "reply", "forward", "run", "control", "click", "press", "type", "choose"}
READ_ONLY_ACTIONS = {
    "health", "list", "get", "search", "read", "suggest", "preview", "find", "resolve",
    "recent", "status", "build", "overview", "permission",
}


def _all_servers() -> dict[str, AppleMCPServer]:
    return {"apple": unified.mcp, **unified.STANDALONE_SERVERS}


def _list(server) -> list[types.Tool]:
    return asyncio.run(server.list_tools())


ALL_TOOLS = [(domain, tool) for domain, server in _all_servers().items() for tool in _list(server)]


def test_every_delegated_tool_matches_its_standalone_metadata() -> None:
    standalone = {tool.name: tool for domain, server in unified.STANDALONE_SERVERS.items() for tool in _list(server)}
    delegated = [tool for tool in _list(unified.mcp) if tool.name in standalone and tool.name not in DISCOVERY_TOOLS]
    assert {tool.name for tool in delegated} == {fn.__name__ for fn in unified.UNIFIED_TOOL_FUNCTIONS}
    for tool in delegated:
        source = standalone[tool.name]
        assert tool.title == source.title, tool.name
        assert tool.annotations == source.annotations, tool.name
        if tool.name in unified.DELEGATED_DESCRIPTION_OVERRIDES:
            assert tool.description == unified.DELEGATED_DESCRIPTION_OVERRIDES[tool.name]
        else:
            assert tool.description == source.description, tool.name
        source_properties = source.input_schema.get("properties", {})
        for parameter, schema in tool.input_schema.get("properties", {}).items():
            if parameter in source_properties:
                assert schema.get("description") == source_properties[parameter].get("description"), (tool.name, parameter)
        assert "Delegated Apple domain tool" not in (tool.description or "")


def _annotation_problems(tool: types.Tool) -> list[str]:
    annotations = tool.annotations
    if annotations is None or not tool.title or not tool.description:
        return ["needs annotations, a title and a description"]
    read_only, destructive, open_world = annotations.read_only_hint, annotations.destructive_hint, annotations.open_world_hint
    tokens = tool.name.split("_")
    # Spec defaults openWorldHint to true and destructiveHint to true; say it explicitly.
    rules = [
        (open_world is not None, "openWorldHint is not set"),
        (not read_only or destructive is None, "destructiveHint is meaningless when read-only"),
        (read_only or destructive is not None, "destructiveHint is not set"),
    ]
    if "preview" in tokens:
        rules.append((read_only is True, "a preview is read-only"))
    else:
        rules += [
            (not DESTRUCTIVE_ACTIONS.intersection(tokens) or (not read_only and destructive is True), "the name says destructive"),
            (not OPEN_WORLD_ACTIONS.intersection(tokens) or open_world is True, "the name says open world"),
            (len(tokens) == 1 or tokens[1] not in READ_ONLY_ACTIONS or read_only is True, "the name says read-only"),
        ]
    return [problem for kept, problem in rules if not kept]


def test_annotations_follow_spec_rules() -> None:
    assert [f"{domain}:{tool.name}: {problem}" for domain, tool in ALL_TOOLS for problem in _annotation_problems(tool)] == []


def test_every_parameter_is_described() -> None:
    assert [
        f"{domain}:{tool.name}: {name}"
        for domain, tool in ALL_TOOLS
        for name, schema in tool.input_schema.get("properties", {}).items()
        if not schema.get("description")
    ] == []


def test_tools_that_save_preferences_are_not_read_only() -> None:
    tools_by_name = {tool.name: tool for tool in _list(unified.mcp)}
    for name in ("apple_detect_defaults", "apple_detect_digest_folder"):
        assert tools_by_name[name].annotations.read_only_hint is False, name


def test_hints_cover_effects_the_name_does_not_show() -> None:
    hints = {tool.name: tool.annotations for tool in _list(unified.mcp)}
    # Opening a script or an app runs it, and the digest folder replaces the saved one.
    for name in ("apple_open_file_path", "apple_ensure_digest_folder"):
        assert hints[name].destructive_hint is True, name
    # These can reach other people: a read receipt, a change or cancellation sent to invitees,
    # or a move into Outbox, which Mail may send.
    for name in (
        "messages_mark_conversation_read", "calendar_update_event", "calendar_delete_event",
        "mail_move_message", "mail_archive_thread", "apple_archive_message",
    ):
        assert hints[name].open_world_hint is True, name
    # On a repeating reminder, a second call may complete the next occurrence.
    assert hints["reminders_complete_reminder"].idempotent_hint is False


def test_every_tool_refuses_an_unknown_argument_in_a_shape_its_schema_allows(monkeypatch) -> None:
    async def must_not_run(self, name, arguments, context=None):
        raise AssertionError(f"{name} ran with an unknown argument")

    monkeypatch.setattr(MCPServer, "call_tool", must_not_run)

    async def refuse_all() -> None:
        for domain, tool in ALL_TOOLS:
            result = await _all_servers()[domain].call_tool(tool.name, {"not_an_argument": 1})
            assert isinstance(result, types.CallToolResult) and result.is_error is True, tool.name
            assert isinstance(result.content[0], types.TextContent) and "UNKNOWN_ARGUMENT" in result.content[0].text, tool.name
            # Some clients check structured content against the schema even on an error.
            if result.structured_content is not None and tool.output_schema is not None:
                jsonschema.validate(result.structured_content, tool.output_schema)

    asyncio.run(refuse_all())


@pytest.mark.parametrize(("query", "right_tools", "within"), [
    ("text someone", {"messages_send_message", "apple_send_message_interactive", "apple_send_communication"}, 3),
    ("meeting tomorrow", {"calendar_list_events", "calendar_create_event"}, 3),
    ("remind me", {"reminders_create_reminder", "apple_create_reminder_with_defaults"}, 3),
    ("read my email", {"mail_search_messages", "mail_get_message"}, 3),
    # Second place is where this ranked before domains came from tool names.
    ("what's on my calendar", {"calendar_list_events"}, 2),
    ("when am I free this week", {"calendar_find_free_time"}, 1),
])
def test_everyday_requests_find_a_right_tool(query, right_tools, within) -> None:
    result = asyncio.run(unified.mcp.call_tool("search_tools", {"query": query, "limit": within}))

    assert isinstance(result, types.CallToolResult) and result.structured_content is not None
    names = [item["name"] for item in result.structured_content["results"]]
    assert right_tools.intersection(names), names


def test_tools_that_open_things_say_so() -> None:
    shortcuts = {tool.name: tool.annotations for tool in _list(unified.STANDALONE_SERVERS["shortcuts"])}
    files = {tool.name: tool.annotations for tool in _list(unified.STANDALONE_SERVERS["files"])}
    # Viewing a shortcut opens the Shortcuts app but changes nothing in it.
    assert shortcuts["shortcuts_view_shortcut"].read_only_hint is False
    assert shortcuts["shortcuts_view_shortcut"].destructive_hint is False
    # With full_access, opening a script or an app runs it.
    assert files["files_open_path"].destructive_hint is True


def test_every_way_to_start_an_email_says_how_to_choose_the_sending_account() -> None:
    choosing = {tool.name: tool.input_schema["properties"]["from_account"]["description"] for tool in _list(unified.mcp) if "from_account" in tool.input_schema["properties"]}

    assert {"mail_send_message", "mail_compose_draft", "apple_send_communication", "apple_preview_communication"} <= choosing.keys()
    assert [name for name, text in choosing.items() if "mail_search_messages" not in text] == []
