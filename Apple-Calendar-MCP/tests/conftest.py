import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


@pytest.fixture(autouse=True)
def no_remembered_grant(monkeypatch):
    from apple_calendar_mcp.calendar_bridge import CalendarBridge

    monkeypatch.setattr(CalendarBridge, "_readable_helpers", set())
