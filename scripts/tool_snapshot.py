"""Record every tool's name and a hash of its definition, so no tool changes by accident.

This also writes the schemas that apple-tools-mcp lists, so that it does not build them at every start.

After an intended change, update the snapshot and commit it:

    uv run python scripts/tool_snapshot.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from importlib import import_module
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "scripts" / "tool_snapshot.json"
SCHEMAS = ROOT / "Apple-Tools-MCP" / "src" / "apple_agent_mcp" / "tool_schemas.json"
UPDATE_COMMAND = "uv run python scripts/tool_snapshot.py"


def current_tools() -> dict[str, dict[str, str]]:
    """Server folder -> tool name -> hash of the definition a client gets from tools/list."""
    servers: dict[str, dict[str, str]] = {}
    for path in sorted(ROOT.glob("*/src/*/tools.py")):
        module = import_module(f"{path.parent.name}.tools")
        server = module.mcp if hasattr(module, "mcp") else module.create_server()
        servers[path.parents[2].name] = {
            tool.name: hashlib.sha256(
                json.dumps(tool.model_dump(mode="json", by_alias=True, exclude_none=True), sort_keys=True).encode()
            ).hexdigest()[:12]
            for tool in asyncio.run(server.list_tools())
        }
    return servers


def current_schemas() -> str:
    """The text of SCHEMAS, from tools built now: one line for each tool, so branches rarely conflict."""
    tools: list[Any] = import_module("apple_agent_mcp.tools").mcp._tool_manager.list_tools()
    lines = []
    for tool in tools:
        schemas = [tool.built.parameters, tool.built.output_schema]
        lines.append(f"{json.dumps(tool.name)}: {json.dumps(schemas, separators=(',', ':'))}")
    return "{\n" + ",\n".join(lines) + "\n}\n"


if __name__ == "__main__":
    SCHEMAS.write_text("{}\n")  # the server reads this file on import, and an old one could be broken
    SCHEMAS.write_text(current_schemas())
    SNAPSHOT.write_text(json.dumps(current_tools(), indent=2) + "\n")
    print(f"Updated {SNAPSHOT.relative_to(ROOT)} and {SCHEMAS.relative_to(ROOT)}")
