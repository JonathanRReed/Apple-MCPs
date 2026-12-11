from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, InputRequiredResult
from starlette.applications import Starlette

from apple_mcp_common.confirmation import ConfirmationRounds
from apple_mcp_common.http_auth import RequireBearerToken, load_http_token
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


class AppleMCPServer(MCPServer[Any]):
    """MCPServer whose ``ok: false`` tool results are reported with ``isError: true``.

    Its Streamable HTTP app checks Host and Origin for every loopback host and
    requires bearer authentication before creating or serving an HTTP session.
    """

    def __init__(self, *args: Any, env_prefix: str | None = None, **kwargs: Any) -> None:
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

    async def call_tool(
        self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None
    ) -> CallToolResult | InputRequiredResult:
        result = await self._confirmation_rounds.run(super().call_tool, name, arguments, context)
        if not isinstance(result, CallToolResult):
            return result
        tool = self._tool_manager.get_tool(name)
        wrapped = tool is not None and tool.fn_metadata.wrap_output
        return flag_failed_tool_result(result, wrapped=wrapped)
