from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def system_get_device_info(
    client: MCPToolCaller,
    serial_number: str | None = None
) -> Any:
    """About This Mac and device lookup

    Read this Mac's model, chip, memory and macOS version. A serial number searches the configured local Apple device inventory and this Mac only. No online lookup.

    Example:
        await system_get_device_info(client)
    """
    arguments = {
        "serial_number": serial_number,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "system_get_device_info", payload)
