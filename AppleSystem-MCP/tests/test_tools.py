from apple_system_mcp import tools


def test_system_health_respects_safety_mode(monkeypatch):
    monkeypatch.delenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", raising=False)
    monkeypatch.setenv("APPLE_SYSTEM_MCP_SAFETY_MODE", "safe_readonly")
    tools.load_settings.cache_clear()

    readonly = tools.system_health()

    assert "get_settings_snapshot" in readonly.capabilities
    assert "set_appearance_mode" not in readonly.capabilities
    assert "open_application" not in readonly.capabilities
    assert "gui_list_menu_bar_items" not in readonly.capabilities
    assert "gui_press_keys" not in readonly.capabilities

    monkeypatch.setenv("APPLE_SYSTEM_MCP_SAFETY_MODE", "safe_manage")
    monkeypatch.setenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", "com.apple.TextEdit")
    tools.load_settings.cache_clear()

    manage = tools.system_health()

    assert "set_appearance_mode" in manage.capabilities
    assert "set_clipboard" in manage.capabilities
    assert "show_notification" in manage.capabilities
    assert "open_application" not in manage.capabilities
    assert "gui_list_menu_bar_items" not in manage.capabilities
    assert "gui_press_keys" not in manage.capabilities

    monkeypatch.setenv("APPLE_SYSTEM_MCP_SAFETY_MODE", "full_access")
    monkeypatch.delenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", raising=False)
    tools.load_settings.cache_clear()

    full_empty = tools.system_health()
    assert "open_application" not in full_empty.capabilities
    assert "gui_press_keys" not in full_empty.capabilities

    monkeypatch.setenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", "com.apple.Terminal,com.1password.1password")
    tools.load_settings.cache_clear()

    full_only_refused = tools.system_health()
    assert "open_application" not in full_only_refused.capabilities
    assert "gui_press_keys" not in full_only_refused.capabilities

    monkeypatch.setenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", "com.apple.TextEdit")
    tools.load_settings.cache_clear()

    full_allowed = tools.system_health()
    assert "open_application" in full_allowed.capabilities
    assert "gui_list_menu_bar_items" in full_allowed.capabilities
    assert "gui_press_keys" in full_allowed.capabilities


def teardown_function():
    tools.load_settings.cache_clear()


def test_system_health_warns_when_safety_value_is_invalid(monkeypatch):
    monkeypatch.setenv("APPLE_SYSTEM_MCP_SAFETY_MODE", "readonly")
    tools.load_settings.cache_clear()
    try:
        result = tools.system_health()
    finally:
        tools.load_settings.cache_clear()
    assert result.safety_mode == "safe_readonly"
    assert "APPLE_SYSTEM_MCP_SAFETY_MODE" in result.safety_mode_warning
    assert "'readonly'" in result.safety_mode_warning


def test_system_health_has_no_safety_warning_for_valid_value(monkeypatch):
    monkeypatch.setenv("APPLE_SYSTEM_MCP_SAFETY_MODE", "safe_manage")
    tools.load_settings.cache_clear()
    try:
        result = tools.system_health()
    finally:
        tools.load_settings.cache_clear()
    assert result.safety_mode_warning is None


def test_main_falls_back_to_info_for_unknown_log_level(monkeypatch) -> None:
    from dataclasses import replace

    from apple_system_mcp import tools as server_tools

    calls: list[dict[str, object]] = []
    settings = replace(server_tools.load_settings(), transport="streamable-http", log_level="VERBOSE")
    monkeypatch.setattr(server_tools, "load_settings", lambda: settings)
    monkeypatch.setattr(server_tools.mcp.settings, "log_level", "INFO")
    monkeypatch.setattr(server_tools.mcp, "run", lambda **kwargs: calls.append(kwargs))

    server_tools.main()

    assert calls and calls[0]["transport"] == "streamable-http"
    assert server_tools.mcp.settings.log_level == "INFO"
    assert server_tools._mcp_log_level(" warn ") == "WARNING"
