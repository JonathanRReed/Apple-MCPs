from apple_shortcuts_mcp.config import load_settings
from apple_shortcuts_mcp.permissions import ensure_action_allowed


def test_read_actions_allowed_in_safe_manage(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_SHORTCUTS_MCP_SAFETY_MODE", "safe_manage")
    load_settings.cache_clear()

    ensure_action_allowed("shortcuts_list_shortcuts")


def teardown_function() -> None:
    load_settings.cache_clear()
