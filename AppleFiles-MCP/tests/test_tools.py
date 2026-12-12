import pytest

from apple_files_mcp import tools


def test_files_health(monkeypatch):
    monkeypatch.setenv("APPLE_FILES_MCP_SAFETY_MODE", "safe_readonly")
    tools.load_settings.cache_clear()
    result = tools.files_health()
    assert result.server_name == "Apple Files MCP"
    assert "list_directory" in result.capabilities
    assert "get_tags" in result.capabilities
    assert "get_icloud_status" in result.capabilities
    assert "create_folder" not in result.capabilities
    assert "delete_path" not in result.capabilities
    assert "streamable-http" in result.supports


def test_files_health_respects_safety_mode(monkeypatch):
    monkeypatch.setenv("APPLE_FILES_MCP_SAFETY_MODE", "safe_manage")
    tools.load_settings.cache_clear()

    manage = tools.files_health()

    assert "create_folder" in manage.capabilities
    assert "move_path" in manage.capabilities
    assert "open_path" in manage.capabilities
    assert "set_tags" in manage.capabilities
    assert "replace_text" not in manage.capabilities
    assert "delete_path" not in manage.capabilities

    monkeypatch.setenv("APPLE_FILES_MCP_SAFETY_MODE", "full_access")
    tools.load_settings.cache_clear()

    full = tools.files_health()

    assert "replace_text" in full.capabilities
    assert "delete_path" in full.capabilities


def test_main_uses_streamable_http(monkeypatch):
    monkeypatch.setenv("APPLE_FILES_MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("APPLE_FILES_MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("APPLE_FILES_MCP_PORT", "8765")
    monkeypatch.setenv("APPLE_FILES_MCP_LOG_LEVEL", "DEBUG")
    tools.load_settings.cache_clear()

    captured = {}

    def fake_run(*, transport: str, host: str, port: int, json_response: bool, stateless_http: bool):
        captured["transport"] = transport
        captured["host"] = host
        captured["port"] = port
        captured["json_response"] = json_response
        captured["stateless_http"] = stateless_http
        captured["log_level"] = tools.mcp.settings.log_level

    monkeypatch.setattr(tools.mcp, "run", fake_run)

    tools.main()

    assert captured == {
        "transport": "streamable-http",
        "host": "127.0.0.1",
        "port": 8765,
        "json_response": True,
        "stateless_http": False,
        "log_level": "DEBUG",
    }


def test_main_rejects_non_loopback_http_host(monkeypatch):
    monkeypatch.setenv("APPLE_FILES_MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("APPLE_FILES_MCP_HOST", "0.0.0.0")
    tools.load_settings.cache_clear()
    monkeypatch.setattr(tools.mcp, "run", lambda **_kwargs: None)

    with pytest.raises(ValueError, match="loopback"):
        tools.main()


def teardown_function():
    tools.load_settings.cache_clear()


def test_files_health_warns_when_safety_value_is_invalid(monkeypatch):
    monkeypatch.setenv("APPLE_FILES_MCP_SAFETY_MODE", "readonly")
    tools.load_settings.cache_clear()
    try:
        result = tools.files_health()
    finally:
        tools.load_settings.cache_clear()
    assert result.safety_mode == "safe_readonly"
    assert "APPLE_FILES_MCP_SAFETY_MODE" in result.safety_mode_warning
    assert "'readonly'" in result.safety_mode_warning


def test_files_health_has_no_safety_warning_for_valid_value(monkeypatch):
    monkeypatch.setenv("APPLE_FILES_MCP_SAFETY_MODE", "safe_manage")
    tools.load_settings.cache_clear()
    try:
        result = tools.files_health()
    finally:
        tools.load_settings.cache_clear()
    assert result.safety_mode_warning is None


def test_main_falls_back_to_info_for_unknown_log_level(monkeypatch) -> None:
    from dataclasses import replace

    from apple_files_mcp import tools as server_tools

    calls: list[dict[str, object]] = []
    settings = replace(server_tools.load_settings(), transport="streamable-http", log_level="VERBOSE")
    monkeypatch.setattr(server_tools, "load_settings", lambda: settings)
    monkeypatch.setattr(server_tools.mcp.settings, "log_level", "INFO")
    monkeypatch.setattr(server_tools.mcp, "run", lambda **kwargs: calls.append(kwargs))

    server_tools.main()

    assert calls and calls[0]["transport"] == "streamable-http"
    assert server_tools.mcp.settings.log_level == "INFO"
    assert server_tools._mcp_log_level(" warn ") == "WARNING"
