from apple_shortcuts_mcp.config import load_settings


def teardown_function() -> None:
    load_settings.cache_clear()
