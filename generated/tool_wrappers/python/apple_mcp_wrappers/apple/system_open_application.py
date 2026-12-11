from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def system_open_application(
    client: MCPToolCaller,
    application: str | None = None,
    bundle_id: str | None = None
) -> Any:
    """Open Application

    Open an allow-listed application by name or bundle identifier on macOS. Requires APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, per-action user confirmation, and application or bundle_id whose bundle id is listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS (comma-separated bundle ids; off while empty). Terminals, script editors, automation apps, launchers, password managers, and authorization dialogs are always refused, even if allow-listed.

    Example:
        await system_open_application(client, application='example_application', bundle_id='example_bundle_id')
    """
    arguments = {
        "application": application,
        "bundle_id": bundle_id,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "system_open_application", payload)
