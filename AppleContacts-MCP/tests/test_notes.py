import subprocess
import sys
from pathlib import Path

import pytest

from apple_contacts_mcp import contacts_bridge
from apple_contacts_mcp.config import load_settings
from apple_contacts_mcp.contacts_bridge import WRITE_NOTE_SCRIPT, AppleContactsBridge, ContactsBridgeError


def _bridge(monkeypatch: pytest.MonkeyPatch, note_calls: list[tuple[str, ...]], *, native: bool = True, fail: bool = False, flag: bool = True) -> tuple[AppleContactsBridge, list[tuple[str, ...]]]:
    bridge = AppleContactsBridge(Path("/tmp/scripts"), helper_source=Path("unused.swift") if native else None, notes_via_contacts_app=flag)
    helper_calls: list[tuple[str, ...]] = []

    def helper(name: str, *args: str, timeout: float | None = None) -> dict[str, object]:
        helper_calls.append((name, *args))
        contact = {"contact_id": "id-1", "name": "A", "first_name": "A", "last_name": "", "note": ""}
        return {"found": True, "updated": True, "contact_id": "id-1", "name": "A", "contact": contact}

    def note(script: str, *args: str) -> str:
        if fail:
            raise ContactsBridgeError("CONTACT_NOTE_UNAVAILABLE", "denied", "Allow Automation.")
        note_calls.append((script, *args))
        return "stored"

    monkeypatch.setattr(bridge, "_run_script", helper)
    monkeypatch.setattr(bridge, "_run_note_script", note)
    return bridge, helper_calls


def test_native_note_goes_through_contacts_app_not_the_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    bridge, helper_calls = _bridge(monkeypatch, calls)

    assert bridge.update_contact("id-1", organization="Work", note="hello").note == "stored"
    assert calls[0] == (WRITE_NOTE_SCRIPT, "id-1", "hello")
    assert helper_calls[0][-1] == ""

    bridge.create_contact(first_name="A", note="hi")
    assert calls[-1] == (WRITE_NOTE_SCRIPT, "id-1", "hi")
    assert helper_calls[-1][-1] == ""


def test_applescript_backend_keeps_writing_notes_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    bridge, helper_calls = _bridge(monkeypatch, calls, native=False)

    assert bridge.update_contact("id-1", note="hello").note == ""
    bridge.create_contact(first_name="A", note="hi")

    assert calls == []
    assert [call[-1] for call in helper_calls if call[0] != "get_contact.applescript"] == ["hello", "hi"]


def test_flag_off_keeps_upstream_behaviour(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    bridge, helper_calls = _bridge(monkeypatch, calls, flag=False)

    detail = bridge.get_contact("id-1")
    bridge.update_contact("id-1", note="hello")
    bridge.create_contact(first_name="A", note="hi")

    assert calls == []
    assert detail.note == "" and detail.note_error is None
    # The helper receives the note and refuses it itself, as before.
    assert [call[-1] for call in helper_calls if call[0] != "get_contact.applescript"] == ["hello", "hi"]


def test_flag_off_never_retries_through_contacts_app(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    bridge, _ = _bridge(monkeypatch, calls, flag=False)

    def blocked(name: str, *args: str, timeout: float | None = None) -> dict[str, object]:
        raise ContactsBridgeError("HELPER_FAILED", "(Cocoa error 134092.)")

    monkeypatch.setattr(bridge, "_run_script", blocked)
    with pytest.raises(ContactsBridgeError, match="134092"):
        bridge.update_contact("id-1", organization="Org")
    assert calls == []


def test_helper_note_refusal_names_the_flag() -> None:
    error = AppleContactsBridge(Path("/tmp/scripts"))._map_script_error("Notes cannot be written: special entitlement")

    assert error.error_code == "CONTACT_NOTE_UNAVAILABLE"
    assert "APPLE_CONTACTS_MCP_NOTES=1" in (error.suggestion or "")


@pytest.mark.parametrize(("value", "expected"), [("1", True), (" TRUE ", True), ("Yes", True), ("on", True), ("0", False), ("", False), ("enabled", False)])
def test_notes_flag_values(monkeypatch: pytest.MonkeyPatch, value: str, expected: bool) -> None:
    monkeypatch.setenv("APPLE_CONTACTS_MCP_NOTES", value)
    load_settings.cache_clear()
    try:
        assert contacts_bridge.build_bridge().notes_via_contacts_app is expected
    finally:
        load_settings.cache_clear()


def test_notes_flag_is_ignored_by_the_applescript_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPLE_CONTACTS_MCP_NOTES", "1")
    monkeypatch.setenv("APPLE_CONTACTS_MCP_BACKEND", "applescript")
    load_settings.cache_clear()
    try:
        assert contacts_bridge.build_bridge().notes_via_contacts_app is False
    finally:
        load_settings.cache_clear()


def test_note_without_a_value_does_not_touch_contacts_app(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    bridge, _ = _bridge(monkeypatch, calls)

    bridge.create_contact(first_name="A")

    assert calls == []


def test_resolve_does_not_read_the_note(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    bridge, _ = _bridge(monkeypatch, calls)

    assert bridge.get_contact("id-1", include_note=False).note == ""
    assert calls == []


def test_note_failure_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    bridge, _ = _bridge(monkeypatch, [], fail=True)

    assert bridge.get_contact("id-1").note_error == "denied"
    assert bridge.create_contact(first_name="A", note="x").note_error == "denied"
    with pytest.raises(ContactsBridgeError, match="note was not") as error:
        bridge.update_contact("id-1", first_name="B", note="x")
    assert error.value.suggestion == "Allow Automation."


@pytest.mark.parametrize("error", [
    ContactsBridgeError("CONTACT_NOT_FOUND", "No contact matched 134092AA-876A-40DF-B807-000000000000."),
    ContactsBridgeError("HELPER_FAILED", "Contacts refused the change: Cocoa error 134092."),
])
def test_native_failure_never_replays_other_fields_through_contacts_app(monkeypatch, error) -> None:
    calls = []
    bridge, _ = _bridge(monkeypatch, calls)

    def refused(*args):
        raise error

    monkeypatch.setattr(bridge, "_run_script", refused)
    with pytest.raises(ContactsBridgeError) as failure:
        bridge.update_contact("134092AA-876A-40DF-B807-000000000000", organization="Org", phones=[], note="hello")
    assert failure.value is error
    assert calls == []


def test_note_only_update_checks_identity_without_resaving_native_fields(monkeypatch) -> None:
    calls = []
    bridge, native = _bridge(monkeypatch, calls)
    detail = bridge.update_contact("id-1", note="my note")
    assert all(call[0] == "get_contact.applescript" for call in native)
    assert native and calls[0] == (WRITE_NOTE_SCRIPT, detail.contact_id, "my note")


def test_invalid_note_cannot_leave_a_partial_create(monkeypatch) -> None:
    calls = []
    bridge, native = _bridge(monkeypatch, calls)
    with pytest.raises(ContactsBridgeError) as failure:
        bridge.create_contact(first_name="A", note="invalid\0note")
    assert failure.value.error_code == "INVALID_INPUT"
    assert native == calls == []


@pytest.mark.skipif(sys.platform != "darwin", reason="AppleScript requires macOS")
@pytest.mark.parametrize("script", [contacts_bridge.READ_NOTE_SCRIPT, WRITE_NOTE_SCRIPT])
def test_native_note_scripts_compile(tmp_path, script) -> None:
    subprocess.run(["osacompile", "-o", str(tmp_path / "note.scpt"), "-e", script], check=True, timeout=45)


def test_other_update_failures_are_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    bridge, _ = _bridge(monkeypatch, calls)

    def refused(name: str, *args: str, timeout: float | None = None) -> dict[str, object]:
        raise ContactsBridgeError("HELPER_FAILED", "Contacts refused the change: nope")

    monkeypatch.setattr(bridge, "_run_script", refused)
    with pytest.raises(ContactsBridgeError, match="nope"):
        bridge.update_contact("id-1", organization="Org")
    assert calls == []


def test_automation_denial_is_a_typed_error_with_a_suggestion(monkeypatch: pytest.MonkeyPatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"), helper_source=Path("unused.swift"))
    denied = subprocess.CompletedProcess([], 1, "", "execution error: Not authorized to send Apple events to Contacts. (-1743)")
    monkeypatch.setattr(AppleContactsBridge, "_run_command", lambda *args: denied)

    with pytest.raises(ContactsBridgeError) as error:
        bridge._run_note_script(contacts_bridge.READ_NOTE_SCRIPT, "id-1")

    assert error.value.error_code == "CONTACT_NOTE_UNAVAILABLE"
    assert "Automation" in (error.value.suggestion or "")


def test_note_script_returns_stdout_without_the_trailing_newline(monkeypatch: pytest.MonkeyPatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"), helper_source=Path("unused.swift"))
    seen: list[list[str]] = []

    def run(self, command: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        seen.append(command)
        return subprocess.CompletedProcess(command, 0, "line one\nline two\n", "")

    monkeypatch.setattr(AppleContactsBridge, "_run_command", run)

    assert bridge._run_note_script(contacts_bridge.READ_NOTE_SCRIPT, "id-1") == "line one\nline two"
    assert seen[0][-2:] == ["--", "id-1"]
