"""Record every tool's name and a hash of its definition, so no tool changes by accident.

After an intended change, update the snapshot and commit it:

    uv run python scripts/tool_snapshot.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from importlib import import_module
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "scripts" / "tool_snapshot.json"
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


if __name__ == "__main__":
    SNAPSHOT.write_text(json.dumps(current_tools(), indent=2) + "\n")
    print(f"Updated {SNAPSHOT.relative_to(ROOT)}")
