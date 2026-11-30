import pytest

from apple_messages_mcp.config import load_settings


def settings():
    if hasattr(load_settings, "cache_clear"):
        load_settings.cache_clear()
    try:
        return load_settings()
    finally:
        if hasattr(load_settings, "cache_clear"):
            load_settings.cache_clear()


@pytest.mark.parametrize("value", ["safe_readony", "", "   ", "invalid"])
def test_explicit_invalid_safety_setting_is_readonly(monkeypatch, value):
    monkeypatch.setenv("APPLE_MESSAGES_MCP_SAFETY_MODE", value)
    assert settings().safety_mode == "safe_readonly"


@pytest.mark.parametrize("value", ["safe_readonly", "safe_manage", "full_access"])
def test_valid_safety_setting_is_preserved(monkeypatch, value):
    monkeypatch.setenv("APPLE_MESSAGES_MCP_SAFETY_MODE", value)
    assert settings().safety_mode == value


def test_unset_safety_setting_preserves_existing_default(monkeypatch):
    monkeypatch.delenv("APPLE_MESSAGES_MCP_SAFETY_MODE", raising=False)
    assert settings().safety_mode == "full_access"


@pytest.mark.parametrize(
    ("action", "mode", "required"),
    [
        ('messages_send_message', 'safe_readonly', 'safe_manage'),
    ],
)
def test_safety_block_names_env_var_value_and_fix(monkeypatch, action, mode, required):
    from apple_messages_mcp.permissions import SafetyError, ensure_action_allowed

    monkeypatch.setenv("APPLE_MESSAGES_MCP_SAFETY_MODE", mode)
    load_settings.cache_clear()
    try:
        with pytest.raises(SafetyError) as caught:
            ensure_action_allowed(action)
    finally:
        load_settings.cache_clear()
    assert "APPLE_MESSAGES_MCP_SAFETY_MODE" in caught.value.message
    suggestion = caught.value.suggestion
    assert f"APPLE_MESSAGES_MCP_SAFETY_MODE={required}" in suggestion
    assert "Claude Desktop" in suggestion
    assert "restart" in suggestion


def test_safety_block_explains_an_invalid_value(monkeypatch):
    from apple_messages_mcp.permissions import SafetyError, ensure_action_allowed

    monkeypatch.setenv("APPLE_MESSAGES_MCP_SAFETY_MODE", "safe-manage")
    load_settings.cache_clear()
    try:
        with pytest.raises(SafetyError) as caught:
            ensure_action_allowed("messages_send_message")
    finally:
        load_settings.cache_clear()
    assert "'safe-manage'" in caught.value.suggestion
    assert "fell back to safe_readonly" in caught.value.suggestion


@pytest.mark.parametrize(
    ("messages_roots", "files_roots", "expected"),
    (("/m/one, /m/two", "/f", ("/m/one", "/m/two")), ("", "/f", ("/f",)), ("  ", "/f", ("/f",)), (" , ", "/f", ("/f",)), (None, "/f", ("/f",))),
)
def test_allowed_roots_prefer_messages_then_files(monkeypatch, messages_roots, files_roots, expected):
    monkeypatch.delenv("APPLE_MESSAGES_MCP_ALLOWED_ROOTS", raising=False)
    if messages_roots is not None:
        monkeypatch.setenv("APPLE_MESSAGES_MCP_ALLOWED_ROOTS", messages_roots)
    monkeypatch.setenv("APPLE_FILES_MCP_ALLOWED_ROOTS", files_roots)
    assert tuple(str(root) for root in settings().allowed_roots) == expected


def test_allowed_roots_default_to_the_files_defaults(monkeypatch, tmp_path):
    monkeypatch.delenv("APPLE_MESSAGES_MCP_ALLOWED_ROOTS", raising=False)
    monkeypatch.delenv("APPLE_FILES_MCP_ALLOWED_ROOTS", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Documents").mkdir()
    assert settings().allowed_roots == (tmp_path / "Documents",)
