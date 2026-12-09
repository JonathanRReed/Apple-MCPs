import asyncio
from typing import Any

import pytest
from mcp import Client, types
from mcp.client.session import ClientSession

from apple_agent_mcp import tools
from apple_agent_mcp.models import AssistantPreferences
from apple_calendar_mcp.models import EventDetail, EventResponse
from apple_messages_mcp.models import SendResponse


@pytest.fixture(params=["messages", "calendar"])
def interactive_tool(request, monkeypatch):
    writes = []

    def send_message(**fields):
        writes.append(fields)
        return SendResponse(sent=True, **fields)

    def create_event(**fields):
        writes.append(fields)
        return EventResponse(event=EventDetail(
            event_id="event-1", calendar_name="Work", calendar_id=fields["calendar_id"],
            title=fields["title"], start=fields["start_iso"], end=fields["end_iso"],
            all_day=fields["all_day"], notes=fields["notes"], location=fields["location"],
        ))

    monkeypatch.setattr(tools, "messages_send_message", send_message)
    monkeypatch.setattr(tools, "calendar_create_event", create_event)
    monkeypatch.setattr(tools, "_get_preferences", AssistantPreferences)
    if request.param == "messages":
        fields = {"recipient": "+15551234567", "text": "Hello"}
        return "apple_send_message_interactive", {"recipient": fields["recipient"]}, fields, writes
    fields = {
        "title": "Planning",
        "start_iso": "2026-04-07T18:00:00Z",
        "end_iso": "2026-04-07T19:00:00Z",
        "calendar_id": "work",
    }
    return "apple_create_event_interactive", {k: v for k, v in fields.items() if k != "title"}, fields, writes


@pytest.mark.parametrize("action", ["accept", "decline", "cancel"])
def test_interactive_tool_asks_clients_with_forms(interactive_tool, action) -> None:
    name, arguments, fields, writes = interactive_tool

    async def run(mode: str):
        asked = []
        writes.clear()

        async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
            assert not writes
            asked.append(params)
            return types.ElicitResult(action=action, content=fields if action == "accept" else None)

        async with Client(tools.mcp, mode=mode, elicitation_callback=answer) as client:
            result = await client.call_tool(name, arguments)

        assert len(asked) == 1
        payload = result.structured_content["result"]
        if action == "accept":
            assert payload["ok"] is True
            assert len(writes) == 1
            assert {key: writes[0][key] for key in fields} == fields
        else:
            assert payload["error"]["error_code"] == "USER_CANCELLED"
            assert not writes

    for mode in ("legacy", "auto"):
        asyncio.run(run(mode))


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("url_only", [False, True], ids=["no-elicitation", "url-only"])
def test_interactive_tool_returns_missing_input_without_forms(interactive_tool, mode, url_only, monkeypatch) -> None:
    name, arguments, _, writes = interactive_tool
    asked = []
    build_capabilities = ClientSession._build_capabilities

    def capabilities(session: ClientSession, version: str) -> types.ClientCapabilities:
        result = build_capabilities(session, version)
        result.elicitation = types.ElicitationCapability(url=types.UrlElicitationCapability()) if url_only else None
        return result

    async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        asked.append(params)
        return types.ElicitResult(action="decline")

    async def run():
        async with Client(tools.mcp, mode=mode, elicitation_callback=answer) as client:
            return await client.call_tool(name, arguments)

    monkeypatch.setattr(ClientSession, "_build_capabilities", capabilities)
    result = asyncio.run(run())

    assert not asked
    assert result.structured_content["result"]["error"]["error_code"] == "MISSING_INPUT"
    assert not writes
