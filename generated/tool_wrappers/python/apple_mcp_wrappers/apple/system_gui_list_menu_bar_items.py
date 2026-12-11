from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def system_gui_list_menu_bar_items(
    client: MCPToolCaller,
    application: str | None = None,
    bundle_id: str | None = None
) -> Any:
    """List Menu Bar Items

    List the top-level menu bar items for a named allow-listed application. This is a GUI fallback tool. Requires APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, per-action user confirmation, and application or bundle_id naming a running app whose bundle id is listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS (comma-separated bundle ids; off while empty). Actions never target the frontmost app implicitly. Terminals, script editors, automation apps, launchers, password managers, and authorization dialogs are always refused, even if allow-listed.

    Example:
        await system_gui_list_menu_bar_items(client, application='example_application', bundle_id='example_bundle_id')
    """
    arguments = {
        "application": application,
        "bundle_id": bundle_id,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "system_gui_list_menu_bar_items", payload)
