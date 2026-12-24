from __future__ import annotations

import asyncio
import json
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import InputRequiredResult

from apple_mcp_common.prompt_tools import install_prompt_tools


def _server() -> MCPServer:
    mcp = MCPServer("Test")

    @mcp.prompt(name="plan", title="Plan")
    def plan(topic: str) -> str:
        return f"Plan {topic}."

    @mcp.prompt(name="ask")
    def ask() -> InputRequiredResult:
        return InputRequiredResult(input_requests={}, request_state="waiting")

    install_prompt_tools(mcp, domain="files")
    return mcp


def _call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = asyncio.run(_server().call_tool(name, arguments))
    # The typed result must keep every field that the text carries.
    assert result.structured_content == json.loads(result.content[0].text)
    return result.structured_content


def test_prompts_can_be_listed_and_rendered_through_tools() -> None:
    listed = _call("files_list_prompts", {})
    assert listed["count"] == 2
    assert listed["prompts"][0] == {"name": "plan", "title": "Plan", "description": ""}

    rendered = _call("files_get_prompt", {"name": "plan", "arguments_json": '{"topic": "taxes"}'})
    assert rendered["ok"] is True
    assert rendered["message_count"] == 1
    assert rendered["messages"][0]["role"] == "user"
    assert rendered["messages"][0]["content"]["text"] == "Plan taxes."


def test_a_prompt_that_needs_client_input_is_reported() -> None:
    result = _call("files_get_prompt", {"name": "ask"})
    assert result["ok"] is False
    assert result["error"]["error_code"] == "PROMPT_INPUT_REQUIRED"
