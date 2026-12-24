from __future__ import annotations

import json
from difflib import get_close_matches
from pathlib import Path
from typing import Any, cast

from mcp.server.caching import CacheableMethod, CacheHint
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.tools import Tool
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, Icon, InputRequiredResult, TextContent, ToolAnnotations
from pydantic import AliasChoices, ValidationError
from starlette.applications import Starlette

from apple_mcp_common.confirmation import ConfirmationRounds
from apple_mcp_common.http_auth import RequireBearerToken, load_http_token
from apple_mcp_common.lazy_tools import LazyTool
from apple_mcp_common.runtime import loopback_transport_security


def flag_failed_tool_result(result: CallToolResult, *, wrapped: bool) -> CallToolResult:
    """Set ``isError`` on a tool result whose payload reports ``ok: false``.

    The Apple servers return failures as structured payloads such as
    ``ErrorResponse`` (``{"ok": false, "error": {...}}``). Spec 2025-06-18 and
    later say tool execution failures belong in a result with ``isError: true``,
    so this keeps the structured and text content exactly as produced and only
    flips the flag. ``wrapped`` is true when the SDK nested the payload under
    ``{"result": ...}`` (union and non-object return types).
    """
    if result.is_error:
        return result
    payload: Any = result.structured_content
    if wrapped and isinstance(payload, dict):
        payload = payload.get("result")
    if isinstance(payload, dict) and payload.get("ok") is False:
        return result.model_copy(update={"is_error": True})
    return result


# n8n adds the first four to every call, and Cursor adds the last to tools without arguments.
CLIENT_ADDED_ARGUMENTS = {"sessionId", "action", "chatInput", "toolCallId", "random_string"}


def _accepted_arguments(tool: Tool) -> list[str] | None:
    """The argument names a tool reads, or None when it takes any name."""
    model = tool.fn_metadata.arg_model
    if model.model_config.get("extra") == "allow":
        return None
    accepted: list[str] = []
    for name, field in model.model_fields.items():
        alias = field.validation_alias or name
        choices = alias if isinstance(alias, AliasChoices) else AliasChoices(alias)
        accepted.extend(str(path[0]) for path in choices.convert_to_aliases())
    return accepted


def _refuse_unknown_arguments(tool: Tool, arguments: dict[str, Any]) -> CallToolResult | None:
    """Return an error for arguments the tool does not declare, which the SDK would silently drop."""
    accepted = _accepted_arguments(tool)
    if accepted is None:
        return None
    unknown = [name for name in arguments if name not in accepted and name not in CLIENT_ADDED_ARGUMENTS]
    if not unknown:
        return None
    hints = [
        f"Did you mean {match[0]!r} instead of {name!r}?"
        for name in unknown
        if (match := get_close_matches(name, accepted, n=1))
    ]
    hints.append(f"Valid arguments: {', '.join(accepted)}." if accepted else "This tool takes no arguments.")
    hints.append("Correct the arguments and call the tool again.")
    detail = {
        "error_code": "UNKNOWN_ARGUMENT",
        "message": f"{tool.name} was not run because it does not accept: {', '.join(map(repr, unknown))}.",
        "suggestion": " ".join(hints),
    }
    # Clients may check even an error against the output schema, so send structured content only in
    # an error shape the tool declares: nested, or flat for Mail. The rest get the error as text.
    nested = {"ok": False, "error": detail}
    for payload in (nested, {"ok": False, **detail}):
        try:
            result = tool.fn_metadata.convert_result(payload)
        except ValidationError:
            continue
        if isinstance(result, CallToolResult) and result.structured_content in (payload, {"result": payload}):
            return result.model_copy(update={"is_error": True})
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(nested, indent=2))], is_error=True)


# The lists are fixed once a server has started, so clients can reuse them for five minutes.
# A list_changed notification still ends that early. Resource contents are live and keep the default of 0.
LIST_CACHE_HINT = CacheHint(ttl_ms=300_000, scope="private")
LIST_METHODS: tuple[CacheableMethod, ...] = ("tools/list", "prompts/list", "resources/list", "resources/templates/list")


REPOSITORY_URL = "https://github.com/JonathanRReed/Apple-MCPs"
ICON_ROOT = "https://raw.githubusercontent.com/JonathanRReed/Apple-MCPs/main"


class AppleMCPServer(MCPServer[Any]):
    """MCPServer whose ``ok: false`` tool results are reported with ``isError: true``.

    A call with an argument the tool does not declare is refused before anything runs.
    Its Streamable HTTP app checks Host and Origin for every loopback host and
    requires bearer authentication before creating or serving an HTTP session.
    ``folder`` names the server's repository folder, which holds the icon clients show.
    ``schemas`` is a file that ``scripts/tool_snapshot.py`` wrote: tool name -> its input and output schema.
    """

    def __init__(self, *args: Any, env_prefix: str | None = None, folder: str | None = None, schemas: Path | None = None, **kwargs: Any) -> None:
        if folder is not None:
            # A link, not image data: 2026-07-28 results repeat the server's identity every time.
            kwargs.setdefault("icons", [Icon(src=f"{ICON_ROOT}/{folder}/icon.png")])
            kwargs.setdefault("website_url", REPOSITORY_URL)
        kwargs.setdefault("cache_hints", dict.fromkeys(LIST_METHODS, LIST_CACHE_HINT))
        self._recorded_schemas: dict[str, list[Any]] = json.loads(schemas.read_bytes()) if schemas is not None else {}
        super().__init__(*args, **kwargs)
        self._env_prefix = env_prefix
        self._confirmation_rounds = ConfirmationRounds()

    def streamable_http_app(self, *, transport_security: TransportSecuritySettings | None = None, host: str = "127.0.0.1", **kwargs: Any) -> Starlette:
        if transport_security is None:
            transport_security = loopback_transport_security(host)
        if not self._env_prefix or not self._env_prefix.strip():
            raise ValueError("Streamable HTTP requires env_prefix to configure bearer authentication.")
        token = load_http_token(self._env_prefix)
        app = super().streamable_http_app(transport_security=transport_security, host=host, **kwargs)
        app.add_middleware(RequireBearerToken, token=token)
        return app

    def add_tool(
        self,
        fn: Any,
        name: str | None = None,
        title: str | None = None,
        description: str | None = None,
        annotations: ToolAnnotations | None = None,
        icons: list[Icon] | None = None,
        meta: dict[str, Any] | None = None,
        structured_output: bool | None = None,
    ) -> None:
        name = name or str(fn.__name__)
        if self._tool_manager.get_tool(name) is not None:
            return super().add_tool(fn, name=name)  # warns, and keeps the first one
        tool = LazyTool(
            fn, self._recorded_schemas.get(name), name=name, title=title, description=description,
            annotations=annotations, icons=icons, meta=meta, structured_output=structured_output,
        )
        self._tool_manager._tools[name] = cast(Tool, tool)

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        tool = self._tool_manager.get_tool(name)
        refusal = _refuse_unknown_arguments(tool, arguments) if tool is not None else None
        if refusal is not None:
            return refusal
        result = await self._confirmation_rounds.run(super().call_tool, name, arguments, context)
        if not isinstance(result, CallToolResult):
            return result
        wrapped = tool is not None and tool.fn_metadata.wrap_output
        return flag_failed_tool_result(result, wrapped=wrapped)
