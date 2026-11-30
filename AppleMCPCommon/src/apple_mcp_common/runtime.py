from __future__ import annotations

import ipaddress
import logging
from typing import Any

from mcp_types.version import MODERN_PROTOCOL_VERSIONS


def python_log_level(value: str | None) -> int:
    """Map a LOG_LEVEL setting to a logging level; unknown names fall back to INFO.

    Only real level names count. ``getattr(logging, value)`` would also accept
    module attributes such as ``BASIC_FORMAT`` and crash ``basicConfig``.
    """
    return logging.getLevelNamesMapping().get((value or "").strip().upper(), logging.INFO)


_LOOPBACK_HOSTS = {ipaddress.ip_address("127.0.0.1"): "127.0.0.1", ipaddress.ip_address("::1"): "::1"}


def require_loopback_host(host: str) -> str:
    """Return ``127.0.0.1``, ``::1`` or ``localhost``, or reject the host.

    The result is always one of those exact strings, because the SDK turns on
    its Host and Origin checks only for them. Another spelling or another
    loopback address (``Localhost``, ``0:0:0:0:0:0:0:1``, ``127.0.0.2``) would
    still bind locally but serve with no DNS-rebinding protection, so the
    first two are normalized and the last is refused.
    """
    normalized = host.strip()
    if normalized.lower() == "localhost":
        return "localhost"
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError as exc:
        raise ValueError(f"Streamable HTTP host must be a loopback address, got {host!r}") from exc
    if address in _LOOPBACK_HOSTS:
        return _LOOPBACK_HOSTS[address]
    if address.is_loopback:
        raise ValueError(f"Streamable HTTP host must be the loopback address 127.0.0.1, ::1 or localhost, got {host!r}")
    raise ValueError(f"Streamable HTTP host must be a loopback address, got {host!r}")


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
