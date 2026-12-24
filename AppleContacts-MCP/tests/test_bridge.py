import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from apple_contacts_mcp import contacts_bridge, tools
from apple_contacts_mcp.contacts_bridge import AppleContactsBridge, ContactsBridgeError


def contact_item(
    contact_id: str,
    *,
    name: str = "Directory Contact",
    phone: str = "",
    email: str = "",
) -> dict[str, object]:
    phones = [{"label": "mobile", "value": phone}] if phone else []
    emails = [{"label": "work", "value": email}] if email else []
    return {
        "contact_id": contact_id,
        "name": name,
        "first_name": name.split()[0],
        "last_name": name.split()[-1],
        "organization": "",
        "phone_count": len(phones),
        "email_count": len(emails),
        "phones": phones,
        "emails": emails,
    }


def test_search_contacts_keeps_exact_matches_before_earlier_partial_matches(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))
    directory = [contact_item("contact-partial", phone="+1 555 000 10010")]
    directory.extend(contact_item(f"contact-{index}") for index in range(1, 1000))
    directory.append(contact_item("contact-exact", phone="555 000 1001"))

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        limit, offset = map(int, args)
        return {"items": directory[offset : offset + limit], "total": len(directory)}

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    matches = bridge.search_contacts("5550001001")

    assert [contact.contact_id for contact in matches] == ["contact-exact", "contact-partial"]


def test_resolve_recipient_finds_contact_after_first_thousand(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))
    directory = [contact_item(f"contact-{index}") for index in range(1001)]
    late_contact = contact_item("contact-late", name="Late Recipient", phone="+1 555 777 9999")
    directory.append(late_contact)

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        if script_name == "list_contacts.applescript":
            limit, offset = map(int, args)
            return {"items": directory[offset : offset + limit], "total": len(directory)}
        if script_name == "get_contact.applescript":
            return {"found": True, "contact": {**late_contact, "note": ""}}
        raise AssertionError(f"Unexpected script {script_name}")

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    recipient = bridge.resolve_message_recipient("5557779999")

    assert recipient.contact.contact_id == "contact-late"
    assert recipient.recipient_value == "+1 555 777 9999"


def test_search_contacts_matches_names_in_other_orders_and_without_accents(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"), helper_source=Path("/tmp/helper.swift"))
    directory = [contact_item("priya", name="Priya S. Raman"), contact_item("zoe", name="Zoë Lind")]
    monkeypatch.setattr(
        bridge, "_run_script", lambda script_name, *_: {"items": directory if script_name.startswith("list") else [], "total": len(directory)}
    )

    found = [[contact.contact_id for contact in bridge.search_contacts(query)] for query in ("Raman, Priya", "Priya Raman", "Zoe", "Priya Lind", "Pri", "...")]

    assert found == [["priya"], ["priya"], ["zoe"], [], [], []]


def test_search_contacts_prefers_direct_name_search(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        assert script_name == "search_contacts.applescript"
        assert args == ("Ave", "25")
        return {
            "items": [
                {
                    "contact_id": "contact-ave",
                    "name": "Avery (Ave) Sample",
                    "first_name": "",
                    "last_name": "",
                    "organization": "",
                    "phone_count": 1,
                    "email_count": 1,
                    "phones": [{"label": "Phone", "value": "(555) 010-0142"}],
                    "emails": [{"label": "Email", "value": "avery.sample@example.com"}],
                }
            ]
        }

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    contacts = bridge.search_contacts("Ave")

    assert len(contacts) == 1
    assert contacts[0].name == "Avery (Ave) Sample"


def test_get_contact_raises_when_missing(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        assert script_name == "get_contact.applescript"
        return {"found": False}

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    try:
        bridge.get_contact("contact-1")
    except ContactsBridgeError as exc:
        assert exc.error_code == "CONTACT_NOT_FOUND"
    else:
        raise AssertionError("Expected ContactsBridgeError")


def test_stop_process_handles_exit_before_terminate() -> None:
    class ExitedProcess:
        def terminate(self) -> None:
            raise ProcessLookupError

        def wait(self, timeout=None) -> int:
            return 0

    AppleContactsBridge(Path("/tmp/scripts"))._stop_process(ExitedProcess())


def test_run_script_rejects_oversized_output(monkeypatch, tmp_path) -> None:
    script_path = tmp_path / "permission_check.applescript"
    script_path.touch()
    bridge = AppleContactsBridge(tmp_path)
    real_popen = subprocess.Popen

    def noisy_popen(command, **kwargs):
        return real_popen([sys.executable, "-c", "print('x' * 1024)"], **kwargs)

    monkeypatch.setattr(contacts_bridge, "MAX_SCRIPT_OUTPUT_BYTES", 32)
    monkeypatch.setattr(contacts_bridge.subprocess, "Popen", noisy_popen)

    with pytest.raises(ContactsBridgeError) as exc_info:
        bridge._run_script(script_path.name)

    assert exc_info.value.error_code == "APPLESCRIPT_OUTPUT_TOO_LARGE"


def test_create_contact_serializes_methods(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))
    captured: dict[str, object] = {}

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        captured["script_name"] = script_name
        captured["args"] = args
        return {"contact_id": "contact-1", "name": "Alice Doe", "created": True}

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    result = bridge.create_contact(
        first_name="Alice",
        last_name="Doe",
        phones=[bridge._normalize_methods([{"label": "mobile", "value": "+15551234567"}])[0]],
        emails=[bridge._normalize_methods([{"label": "work", "value": "alice@example.com"}])[0]],
    )

    assert result.contact_id == "contact-1"
    assert captured["script_name"] == "create_contact.applescript"
    assert "+15551234567" in captured["args"][3]
    assert "alice@example.com" in captured["args"][4]


def test_update_contact_supports_no_change_sentinel(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))
    calls: list[tuple[str, tuple[str, ...]]] = []

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        calls.append((script_name, args))
        if script_name == "update_contact.applescript":
            return {"contact_id": "contact-1", "name": "Alice Doe", "updated": True}
        if script_name == "get_contact.applescript":
            return {
                "found": True,
                "contact": {
                    "contact_id": "contact-1",
                    "name": "Alice Doe",
                    "first_name": "Alice",
                    "last_name": "Doe",
                    "organization": "",
                    "phone_count": 1,
                    "email_count": 1,
                    "phones": [{"label": "mobile", "value": "+15551234567"}],
                    "emails": [{"label": "work", "value": "alice@example.com"}],
                    "note": "",
                },
            }
        raise AssertionError(f"Unexpected script {script_name}")

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    detail = bridge.update_contact("contact-1", first_name="Alicia")

    assert detail.first_name == "Alice"
    assert calls[0][0] == "update_contact.applescript"
    assert calls[0][1][4] == "__NOCHANGE__"
    assert calls[0][1][5] == "__NOCHANGE__"


@pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("osacompile") is None,
    reason="osacompile is only available on macOS",
)
def test_permission_check_script_compiles(tmp_path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    scripts_dir = repo_root / "src" / "apple_contacts_mcp" / "applescripts"
    # test_applescript_json.py compiles every script that has a pure handler; this one has none.
    scripts = (scripts_dir / "permission_check.applescript",)

    for script_path in scripts:
        compiled_path = tmp_path / f"{script_path.stem}.scpt"
        completed = subprocess.run(
            ["osacompile", "-o", str(compiled_path), str(script_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr or completed.stdout


def test_find_duplicates_groups_by_shared_email_and_name(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        if script_name == "list_contacts.applescript":
            return {
                "total": 2,
                "items": [
                    {
                        "contact_id": "contact-1",
                        "name": "Example Person",
                        "first_name": "Example",
                        "last_name": "Person",
                        "organization": "",
                        "phone_count": 1,
                        "email_count": 1,
                        "phones": [{"label": "mobile", "value": "+1 (555) 123-4567"}],
                        "emails": [{"label": "home", "value": "person@example.com"}],
                    },
                    {
                        "contact_id": "contact-2",
                        "name": "Example Person",
                        "first_name": "Example",
                        "last_name": "Person",
                        "organization": "",
                        "phone_count": 0,
                        "email_count": 1,
                        "phones": [],
                        "emails": [{"label": "work", "value": "person@example.com"}],
                    },
                ]
            }
        raise AssertionError(f"Unexpected script {script_name}")

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    groups = bridge.find_duplicates()

    assert len(groups) == 1
    assert groups[0].merge_recommended is True
    assert {contact.contact_id for contact in groups[0].contacts} == {"contact-1", "contact-2"}
    assert {item.kind for item in groups[0].evidence} >= {"name", "email"}


def test_directory_scan_rejects_total_above_bound(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))
    monkeypatch.setattr(
        bridge,
        "_run_script",
        lambda *args: {"items": [], "total": contacts_bridge.MAX_DIRECTORY_CONTACTS + 1},
    )

    with pytest.raises(ContactsBridgeError) as exc_info:
        list(bridge._iter_all_contacts())

    assert exc_info.value.error_code == "CONTACT_DIRECTORY_TOO_LARGE"


def test_directory_scan_rejects_short_page(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))
    monkeypatch.setattr(bridge, "_run_script", lambda *args: {"items": [], "total": 1})

    with pytest.raises(ContactsBridgeError) as exc_info:
        list(bridge._iter_all_contacts())

    assert exc_info.value.error_code == "INCOMPLETE_CONTACT_DIRECTORY"


def test_suggest_merge_candidates_filters_query(monkeypatch) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        if script_name == "list_contacts.applescript":
            return {
                "total": 3,
                "items": [
                    {
                        "contact_id": "contact-1",
                        "name": "Example Person",
                        "first_name": "Example",
                        "last_name": "Person",
                        "organization": "",
                        "phone_count": 0,
                        "email_count": 1,
                        "phones": [],
                        "emails": [{"label": "home", "value": "person@example.com"}],
                    },
                    {
                        "contact_id": "contact-2",
                        "name": "Example Person",
                        "first_name": "Example",
                        "last_name": "Person",
                        "organization": "",
                        "phone_count": 0,
                        "email_count": 1,
                        "phones": [],
                        "emails": [{"label": "work", "value": "person@example.com"}],
                    },
                    {
                        "contact_id": "contact-3",
                        "name": "Alice Doe",
                        "first_name": "Alice",
                        "last_name": "Doe",
                        "organization": "",
                        "phone_count": 0,
                        "email_count": 1,
                        "phones": [],
                        "emails": [{"label": "work", "value": "alice@example.com"}],
                    },
                ]
            }
        raise AssertionError(f"Unexpected script {script_name}")

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    groups = bridge.suggest_merge_candidates("example")

    assert len(groups) == 1
    assert all(contact.name == "Example Person" for contact in groups[0].contacts)


def test_applescript_permission_diagnostic_is_passive(tmp_path, monkeypatch):
    bridge = AppleContactsBridge(tmp_path)
    def forbidden(*args):
        raise AssertionError("Health must not send Apple Events")
    monkeypatch.setattr(bridge, "_run_script", forbidden)
    accessible, error = bridge.permission_diagnostic()
    assert accessible is False
    assert error.error_code == "AUTHORIZATION_UNKNOWN"


@pytest.mark.parametrize('payload,accessible,code', [
    ({'accessible': True, 'status': 'authorized'}, True, None),
    ({'accessible': False, 'status': 'denied'}, False, 'PERMISSION_DENIED'),
    ({'accessible': False, 'status': 'unknown'}, False, 'AUTHORIZATION_UNKNOWN'),
    ({}, False, 'INVALID_SCRIPT_OUTPUT'),
])
def test_native_permission_diagnostic_distinguishes_states(tmp_path, monkeypatch, payload, accessible, code):
    bridge = AppleContactsBridge(tmp_path, helper_source=tmp_path / 'helper.swift')
    monkeypatch.setattr(bridge, '_run_script', lambda *args: payload)
    actual, error = bridge.permission_diagnostic()
    assert actual is accessible
    assert (error.error_code if error else None) == code


def _bridge_with_people(monkeypatch, *people: tuple[str, str]) -> AppleContactsBridge:
    items = [
        {"contact_id": f"c{index}", "name": f"{first} {last}".strip(), "first_name": first, "last_name": last}
        for index, (first, last) in enumerate(people)
    ]
    bridge = AppleContactsBridge(Path("/tmp/scripts"))
    monkeypatch.setattr(bridge, "_run_script", lambda *args: {"items": items, "total": len(items)})
    return bridge


@pytest.mark.parametrize(
    "people",
    [
        [("伟", "王"), ("娜", "李"), ("强", "张")],
        [("Иван", "Петров"), ("Ольга", "Смирнова")],
        [("राम", "शर्मा"), ("रीमा", "वर्मा")],
        [("🎉", "🎂"), ("❤️", "⭐️")],
        [("- -", ""), ("( )", "")],
    ],
)
def test_unrelated_names_in_any_script_are_not_duplicates(monkeypatch, people) -> None:
    assert _bridge_with_people(monkeypatch, *people).find_duplicates() == []


@pytest.mark.parametrize(
    "people",
    [
        [("伟", "王"), ("伟", "王")],
        [("Иван", "Петров"), ("иван", "петров")],
        [("José", "Núñez"), ("Jose", "Nunez")],
        [("Jose\u0301", "Nu\u0301n\u0303ez"), ("José", "Núñez")],
        [("Zoë", "Weiß"), ("Zoe", "Weiss")],
    ],
)
def test_same_full_name_is_a_strong_duplicate(monkeypatch, people) -> None:
    groups = _bridge_with_people(monkeypatch, *people).suggest_merge_candidates()

    assert [{contact.contact_id for contact in group.contacts} for group in groups] == [{"c0", "c1"}]


def test_accents_outside_latin_still_tell_names_apart(monkeypatch) -> None:
    assert _bridge_with_people(monkeypatch, ("かき", "山田"), ("がき", "鈴木")).find_duplicates() == []


@pytest.mark.parametrize("last_names", [["Rivera", "Stone", "Webb", "Young", "Zimmer", "Quill"], [""] * 6])
@pytest.mark.parametrize("first_name", ["Alex", "Mary Ann", "Иван"])
def test_sharing_only_a_first_name_is_a_weak_match(monkeypatch, first_name, last_names) -> None:
    bridge = _bridge_with_people(monkeypatch, *[(first_name, last_name) for last_name in last_names])

    groups = bridge.find_duplicates()

    assert len(groups) == 1
    assert groups[0].confidence < 0.9
    assert bridge.suggest_merge_candidates() == []


def test_a_limit_keeps_the_strongest_duplicates_and_says_there_are_more(monkeypatch) -> None:
    # One match on a full name, and a weaker one on the word Lee.
    bridge = _bridge_with_people(monkeypatch, ("Ann", "Smith"), ("Ann", "Smith"), ("Bo", "Lee"), ("Cy", "Lee"))
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    everything, first = tools.contacts_find_duplicates(), tools.contacts_find_duplicates(limit=1)

    assert (everything.count, everything.has_more) == (2, False)
    assert (first.count, first.has_more) == (1, True)
    assert {contact.name for contact in first.groups[0].contacts} == {"Ann Smith"}
    assert tools.contacts_find_duplicates(limit=0).error.error_code == "INVALID_INPUT"
