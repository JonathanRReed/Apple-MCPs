import asyncio
from datetime import datetime

import pytest

from apple_agent_mcp.tools import TOOL_DISCOVERY as UNIFIED_DISCOVERY
from apple_calendar_mcp.tools import TOOL_DISCOVERY as CALENDAR_DISCOVERY
from apple_calendar_mcp.tools import _validate_time_window


@pytest.mark.parametrize("discovery", [CALENDAR_DISCOVERY, UNIFIED_DISCOVERY], ids=["calendar", "unified"])
def test_generated_time_windows_pass_calendar_validation(discovery) -> None:
    catalog = asyncio.run(discovery.catalog_entries())
    checked = set()
    for entry in catalog:
        for example in entry["example_calls"]:
            arguments = example["arguments"]
            if not {"start_iso", "end_iso"} <= arguments.keys():
                continue
            start, end = arguments["start_iso"], arguments["end_iso"]
            _validate_time_window(start, end)
            assert datetime.fromisoformat(start).utcoffset() is not None
            assert datetime.fromisoformat(end).utcoffset() is not None
            checked.add(entry["name"])
    assert {"calendar_create_event", "calendar_list_events"} <= checked
