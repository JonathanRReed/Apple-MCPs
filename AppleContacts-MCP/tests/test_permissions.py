from apple_contacts_mcp.permissions import SafetyError, ensure_action_allowed


def test_unknown_action_is_rejected() -> None:
    try:
        ensure_action_allowed("contacts_fake_action")
    except SafetyError as exc:
        assert exc.error_code == "UNKNOWN_ACTION"
    else:
        raise AssertionError("Expected SafetyError")
