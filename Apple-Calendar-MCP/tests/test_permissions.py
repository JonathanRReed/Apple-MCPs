from apple_calendar_mcp.config import load_settings
from apple_calendar_mcp.permissions import SafetyError, ensure_action_allowed


def _write_only_env(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_CALENDAR_MCP_SAFETY_MODE", "safe_manage")
    monkeypatch.delenv("APPLE_CALENDAR_MCP_ALLOWED_CALENDARS", raising=False)
    monkeypatch.setenv("APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS", "STUDY")
    load_settings.cache_clear()


def test_write_allowlist_fails_closed_on_unresolvable_calendar(monkeypatch) -> None:
    _write_only_env(monkeypatch)

    try:
        ensure_action_allowed("calendar_create_event", None)
    except SafetyError as exc:
        assert exc.error_code == "CALENDAR_WRITE_BLOCKED"
    else:
        raise AssertionError("Expected SafetyError")


def test_no_write_allowlist_leaves_writes_unrestricted(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_CALENDAR_MCP_SAFETY_MODE", "safe_manage")
    monkeypatch.delenv("APPLE_CALENDAR_MCP_ALLOWED_CALENDARS", raising=False)
    monkeypatch.delenv("APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS", raising=False)
    load_settings.cache_clear()

    ensure_action_allowed("calendar_create_event", "Anything")
    ensure_action_allowed("calendar_create_event", None)


def teardown_function() -> None:
    load_settings.cache_clear()
