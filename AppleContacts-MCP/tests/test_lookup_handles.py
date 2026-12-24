"""lookup_handles: exact owners only, passive (no prompt, no build), one helper call per lookup."""

import json
from pathlib import Path

import pytest

from apple_contacts_mcp import tools
from apple_contacts_mcp.contacts_bridge import AppleContactsBridge, ContactsBridgeError
from apple_contacts_mcp.models import ErrorResponse, HandleLookupResponse

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "src" / "apple_contacts_mcp" / "applescripts"
HELPER_SOURCE = Path(__file__).resolve().parents[1] / "src" / "apple_contacts_mcp" / "contacts_bridge.swift"


def contact_item(contact_id: str, name: str = "", *, phones: tuple[str, ...] = (), emails: tuple[str, ...] = (), organization: str = "") -> dict[str, object]:
    return {
        "contact_id": contact_id,
        "name": name,
        "organization": organization,
        "phones": [{"label": "mobile", "value": value} for value in phones],
        "emails": [{"label": "home", "value": value} for value in emails],
    }


DIRECTORY = [
    contact_item("c-michael", "Michael", phones=("0402 797 945",)),
    contact_item("c-ana", "Ana Silva", phones=("+1 (425) 753-4663",), emails=("Ana@Example.com",)),
    contact_item("c-mom", "Mom", phones=("(212) 555-1234",)),
    contact_item("c-uk", "UK Office", phones=("+44 20 7946 0958",)),
    contact_item("c-bank", "Bank", phones=("88911",)),
    contact_item("c-dup1", "Dup One", phones=("+33 7911 123456",)),
    contact_item("c-dup2", "Dup Two", phones=("+33 7911 123456",)),
]


def native_bridge(monkeypatch, directory: list[dict[str, object]], calls: list[tuple[str, tuple[str, ...]]] | None = None) -> AppleContactsBridge:
    bridge = AppleContactsBridge(SCRIPTS_DIR, helper_source=HELPER_SOURCE, helper_build_dir=Path("/nonexistent"))

    def fake_run_script(script_name: str, *args: str, **kwargs: object) -> dict[str, object]:
        if calls is not None:
            calls.append((script_name, args))
        assert script_name == "lookup_handles.applescript"
        wanted = json.loads(args[0])
        assert isinstance(wanted, list)
        return {"items": [item for item in directory if _helper_candidate(item, wanted)]}

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    return bridge


def _helper_candidate(item: dict[str, object], wanted: list[str]) -> bool:
    for handle in wanted:
        if "@" in handle:
            if any(method["value"].strip().lower() == handle.strip().lower() for method in item["emails"]):  # type: ignore[index]
                return True
            continue
        digits = "".join(ch for ch in handle if ch.isdigit())
        for method in item["phones"]:  # type: ignore[index]
            stored = "".join(ch for ch in method["value"] if ch.isdigit())  # type: ignore[index]
            if stored == digits or (len(stored) >= 7 and len(digits) >= 7 and stored[-7:] == digits[-7:]):
                return True
    return False


def test_exact_owners_resolve_in_international_and_national_forms(monkeypatch) -> None:
    bridge = native_bridge(monkeypatch, DIRECTORY)

    resolved = bridge.lookup_handles(["+61402797945", "+14257534663", "ana@example.com", "+442079460958"])

    assert {handle: contact.contact_id for handle, contact in resolved.items()} == {
        "+61402797945": "c-michael",
        "+14257534663": "c-ana",
        "ana@example.com": "c-ana",
        "+442079460958": "c-uk",
    }


def test_different_area_code_never_borrows_a_name(monkeypatch) -> None:
    """+1 312 555 1234 must not show as "Mom" when Mom is (212) 555-1234."""
    bridge = native_bridge(monkeypatch, DIRECTORY)

    assert bridge.lookup_handles(["+13125551234"]) == {}
    assert bridge.lookup_handles(["+12125551234"])["+12125551234"].contact_id == "c-mom"


def test_two_owners_and_unknown_handles_are_left_out(monkeypatch) -> None:
    bridge = native_bridge(monkeypatch, DIRECTORY)

    assert bridge.lookup_handles(["+337911123456", "+15550000000", "nobody@example.com", "  ", ""]) == {}


def test_native_lookup_is_one_helper_call_with_deduplicated_handles(monkeypatch) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []
    bridge = native_bridge(monkeypatch, DIRECTORY, calls)

    bridge.lookup_handles(["+61402797945", "+61402797945 ", "ana@example.com"])

    assert len(calls) == 1
    assert json.loads(calls[0][1][0]) == ["+61402797945", "ana@example.com"]


def test_national_handle_matching_two_contacts_numbers_is_left_out(monkeypatch) -> None:
    directory = [
        contact_item("c-us", "US Person", phones=("+1 6123456789",)),
        contact_item("c-uk", "UK Person", phones=("+44 6123456789",)),
    ]
    bridge = native_bridge(monkeypatch, directory)

    assert bridge.lookup_handles(["6123456789"]) == {}
    assert bridge.lookup_handles(["+16123456789"])["+16123456789"].contact_id == "c-us"


def _no_helper_run(*_args, **_kwargs):
    pytest.fail("a passive lookup must not run or build the Contacts helper")


def test_tool_never_runs_the_applescript_backend(monkeypatch) -> None:
    bridge = AppleContactsBridge(SCRIPTS_DIR)
    monkeypatch.setattr(bridge, "_run_script", _no_helper_run)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    result = tools.contacts_lookup_handles(["+61402797945"])

    assert isinstance(result, ErrorResponse)
    assert result.error.error_code == "AUTHORIZATION_UNKNOWN"


def test_tool_never_builds_the_helper(monkeypatch, tmp_path) -> None:
    bridge = AppleContactsBridge(SCRIPTS_DIR, helper_source=HELPER_SOURCE, helper_build_dir=tmp_path)
    monkeypatch.setattr(bridge, "_run_script", _no_helper_run)
    monkeypatch.setattr(bridge, "_ensure_native_helper", _no_helper_run)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    result = tools.contacts_lookup_handles(["+61402797945"])

    assert isinstance(result, ErrorResponse)
    assert result.error.error_code == "HELPER_NOT_BUILT"


def test_tool_resolves_with_one_helper_call_and_no_separate_permission_check(monkeypatch) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []
    bridge = native_bridge(monkeypatch, DIRECTORY, calls)
    monkeypatch.setattr(bridge, "helper_built", lambda: True)
    monkeypatch.setattr(bridge, "permission_diagnostic", _no_helper_run)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    result = tools.contacts_lookup_handles(["+61402797945"])

    assert isinstance(result, HandleLookupResponse)
    assert result.contacts["+61402797945"].name == "Michael"
    assert [name for name, _ in calls] == ["lookup_handles.applescript"]


@pytest.mark.parametrize("error_code", ["PERMISSION_DENIED", "AUTHORIZATION_UNKNOWN"])
def test_tool_passes_the_helpers_permission_state_through(monkeypatch, error_code) -> None:
    bridge = AppleContactsBridge(SCRIPTS_DIR, helper_source=HELPER_SOURCE, helper_build_dir=Path("/nonexistent"))
    monkeypatch.setattr(bridge, "helper_built", lambda: True)
    helper_stderr = json.dumps({"ok": False, "error_code": error_code, "message": "no access", "suggestion": "Allow it."})

    def fake_run_script(script_name: str, *args: str, **kwargs: object) -> dict[str, object]:
        raise bridge._map_script_error(helper_stderr)

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    result = tools.contacts_lookup_handles(["+61402797945"])

    assert isinstance(result, ErrorResponse)
    assert result.error.error_code == error_code


def test_helper_lookup_command_never_requests_access() -> None:
    source = HELPER_SOURCE.read_text()
    passive = source[source.index("func requireAccessWithoutPrompt()"):]
    passive = passive[: passive.index("\n}\n")]
    assert "requestAccess" not in passive
    assert 'if command == "lookup_handles" {\n' in source
    dispatch = source[source.index('if command == "lookup_handles" {'):]
    assert dispatch.index("requireAccessWithoutPrompt()") < dispatch.index("requireAccess()")


@pytest.mark.parametrize(("query", "channel", "contact_id"), [("+61402797945", "phone", "c-michael"), ("ana@example.com", "email", "c-ana"), ("88911", "any", "c-bank")])
def test_resolving_a_number_or_email_takes_one_helper_run(monkeypatch, query, channel, contact_id) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []
    bridge = native_bridge(monkeypatch, DIRECTORY, calls)

    assert bridge.resolve_message_recipient(query, channel).contact.contact_id == contact_id
    assert [name for name, _ in calls] == ["lookup_handles.applescript"]


def test_resolving_a_shared_number_stays_ambiguous(monkeypatch) -> None:
    with pytest.raises(ContactsBridgeError, match="Multiple contacts matched"):
        native_bridge(monkeypatch, DIRECTORY).resolve_message_recipient("+33 7911 123456")


@pytest.mark.parametrize("code", ["AUTHORIZATION_UNKNOWN", "PERMISSION_DENIED"])
def test_resolving_a_number_asks_for_access_only_while_undecided(monkeypatch, code) -> None:
    bridge = AppleContactsBridge(SCRIPTS_DIR, helper_source=HELPER_SOURCE, helper_build_dir=Path("/nonexistent"))
    calls: list[str] = []

    def run_script(script_name: str, *args: str, **kwargs: object) -> dict[str, object]:
        calls.append(script_name)
        if script_name == "lookup_handles.applescript":
            raise ContactsBridgeError(code, "no access")
        return {"items": DIRECTORY, "total": len(DIRECTORY)}

    monkeypatch.setattr(bridge, "_run_script", run_script)
    if code == "PERMISSION_DENIED":
        with pytest.raises(ContactsBridgeError, match="no access"):
            bridge.resolve_message_recipient("+61402797945")
        assert calls == ["lookup_handles.applescript"]
    else:
        assert bridge.resolve_message_recipient("+61402797945").contact.contact_id == "c-michael"
        assert calls == ["lookup_handles.applescript", "list_contacts.applescript"]


def test_native_scan_reads_the_directory_in_one_run_and_shrinks_the_page_if_it_must(monkeypatch) -> None:
    people = [contact_item(f"c-{index}", f"Person {index}") for index in range(2500)]
    bridge = AppleContactsBridge(SCRIPTS_DIR, helper_source=HELPER_SOURCE, helper_build_dir=Path("/nonexistent"))
    pages: list[tuple[str, ...]] = []
    largest = 10_000

    def run_script(script_name: str, *args: str, **kwargs: object) -> dict[str, object]:
        pages.append(args)
        limit, offset = map(int, args)
        if limit > largest:
            raise ContactsBridgeError("HELPER_OUTPUT_TOO_LARGE", "too much")
        return {"items": people[offset:][:limit], "total": len(people)}

    monkeypatch.setattr(bridge, "_run_script", run_script)
    assert len(list(bridge._iter_all_contacts())) == 2500
    assert pages == [("10000", "0")]

    pages.clear()
    largest = 1000
    assert len(list(bridge._iter_all_contacts())) == 2500
    assert pages == [("10000", "0"), ("1000", "0"), ("1000", "1000"), ("1000", "2000")]
