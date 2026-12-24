"""Optional shorter tool lists, for clients that load every listed tool into the model's context.

This saves context. It is not a safety control: tools that are not listed can still be called by
name. The safety modes and confirmation settings decide what a tool may do.
"""

from __future__ import annotations

import json
import logging
from contextlib import suppress
from typing import Annotated, Any

from mcp import types
from mcp.server.mcpserver import Context
from mcp.types import CallToolResult, InputRequiredResult, TextContent, ToolAnnotations
from pydantic import Field

from apple_agent_mcp.config import TOOL_LIST_APPS, TOOL_LIST_VARIABLE, parse_tool_list
from apple_mcp_common.server import CLIENT_ADDED_ARGUMENTS, AppleMCPServer

logger = logging.getLogger(__name__)

_ALWAYS_LISTED = {"search_tools", "get_tool_info", "apple_health"}
_RUN_READ, _RUN = "apple_run_read_tool", "apple_run_tool"
# No example query here: agents copied one word for word and left out the app it did not name.
_SEARCH_INSTRUCTIONS = (
    "Most of this server's tools are not listed. Find them with search_tools, which describes the arguments of its first results. One search can "
    f"look for several things, separated by commas. Then run read-only tools with {_RUN_READ} and all others with {_RUN}. "
)


class AppleToolsServer(AppleMCPServer):
    """AppleMCPServer that can list part of its tools. Every tool stays callable by its own name."""

    tool_list = "all"
    tool_list_warning: str | None = None
    _listed: set[str] | None = None

    @property
    def _runs_by_name(self) -> bool:
        return self.tool_list == "search"

    async def list_tools(self) -> list[types.Tool]:
        return [tool for tool in await super().list_tools() if self._listed is None or tool.name in self._listed]

    async def catalog(self) -> list[types.Tool]:
        """The tools that search_tools can find: all of them when it is the way to reach the rest."""
        if not self._runs_by_name:
            return await self.list_tools()
        return [tool for tool in await super().list_tools() if tool.name not in {_RUN_READ, _RUN}]

    def shorten_tool_list(self, setting: str) -> None:
        """Apply APPLE_AGENT_MCP_TOOL_LIST: ``all``, ``search``, or app names such as ``calendar,mail``."""
        self.tool_list, understood = parse_tool_list(setting)
        if not understood:
            self.tool_list_warning = (
                f"{TOOL_LIST_VARIABLE} was not understood, so every tool is listed. "
                f"Use search on its own, or app names from: {', '.join(TOOL_LIST_APPS)}."
            )
            logger.warning(self.tool_list_warning)
        if self.tool_list == "all":
            return
        if self._runs_by_name:
            self._add_runners()
            self._listed = _ALWAYS_LISTED | {_RUN_READ, _RUN, "apple_generate_daily_briefing"}
            # First, because clients cut long instructions at the end.
            self._lowlevel_server.instructions = _SEARCH_INSTRUCTIONS + (self._lowlevel_server.instructions or "")
            return
        apps = tuple(f"{app}_" for app in self.tool_list.split(","))
        self._listed = _ALWAYS_LISTED | {tool.name for tool in self._tool_manager.list_tools() if tool.name.startswith(apps)}

    def _add_runners(self) -> None:
        async def run(
            name: Annotated[str, Field(description="Exact tool name from search_tools. Do not guess it.")],
            arguments: Annotated[dict[str, Any] | None, Field(description="All of the tool's own arguments, as search_tools or get_tool_info describes them.")] = None,
        ) -> dict[str, Any]:
            raise AssertionError("call_tool runs the named tool instead")

        for name, title, description, read_only in (
            (_RUN_READ, "Run Read-Only Tool", "Run one of this server's read-only tools by name.", True),
            (_RUN, "Run Any Tool", "Run any of this server's tools by name, including tools that send, change or delete.", False),
        ):
            self.add_tool(
                run, name=name, title=title, description=description, structured_output=True,
                annotations=ToolAnnotations(read_only_hint=read_only, destructive_hint=not read_only),
            )

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        if not self._runs_by_name or name not in {_RUN_READ, _RUN}:
            return await super().call_tool(name, arguments, context)
        target, values = arguments.get("name"), arguments.get("arguments") or {}
        if isinstance(values, str):
            with suppress(ValueError):
                values = json.loads(values)
        tool = self._tool_manager.get_tool(target) if isinstance(target, str) and target not in {_RUN_READ, _RUN} else None
        if tool is None:
            info = await super().call_tool("get_tool_info", {"name": str(target)})
            closest = info.structured_content["error"]["suggestions"] if target and isinstance(info, CallToolResult) else []
            suggestion = f"Closest names: {', '.join(closest)}. If none fits, use search_tools." if closest else "Use search_tools to find the right tool name."
            return _refusal("UNKNOWN_TOOL", f"Unknown tool: {target}", suggestion)
        # A client's own extra field is ignored, unless the tool needs an argument of that name and did not get it.
        needed = tool.parameters.get("properties", {}).keys() - (values if isinstance(values, dict) else {})
        misplaced = sorted(arguments.keys() - {"name", "arguments"} - (CLIENT_ADDED_ARGUMENTS - needed))
        if misplaced or not isinstance(values, dict):
            inside = ", ".join(f'"{key}": ...' for key in [*(values if isinstance(values, dict) else ()), *misplaced]) or "..."
            problem = f"{', '.join(misplaced)} must be inside arguments, not beside it." if misplaced else "arguments must be a JSON object."
            return _refusal("INVALID_ARGUMENTS", f"{tool.name} was not run. {problem}", f'Call {name} again with {{"name": "{tool.name}", "arguments": {{{inside}}}}}.')
        if name == _RUN_READ and not (tool.annotations and tool.annotations.read_only_hint):
            return _refusal("NOT_READ_ONLY", f"{tool.name} can change something, so it was not run.", f"Run it with {_RUN}.")
        # From here on this is an ordinary call, with the tool's own checks, safety mode and confirmation.
        return await super().call_tool(tool.name, values, context)


def _refusal(code: str, message: str, suggestion: str) -> CallToolResult:
    payload = {"ok": False, "error": {"error_code": code, "message": message, "suggestion": suggestion}}
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))], structured_content=payload, is_error=True)
