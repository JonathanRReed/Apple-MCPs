"""Tool names and definitions change only on purpose, together with scripts/tool_snapshot.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tool_snapshot


def test_tools_match_the_snapshot() -> None:
    recorded = json.loads(tool_snapshot.SNAPSHOT.read_text())
    current = tool_snapshot.current_tools()
    changes = []
    for server in sorted(recorded.keys() | current.keys()):
        before, after = recorded.get(server, {}), current.get(server, {})
        for name in sorted(before.keys() | after.keys()):
            if before.get(name) != after.get(name):
                change = "added" if name not in before else "removed" if name not in after else "changed"
                changes.append(f"{server}: {name} {change}")
    assert not changes, "\n".join([*changes, f"If you meant to change these tools, run: {tool_snapshot.UPDATE_COMMAND}"])


def test_the_schemas_that_apple_tools_lists_are_the_real_ones() -> None:
    assert tool_snapshot.SCHEMAS.read_text() == tool_snapshot.current_schemas(), f"Run: {tool_snapshot.UPDATE_COMMAND}"
