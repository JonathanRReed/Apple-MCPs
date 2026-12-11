from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def apple_open_application(
    client: MCPToolCaller,
    application: str | None = None,
    bundle_id: str | None = None
) -> Any:
    """Apple Open Application

    Open an allow-listed application through the unified Apple control plane using its name or bundle identifier. Requires APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, per-action user confirmation, and a target listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS. Terminals, script editors, automation apps, launchers, password managers, and authorization dialogs are always refused, even if allow-listed.

    Example:
        await apple_open_application(client, application='example_application', bundle_id='example_bundle_id')
    """
    arguments = {
        "application": application,
        "bundle_id": bundle_id,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "apple_open_application", payload)
