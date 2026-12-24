from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

import pytest
from mcp import Client
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.tools import Tool
from mcp.server.mcpserver.utilities.func_metadata import ArgModelBase
from mcp.types import CallToolResult, TextContent
from pydantic import AliasChoices, BaseModel, Field, create_model

from apple_mcp_common.confirmation import confirmation_required, require_approval
from apple_mcp_common.server import AppleMCPServer, flag_failed_tool_result


class Failure(BaseModel):
    ok: Literal[False] = False
    message: str


class Success(BaseModel):
    ok: Literal[True] = True
    value: int


def _server() -> AppleMCPServer:
    server = AppleMCPServer("test")

    @server.tool(structured_output=True)
    def union_tool(fail: bool = False) -> Success | Failure:
        return Failure(message="nope") if fail else Success(value=1)

    @server.tool(structured_output=True)
    def model_tool(fail: bool = False) -> Failure:
        return Failure(message="plain")

    @server.tool(structured_output=True)
    def dict_tool(fail: bool = False) -> dict[str, object]:
        return {"ok": not fail, "nested": {"ok": False}}

    return server


def test_flag_failed_tool_result_keeps_content() -> None:
    content = [TextContent(type="text", text='{"ok": false}')]
    wrapped = CallToolResult(content=content, structured_content={"result": {"ok": False}})
    flagged = flag_failed_tool_result(wrapped, wrapped=True)
    assert flagged.is_error is True
    assert flagged.structured_content == {"result": {"ok": False}}
    assert flagged.content == content
    assert flag_failed_tool_result(wrapped, wrapped=False).is_error is False
    assert flag_failed_tool_result(CallToolResult(content=[], structured_content={"ok": True}), wrapped=False).is_error is False
    assert flag_failed_tool_result(CallToolResult(content=[]), wrapped=False).is_error is False


def test_failed_payloads_set_is_error_on_the_wire() -> None:
    async def scenario() -> None:
        async with Client(_server()) as client:
            ok = await client.call_tool("union_tool", {})
            assert ok.is_error is False
            assert ok.structured_content == {"result": {"ok": True, "value": 1}}

            failed = await client.call_tool("union_tool", {"fail": True})
            assert failed.is_error is True
            assert failed.structured_content == {"result": {"ok": False, "message": "nope"}}
            text = next(item.text for item in failed.content if isinstance(item, TextContent))
            assert json.loads(text) == {"ok": False, "message": "nope"}

            plain = await client.call_tool("model_tool", {})
            assert plain.is_error is True
            assert plain.structured_content == {"ok": False, "message": "plain"}

            assert (await client.call_tool("dict_tool", {})).is_error is False
            assert (await client.call_tool("dict_tool", {"fail": True})).is_error is True

    asyncio.run(scenario())


class NestedError(BaseModel):
    error_code: str
    message: str
    suggestion: str | None = None


class NestedFailure(BaseModel):
    ok: Literal[False] = False
    error: NestedError


@dataclass
class FlatFailure:
    ok: bool
    error_code: str
    message: str
    suggestion: str | None = None


@dataclass
class Listing:
    items: list[str] = field(default_factory=list)


def _strict_server(calls: list[str]) -> AppleMCPServer:
    server = AppleMCPServer("test")

    @server.tool(structured_output=True)
    def nested(message_id: str = "", limit: int = 1) -> Success | NestedFailure:
        calls.append("nested")
        return Success(value=limit)

    @server.tool(structured_output=True)
    def flat(message_id: str = "") -> Listing | FlatFailure:
        calls.append("flat")
        return Listing()

    @server.tool(structured_output=True)
    def success_only() -> Success:
        calls.append("success_only")
        return Success(value=1)

    @server.tool(structured_output=True)
    def approved(message_id: str = "") -> dict[str, Any]:
        calls.append("approved")
        if confirmation_required("TEST_CONFIRM", True):
            require_approval("Go ahead?", "approved", message_id=message_id)
        return {"ok": True}

    @server.tool(structured_output=True)
    def aliased(
        copy: bool = False,
        text: Annotated[str, Field(validation_alias=AliasChoices("text", "body"))] = "",
    ) -> dict[str, Any]:
        return {"ok": True, "copy": copy, "text": text}

    return server


def _refused(result: CallToolResult) -> dict[str, Any]:
    assert result.is_error is True
    return json.loads(next(item.text for item in result.content if isinstance(item, TextContent)))


def test_unknown_arguments_are_refused_before_the_tool_runs() -> None:
    calls: list[str] = []

    async def scenario() -> None:
        async with Client(_strict_server(calls)) as client:
            result = await client.call_tool("nested", {"messageId": "m1", "zzz": 1, "limit": 2})
            payload = _refused(result)
            assert payload["ok"] is False
            assert payload["error"]["error_code"] == "UNKNOWN_ARGUMENT"
            assert "'messageId', 'zzz'" in payload["error"]["message"]
            assert "Did you mean 'message_id' instead of 'messageId'?" in payload["error"]["suggestion"]
            assert "message_id, limit" in payload["error"]["suggestion"]
            assert result.structured_content == {"result": payload}

            assert (await client.call_tool("nested", {"limit": 2})).is_error is False

    asyncio.run(scenario())
    assert calls == ["nested"]


def test_unknown_argument_error_uses_the_shape_the_tool_declares() -> None:
    calls: list[str] = []

    async def scenario() -> None:
        async with Client(_strict_server(calls)) as client:
            flat = await client.call_tool("flat", {"zzz": 1})
            assert _refused(flat)["error_code"] == "UNKNOWN_ARGUMENT"
            assert flat.structured_content == {"result": _refused(flat)}

            # The output schema has no error shape, so only the text can carry the error.
            success_only = await client.call_tool("success_only", {"zzz": 1})
            assert "takes no arguments" in _refused(success_only)["error"]["suggestion"]
            assert success_only.structured_content is None

    asyncio.run(scenario())
    assert calls == []


def test_arguments_that_clients_add_themselves_are_ignored() -> None:
    calls: list[str] = []
    n8n = {"sessionId": "s", "action": "sendMessage", "chatInput": "hi", "toolCallId": "t"}

    async def scenario() -> None:
        async with Client(_strict_server(calls)) as client:
            assert (await client.call_tool("nested", {"limit": 2, **n8n})).is_error is False
            assert (await client.call_tool("success_only", {"random_string": "x"})).is_error is False
            refused = _refused(await client.call_tool("nested", {"zzz": 1, **n8n}))
            assert refused["error"]["message"].endswith("does not accept: 'zzz'.")

    asyncio.run(scenario())
    assert calls == ["nested", "success_only"]


@pytest.mark.parametrize("mode", ["legacy", "auto"])
def test_unknown_arguments_are_refused_before_asking_for_confirmation(mode) -> None:
    calls: list[str] = []
    asked: list[str] = []

    async def answer(context, params):
        asked.append(params.message)
        raise AssertionError("must not ask")

    async def scenario() -> None:
        async with Client(_strict_server(calls), mode=mode, elicitation_callback=answer) as client:
            assert _refused(await client.call_tool("approved", {"zzz": 1}))["error"]["error_code"] == "UNKNOWN_ARGUMENT"

    asyncio.run(scenario())
    assert calls == asked == []


def test_declared_aliases_are_accepted() -> None:
    server = _strict_server([])

    async def scenario() -> None:
        result = await server.call_tool("aliased", {"copy": True, "body": "hi"})
        assert isinstance(result, CallToolResult)
        assert result.structured_content == {"ok": True, "copy": True, "text": "hi"}
        refused = await server.call_tool("aliased", {"field_copy": True})
        assert isinstance(refused, CallToolResult)
        assert "copy, text, body" in _refused(refused)["error"]["suggestion"]

    asyncio.run(scenario())


def test_tools_that_accept_any_argument_are_not_restricted() -> None:
    server = _strict_server([])
    tool = server._tool_manager.get_tool("nested")
    assert tool is not None

    tool.fn_metadata.arg_model = create_model("Open", __base__=ArgModelBase, __cls_kwargs__={"extra": "allow"}, limit=(int, 1))

    result = asyncio.run(server.call_tool("nested", {"zzz": 1}))

    assert isinstance(result, CallToolResult)
    assert result.is_error is False


def test_lists_can_be_cached_but_resource_contents_cannot() -> None:
    server = AppleMCPServer("cache")

    @server.resource("test://live")
    def live() -> str:
        return "now"

    async def scenario() -> None:
        async with Client(server) as client:
            for listed in (
                await client.list_tools(),
                await client.list_prompts(),
                await client.list_resources(),
                await client.list_resource_templates(),
            ):
                assert (listed.ttl_ms, listed.cache_scope) == (300_000, "private")
            assert (await client.read_resource("test://live")).ttl_ms == 0

    asyncio.run(scenario())


def test_a_list_changed_notification_ends_the_cached_list_early() -> None:
    server = AppleMCPServer("changing")

    def added() -> str:
        return "added"

    @server.tool()
    def add_quietly() -> str:
        server.add_tool(added, name="added")
        return "ok"

    @server.tool()
    async def announce(ctx: Context) -> str:
        await ctx.notify_tools_changed()
        return "ok"

    async def scenario() -> None:
        async with Client(server) as client, client.listen(tools_list_changed=True) as changes:
            async def names() -> set[str]:
                return {tool.name for tool in (await client.list_tools()).tools}

            before = await names()
            await client.call_tool("add_quietly", {})
            assert await names() == before
            await client.call_tool("announce", {})
            await anext(aiter(changes))
            assert await names() == before | {"added"}

    asyncio.run(scenario())


def test_recorded_schemas_are_listed_without_building_the_tool_but_calls_still_check_arguments(tmp_path, monkeypatch) -> None:
    built = []
    build = Tool.from_function
    monkeypatch.setattr(Tool, "from_function", lambda fn, **options: built.append(options["name"]) or build(fn, **options))
    schemas = tmp_path / "schemas.json"
    schemas.write_text(json.dumps({"double": [{"recorded": "input"}, {"recorded": "output"}]}))
    server = AppleMCPServer("Test", schemas=schemas)

    @server.tool(description="Double a number.")
    def double(value: int) -> dict[str, int]:
        return {"value": value * 2}

    @server.tool()
    def not_recorded(value: int) -> dict[str, int]:
        return {"value": value}

    listed = {tool.name: tool for tool in asyncio.run(server.list_tools())}
    assert built == ["not_recorded"]
    assert (listed["double"].input_schema, listed["double"].output_schema) == ({"recorded": "input"}, {"recorded": "output"})
    assert listed["not_recorded"].input_schema["required"] == ["value"]

    result = asyncio.run(server.call_tool("double", {"value": "4"}))
    assert isinstance(result, CallToolResult) and result.structured_content == {"value": 8}
    with pytest.raises(ToolError, match="valid integer"):
        asyncio.run(server.call_tool("double", {"value": "four"}))


def test_a_tool_option_that_a_later_sdk_adds_reaches_the_built_tool(monkeypatch) -> None:
    build, received = Tool.from_function, []
    monkeypatch.setattr(Tool, "from_function", lambda fn, *, later=None, **options: received.append(later) or build(fn, **options))
    server = AppleMCPServer("Test")
    server.add_tool(lambda: None, name="new", later="kept")

    assert [tool.name for tool in asyncio.run(server.list_tools())] == ["new"]
    assert received == ["kept"]
