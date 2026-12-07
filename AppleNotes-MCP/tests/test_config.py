from apple_notes_mcp.config import DEFAULT_SCRIPT_TIMEOUT_SECONDS, load_settings


def test_load_settings_reads_script_timeout_from_env(monkeypatch) -> None:
    load_settings.cache_clear()
    monkeypatch.setenv("APPLE_NOTES_MCP_SCRIPT_TIMEOUT_SECONDS", "120")

    try:
        assert load_settings().script_timeout_seconds == 120
    finally:
        load_settings.cache_clear()


def test_load_settings_rejects_invalid_script_timeout(monkeypatch) -> None:
    load_settings.cache_clear()
    monkeypatch.setenv("APPLE_NOTES_MCP_SCRIPT_TIMEOUT_SECONDS", "0")

    try:
        assert load_settings().script_timeout_seconds == DEFAULT_SCRIPT_TIMEOUT_SECONDS
    finally:
        load_settings.cache_clear()
