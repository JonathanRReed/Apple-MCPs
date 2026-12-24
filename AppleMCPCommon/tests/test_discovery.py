from __future__ import annotations

import asyncio
import json
from typing import Annotated, Literal

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from apple_mcp_common.discovery import install_search_first_discovery


def test_install_search_first_discovery_exposes_full_tool_list() -> None:
    mcp = MCPServer("Test")

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True), structured_output=True)
    def test_health() -> dict[str, bool]:
        return {"ok": True}

    @mcp.tool(structured_output=True)
    def test_write(value: str) -> dict[str, str]:
        return {"value": value}

    discovery = install_search_first_discovery(
        mcp,
        server_name="Test",
        domain="files",
    )

    async def load() -> tuple[set[str], dict[str, object]]:
        tools = await mcp.list_tools()
        info_result = await mcp.call_tool("get_tool_info", {"name": "test_write"})
        return {tool.name for tool in tools}, info_result.structured_content

    tool_names, info = asyncio.run(load())

    assert tool_names == {"get_tool_info", "search_tools", "test_health", "test_write"}
    assert info["ok"] is True
    assert info["name"] == "test_write"
    assert discovery.server_name == "Test"


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("search_tools", {"query": "write", "mode": "compact"}),
        ("search_tools", {"query": "write", "mode": "full"}),
        ("get_tool_info", {"name": "test_write"}),
        ("get_tool_info", {"name": "test_write", "include_schema": False, "include_examples": False}),
        ("get_tool_info", {"name": "missing"}),
    ],
)
def test_discovery_types_keep_every_field(tool: str, arguments: dict[str, object]) -> None:
    mcp = MCPServer("Test")

    @mcp.tool(structured_output=True)
    def test_write(value: str) -> dict[str, str]:
        return {"value": value}

    install_search_first_discovery(mcp, server_name="Test", domain="files")
    result = asyncio.run(mcp.call_tool(tool, arguments))

    assert result.structured_content == json.loads(result.content[0].text)


def test_search_tools_returns_ranked_results() -> None:
    mcp = MCPServer("Test")

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True), structured_output=True)
    def files_search_files(query: str) -> dict[str, str]:
        return {"query": query}

    install_search_first_discovery(mcp, server_name="Test", domain="files")

    async def run_search() -> dict[str, object]:
        result = await mcp.call_tool("search_tools", {"query": "document", "limit": 3})
        return result.structured_content

    payload = asyncio.run(run_search())

    assert payload["ok"] is True
    assert payload["results"][0]["name"] == "files_search_files"


def test_search_tools_prefers_exact_domain_primitive() -> None:
    mcp = MCPServer("Test")

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True), structured_output=True)
    def mail_list_mailboxes() -> dict[str, bool]:
        return {"ok": True}

    @mcp.tool(annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True), structured_output=True)
    def apple_suggest_mailboxes() -> dict[str, bool]:
        return {"ok": True}

    @mcp.tool(structured_output=True)
    def apple_preview_follow_up_from_mail() -> dict[str, bool]:
        return {"ok": True}

    install_search_first_discovery(mcp, server_name="Test", domain="apple")

    async def run_search() -> dict[str, object]:
        result = await mcp.call_tool("search_tools", {"query": "email mailbox", "limit": 3})
        return result.structured_content

    payload = asyncio.run(run_search())

    assert payload["ok"] is True
    assert payload["results"][0]["name"] == "mail_list_mailboxes"


def test_unified_catalog_takes_each_domain_from_the_tool_name() -> None:
    mcp = MCPServer("Test")

    @mcp.tool(structured_output=True)
    def mail_get_message() -> dict[str, bool]:
        return {"ok": True}

    @mcp.tool(structured_output=True)
    def apple_overview() -> dict[str, bool]:
        return {"ok": True}

    discovery = install_search_first_discovery(mcp, server_name="Test", domain="apple")
    catalog = asyncio.run(discovery.catalog_entries())
    domains = {entry["name"]: entry["domain"] for entry in catalog}

    assert domains["mail_get_message"] == "mail"
    assert domains["apple_overview"] == "apple"

    def names(domain_tag: str) -> set[str]:
        return {item["name"] for item in discovery.search_catalog(query="", catalog=catalog, limit=10, domain_tags=[domain_tag], mode="compact")}

    assert names("mail") == {"mail_get_message"}
    # The server's own domain still covers every tool, as it did before.
    assert names("apple") == {"mail_get_message", "apple_overview"}


def test_search_ignores_filler_words_unless_nothing_else_is_left() -> None:
    mcp = MCPServer("Test")

    @mcp.tool(structured_output=True)
    def files_rename_item(name: str) -> dict[str, bool]:
        """Rename one item in some folder."""
        return {"ok": True}

    @mcp.tool(structured_output=True)
    def files_someone_me_my() -> dict[str, bool]:
        return {"ok": True}

    discovery = install_search_first_discovery(mcp, server_name="Test", domain="files")
    catalog = asyncio.run(discovery.catalog_entries())

    def scores(query: str) -> dict[str, float]:
        results = discovery.search_catalog(query=query, catalog=catalog, limit=5, domain_tags=None, mode="compact")
        return {item["name"]: item["score"] for item in results}

    assert scores("someone rename it for me")["files_rename_item"] == scores("for me, rename")["files_rename_item"]
    assert "files_someone_me_my" not in scores("rename for me")
    assert "files_someone_me_my" in scores("someone")


def test_the_first_results_describe_every_argument_and_its_allowed_values() -> None:
    mcp = MCPServer("Test")

    def write(
        a: int, b: int, c: int, d: int, e: int, f: int, g: int, mode: Literal["add", "replace"] | None = None,
        folder: Annotated[str, Field(description="Folder name, such as Archive.")] = "",
    ) -> dict[str, bool]:
        return {"ok": True}

    for number in range(5):
        mcp.add_tool(write, name=f"files_write_{number}", structured_output=True)
    install_search_first_discovery(mcp, server_name="Test", domain="files")

    results = asyncio.run(mcp.call_tool("search_tools", {"query": "write"})).structured_content["results"]

    assert results[0]["argument_summary"][-2:] == ['mode: string (optional) one of "add", "replace"', "folder: string (optional) - Folder name, such as Archive."]
    assert results[-1]["argument_summary"][-2:] == ['mode: string (optional) one of "add", "replace"', "folder: string (optional)"]


def test_each_part_of_a_query_that_names_several_apps_finds_its_own_tool() -> None:
    mcp = MCPServer("Test")

    def tool() -> dict[str, bool]:
        return {"ok": True}

    for name in ("calendar_list_events", "calendar_get_event", "calendar_search_events", "notes_search_notes", "notes_create_note"):
        mcp.add_tool(tool, name=name, structured_output=True)
    install_search_first_discovery(mcp, server_name="Test", domain="apple")

    def names(query: str) -> list[str]:
        return [item["name"] for item in asyncio.run(mcp.call_tool("search_tools", {"query": query})).structured_content["results"]]

    assert names("list calendar events, create note")[:2] == ["calendar_list_events", "notes_create_note"]
    assert names("search calendar events and notes")[:2] == ["calendar_search_events", "notes_search_notes"]
    # Both parts name the same app, so this is one request.
    assert names("get or search calendar events") == names("get search calendar events")
