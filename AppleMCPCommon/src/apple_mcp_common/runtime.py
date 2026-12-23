from __future__ import annotations

import ipaddress
import logging
from typing import Any, Literal

from mcp.server.mcpserver import Context
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types.version import MODERN_PROTOCOL_VERSIONS, is_version_at_least


def python_log_level(value: str | None) -> int:
    """Map a LOG_LEVEL setting to a logging level; unknown names fall back to INFO.

    Only real level names count. ``getattr(logging, value)`` would also accept
    module attributes such as ``BASIC_FORMAT`` and crash ``basicConfig``.
    """
    return logging.getLevelNamesMapping().get((value or "").strip().upper(), logging.INFO)


McpLogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
_MCP_LOG_LEVELS: dict[str, McpLogLevel] = {
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "WARN": "WARNING",
    "WARNING": "WARNING",
    "ERROR": "ERROR",
    "CRITICAL": "CRITICAL",
}


def mcp_log_level(value: str) -> McpLogLevel:
    """Map a LOG_LEVEL setting onto a level the MCP SDK accepts; unknown values fall back to INFO."""
    return _MCP_LOG_LEVELS.get(value.strip().upper(), "INFO")


def require_loopback_host(host: str) -> str:
    """Return a normalized loopback HTTP host or reject network exposure.

    ``localhost`` is lowercased and an address is returned in its canonical
    spelling, so ``Localhost`` and ``0:0:0:0:0:0:0:1`` come back as ``localhost``
    and ``::1``.
    """
    normalized = host.strip()
    if normalized.lower() == "localhost":
        return "localhost"
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError as exc:
        raise ValueError(f"Streamable HTTP host must be a loopback address, got {host!r}") from exc
    if not address.is_loopback:
        raise ValueError(f"Streamable HTTP host must be a loopback address, got {host!r}")
    return str(address)


_STANDARD_LOOPBACK_NAMES = ("127.0.0.1", "localhost", "[::1]")


def loopback_transport_security(host: str) -> TransportSecuritySettings:
    """Host and Origin checks for a server bound to ``host``.

    The SDK turns these checks on by itself only when the host is exactly
    ``127.0.0.1``, ``localhost`` or ``::1``. Any other loopback host, such as
    ``127.0.0.2``, would bind locally but accept requests carrying a foreign
    Host or Origin, which is what DNS rebinding needs. This always turns the
    checks on and allows the bound host next to the three standard names.
    """
    bound = require_loopback_host(host)
    names = list(_STANDARD_LOOPBACK_NAMES)
    own = f"[{bound}]" if ":" in bound else bound
    if own not in names:
        names.append(own)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        # With and without a port: a client on port 80 sends the bare name.
        allowed_hosts=[entry for name in names for entry in (name, f"{name}:*")],
        allowed_origins=[entry for name in names for entry in (f"http://{name}", f"http://{name}:*")],
    )


def client_answers_forms(ctx: Context) -> bool:
    capabilities = ctx.client_capabilities
    elicitation = capabilities.elicitation if capabilities is not None else None
    if elicitation is None or (elicitation.form is None and elicitation.url is not None):
        return False
    version = ctx.protocol_version
    return (version is not None and is_version_at_least(version, "2026-07-28")) or ctx.session.can_send_request


def _uses_modern_subscriptions(ctx: Any) -> bool:
    return ctx.protocol_version in MODERN_PROTOCOL_VERSIONS


async def notify_resource_updated(ctx: Any, uri: str) -> None:
    """Notify the resource update over the negotiated protocol's API."""
    if _uses_modern_subscriptions(ctx):
        await ctx.notify_resource_updated(uri)
    else:
        await ctx.request_context.session.send_resource_updated(uri)


async def notify_resources_changed(ctx: Any) -> None:
    """Notify the resource-list change over the negotiated protocol's API."""
    if _uses_modern_subscriptions(ctx):
        await ctx.notify_resources_changed()
    else:
        await ctx.request_context.session.send_resource_list_changed()
