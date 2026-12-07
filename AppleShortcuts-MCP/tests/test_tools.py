from apple_shortcuts_mcp import tools
from apple_shortcuts_mcp.config import load_settings


def test_health_tool_reports_capabilities(monkeypatch) -> None:
    load_settings.cache_clear()
    monkeypatch.setenv("APPLE_SHORTCUTS_MCP_SAFETY_MODE", "full_access")
    monkeypatch.setenv("APPLE_SHORTCUTS_MCP_SHORTCUTS_COMMAND", "shortcuts")
    monkeypatch.setattr(tools.ShortcutsBridge, "cli_available", lambda self: True)
    load_settings.cache_clear()

    result = tools.health_tool(load_settings())

    assert result.ok is True
    assert result.permissions.shortcuts_cli_available is True
    assert "run_shortcuts" in result.capabilities


def test_main_uses_streamable_http_settings(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_SHORTCUTS_MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("APPLE_SHORTCUTS_MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("APPLE_SHORTCUTS_MCP_PORT", "8766")
    monkeypatch.setenv("APPLE_SHORTCUTS_MCP_LOG_LEVEL", "DEBUG")
    load_settings.cache_clear()

    captured: dict[str, object] = {}

    def fake_run(*, transport: str, **kwargs: object) -> None:
        captured["transport"] = transport
        captured.update(kwargs)

    monkeypatch.setattr(tools.mcp, "run", fake_run)

    tools.main()

    assert captured == {
        "transport": "streamable-http",
        "host": "127.0.0.1",
        "port": 8766,
        "stateless_http": False,
        "json_response": True,
    }


def teardown_function() -> None:
    load_settings.cache_clear()
