from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from mcp import Client
from mcp.types import ElicitResult, ToolAnnotations

from apple_agent_mcp import tools
from apple_agent_mcp.config import TOOL_LIST_APPS
from apple_agent_mcp.tool_list import AppleToolsServer
from apple_mcp_common.confirmation import confirmation_required, require_approval
from apple_mcp_common.discovery import install_search_first_discovery


def _server(setting: str) -> tuple[AppleToolsServer, list[str]]:
    server = AppleToolsServer("test", instructions="Base.")
    ran: list[str] = []

    @server.tool(annotations=ToolAnnotations(read_only_hint=True), structured_output=True)
    def calendar_list_events(day: str) -> dict[str, Any]:
        ran.append(day)
        return {"ok": True, "day": day}

    @server.tool(annotations=ToolAnnotations(destructive_hint=True), structured_output=True)
    def mail_send(to: str) -> dict[str, Any]:
        if confirmation_required("TEST_CONFIRM", True):
            require_approval("Send?", "send", to=to)
        ran.append(to)
        return {"ok": True}

    @server.tool(annotations=ToolAnnotations(read_only_hint=True), structured_output=True)
    def apple_health() -> dict[str, Any]:
        return {"ok": True}

    install_search_first_discovery(server, server_name="test", domain="apple", list_all_tools=server.catalog)
    server.shorten_tool_list(setting)
    return server, ran


def _names(server: AppleToolsServer) -> set[str]:
    return {tool.name for tool in asyncio.run(server.list_tools())}


ALWAYS = {"apple_health", "search_tools", "get_tool_info"}
ALL = {"calendar_list_events", "mail_send", *ALWAYS}


@pytest.mark.parametrize(
    ("setting", "listed", "effective", "understood"),
    [
        ("all", ALL, "all", True),
        ("", ALL, "all", True),
        ("calendar, typo", ALL, "all", False),
        ("search,calendar", ALL, "all", False),
        ("Calendar", {"calendar_list_events", *ALWAYS}, "calendar", True),
        ("mail, calendar", ALL, "calendar,mail", True),
        ("search", {"apple_run_read_tool", "apple_run_tool", *ALWAYS}, "search", True),
    ],
)
def test_the_setting_decides_which_tools_are_listed(setting, listed, effective, understood) -> None:
    server, _ = _server(setting)
    assert _names(server) == listed
    assert server.tool_list == effective
    assert ("every tool is listed" in (server.tool_list_warning or "")) == (not understood)
    assert "typo" not in (server.tool_list_warning or "")
    assert ("search_tools" in (server.instructions or "")) == (setting == "search")
    result = asyncio.run(server.call_tool("search_tools", {"query": "send mail"}))
    found = {item["name"] for item in result.structured_content["results"]}
    assert ("mail_send" in found) == (setting != "Calendar")
    assert not found & {"apple_run_tool", "apple_run_read_tool"}
    # A name that is not listed still works.
    assert asyncio.run(server.call_tool("calendar_list_events", {"day": "mon"})).structured_content["ok"] is True


@pytest.mark.parametrize("arguments", [{"day": "mon"}, '{"day": "mon"}'])
@pytest.mark.parametrize("runner", ["apple_run_read_tool", "apple_run_tool"])
def test_a_named_tool_runs_with_its_own_checks(runner, arguments) -> None:
    server, ran = _server("search")

    async def scenario() -> None:
        async with Client(server) as client:
            result = await client.call_tool(runner, {"name": "calendar_list_events", "arguments": arguments})
            assert result.structured_content == {"ok": True, "day": "mon"}
            wrong = await client.call_tool(runner, {"name": "calendar_list_events", "arguments": {"date": "mon"}})
            assert wrong.is_error and "UNKNOWN_ARGUMENT" in wrong.content[0].text

    asyncio.run(scenario())
    assert ran == ["mon"]


def test_fields_a_client_adds_are_ignored_unless_the_tool_needs_them() -> None:
    server, _ = _server("search")
    asked: list[str] = []

    @server.tool(name="music_get", description="Get music.", annotations=ToolAnnotations(read_only_hint=True))
    def music_get(action: str) -> dict:
        asked.append(action)
        return {"ok": True}

    added = {"sessionId": "s", "action": "sendMessage", "chatInput": "hi", "toolCallId": "t"}
    assert not asyncio.run(server.call_tool("apple_run_read_tool", {"name": "calendar_list_events", "arguments": {"day": "mon"}, **added})).is_error
    assert not asyncio.run(server.call_tool("apple_run_read_tool", {"name": "music_get", "arguments": {"action": "play"}, **added})).is_error
    refused = asyncio.run(server.call_tool("apple_run_read_tool", {"name": "music_get", "action": "play"}))
    assert refused.is_error and '"action": ...' in refused.content[0].text.replace("\\", "")
    assert asked == ["play"]


@pytest.mark.parametrize(
    ("runner", "arguments", "code", "fix"),
    [
        ("apple_run_read_tool", {"name": "mail_send", "arguments": {"to": "a"}}, "NOT_READ_ONLY", "Run it with apple_run_tool."),
        ("apple_run_tool", {"name": "nope"}, "UNKNOWN_TOOL", "Use search_tools"),
        ("apple_run_read_tool", {"name": "calendar_list"}, "UNKNOWN_TOOL", "Closest names: calendar_list_events"),
        ("apple_run_tool", {"name": "apple_run_tool", "arguments": {"name": "mail_send"}}, "UNKNOWN_TOOL", "search_tools"),
        ("apple_run_tool", {}, "UNKNOWN_TOOL", "Use search_tools"),
        ("apple_run_tool", {"name": "mail_send", "to": "a"}, "INVALID_ARGUMENTS", 'apple_run_tool again with {"name": "mail_send", "arguments": {"to": ...}}'),
        ("apple_run_tool", {"name": "mail_send", "arguments": "to a"}, "INVALID_ARGUMENTS", '"arguments": {...}'),
    ],
)
def test_a_wrong_run_request_does_nothing_and_says_how_to_fix_it(runner, arguments, code, fix) -> None:
    server, ran = _server("search")
    result = asyncio.run(server.call_tool(runner, arguments))
    error = json.loads(result.content[0].text)["error"]
    assert result.is_error and error["error_code"] == code and fix in error["suggestion"]
    assert ran == []


@pytest.mark.parametrize("approve", [True, False])
def test_confirmation_still_applies(approve) -> None:
    server, ran = _server("search")

    async def answer(_context, _params) -> ElicitResult:
        return ElicitResult(action="accept", content={"confirm": approve})

    async def scenario() -> None:
        async with Client(server, elicitation_callback=answer) as client:
            await client.call_tool("apple_run_tool", {"name": "mail_send", "arguments": {"to": "a"}})

    asyncio.run(scenario())
    assert ran == (["a"] if approve else [])


@pytest.mark.parametrize(
    ("query", "best"),
    [("unread mail", "mail_search_messages"), ("unread messages", "messages_list_conversations"), ("send group message", "messages_reply_in_conversation"), ("send message", "messages_send_message")],
)
def test_everyday_words_find_the_right_tool(query, best) -> None:
    results = asyncio.run(tools.mcp.call_tool("search_tools", {"query": query})).structured_content["results"]
    assert results[0]["name"] == best


def test_every_tool_belongs_to_an_app_that_can_be_listed() -> None:
    names = {tool.name for tool in tools.mcp._tool_manager.list_tools()} - {"search_tools", "get_tool_info"}
    assert {name.split("_", 1)[0] for name in names} == set(TOOL_LIST_APPS)


@pytest.mark.parametrize(("setting", "effective"), [("mail", "mail"), ("mial", "all")])
def test_health_reports_the_tool_list(monkeypatch, setting, effective) -> None:
    server = AppleToolsServer("test")
    server.shorten_tool_list(setting)
    monkeypatch.setattr(tools, "mcp", server)
    monkeypatch.setattr(tools, "_domain_health", dict)
    health = tools.apple_health()
    assert health.tool_list == effective
    assert (health.tool_list_warning is None) == (setting == effective)
