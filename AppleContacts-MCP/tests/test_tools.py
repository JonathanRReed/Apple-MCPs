from apple_contacts_mcp import tools
from apple_contacts_mcp.config import load_settings
from apple_contacts_mcp.models import ContactDetail, ContactMethod


class FakeBridge:
    def permission_diagnostic(self):
        return True, None

    def list_contacts(self, limit: int = 1000, offset: int = 0):
        return [
            ContactDetail(
                contact_id="contact-1",
                name="Alice Doe",
                first_name="Alice",
                last_name="Doe",
                organization="Example",
                phone_count=1,
                email_count=1,
                phones=[ContactMethod(label="mobile", value="+15551234567")],
                emails=[ContactMethod(label="work", value="alice@example.com")],
                note="Friend",
            )
        ]

    def get_contact(self, contact_id: str, *, include_note: bool = True):
        return self.list_contacts()[0]

    def search_contacts(self, query: str, limit: int = 25):
        return self.list_contacts()

    def create_contact(self, **kwargs):
        return tools.CreateContactResponse(contact_id="contact-2", name="Test User", created=True)

    def update_contact(self, contact_id: str, **kwargs):
        contact = self.get_contact(contact_id)
        contact.first_name = kwargs.get("first_name") or contact.first_name
        contact.note = kwargs.get("note") or contact.note
        return contact


def test_contacts_list_enforces_limit_and_passes_pagination_to_bridge(monkeypatch) -> None:
    calls: list[tuple[int, int]] = []

    class RecordingBridge(FakeBridge):
        def list_contacts(self, limit: int = 1000, offset: int = 0):
            calls.append((limit, offset))
            return super().list_contacts(limit=limit, offset=offset)

    monkeypatch.setenv("APPLE_CONTACTS_MCP_SAFETY_MODE", "safe_readonly")
    load_settings.cache_clear()
    monkeypatch.setattr(tools, "_bridge", lambda: RecordingBridge())

    result = tools.contacts_list_contacts(limit=10, offset=20)
    rejected = tools.contacts_list_contacts(limit=101)

    assert result.ok is True
    assert calls == [(10, 20)]
    assert rejected.ok is False
    assert rejected.error.error_code == "INVALID_INPUT"


def test_contacts_create_and_update_accept_methods(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class RecordingBridge(FakeBridge):
        def create_contact(self, **kwargs):
            captured["create"] = kwargs
            return super().create_contact(**kwargs)

        def update_contact(self, contact_id: str, **kwargs):
            captured["update"] = {"contact_id": contact_id, **kwargs}
            return super().update_contact(contact_id, **kwargs)

    monkeypatch.setenv("APPLE_CONTACTS_MCP_SAFETY_MODE", "full_access")
    load_settings.cache_clear()
    monkeypatch.setattr(tools, "_bridge", lambda: RecordingBridge())

    phone = ContactMethod(label="mobile", value="+15551234567")
    email = ContactMethod(label="work", value="alice@example.com")
    tools.contacts_create_contact(first_name="Alice", phones=[phone], emails=[email])
    tools.contacts_update_contact("contact-1", phones=[phone], emails=[email])

    assert captured["create"]["phones"][0].value == "+15551234567"
    assert captured["create"]["emails"][0].value == "alice@example.com"
    assert captured["update"]["phones"][0].label == "mobile"
    assert captured["update"]["emails"][0].label == "work"


def teardown_function() -> None:
    load_settings.cache_clear()


def test_contacts_health_warns_when_safety_value_is_invalid(monkeypatch):
    monkeypatch.setenv("APPLE_CONTACTS_MCP_SAFETY_MODE", "readonly")
    tools.load_settings.cache_clear()
    monkeypatch.setattr(tools, "_bridge", lambda: FakeBridge())
    try:
        result = tools.contacts_health()
    finally:
        tools.load_settings.cache_clear()
    assert result.safety_mode == "safe_readonly"
    assert "APPLE_CONTACTS_MCP_SAFETY_MODE" in result.safety_mode_warning
    assert "'readonly'" in result.safety_mode_warning


def test_contacts_health_has_no_safety_warning_for_valid_value(monkeypatch):
    monkeypatch.setenv("APPLE_CONTACTS_MCP_SAFETY_MODE", "safe_manage")
    tools.load_settings.cache_clear()
    monkeypatch.setattr(tools, "_bridge", lambda: FakeBridge())
    try:
        result = tools.contacts_health()
    finally:
        tools.load_settings.cache_clear()
    assert result.safety_mode_warning is None
