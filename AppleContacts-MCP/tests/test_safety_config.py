import pytest

from apple_contacts_mcp.config import load_settings


def settings():
    if hasattr(load_settings, "cache_clear"):
        load_settings.cache_clear()
    try:
        return load_settings()
    finally:
        if hasattr(load_settings, "cache_clear"):
            load_settings.cache_clear()


@pytest.mark.parametrize("value", ["safe_readony", ""])
def test_explicit_invalid_safety_setting_is_readonly(monkeypatch, value):
    monkeypatch.setenv("APPLE_CONTACTS_MCP_SAFETY_MODE", value)
    assert settings().safety_mode == "safe_readonly"


@pytest.mark.parametrize(
    ("action", "mode", "required"),
    [
        ('contacts_create_contact', 'safe_readonly', 'safe_manage'),
        ('contacts_delete_contact', 'safe_manage', 'full_access'),
    ],
)
def test_safety_block_names_env_var_value_and_fix(monkeypatch, action, mode, required):
    from apple_contacts_mcp.permissions import SafetyError, ensure_action_allowed

    monkeypatch.setenv("APPLE_CONTACTS_MCP_SAFETY_MODE", mode)
    load_settings.cache_clear()
    try:
        with pytest.raises(SafetyError) as caught:
            ensure_action_allowed(action)
    finally:
        load_settings.cache_clear()
    assert "APPLE_CONTACTS_MCP_SAFETY_MODE" in caught.value.message
    suggestion = caught.value.suggestion
    assert f"APPLE_CONTACTS_MCP_SAFETY_MODE={required}" in suggestion
    assert "Claude Desktop" in suggestion
    assert "restart" in suggestion
