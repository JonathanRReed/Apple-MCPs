from pathlib import Path

import pytest

from apple_contacts_mcp.contacts_bridge import AppleContactsBridge, ContactsBridgeError
from apple_contacts_mcp.models import ContactMethod


def contact_item(contact_id: str, *, phone: str = "", email: str = "") -> dict[str, object]:
    phones = [{"label": "mobile", "value": phone}] if phone else []
    emails = [{"label": "work", "value": email}] if email else []
    return {
        "contact_id": contact_id,
        "name": f"Person {contact_id}",
        "first_name": "Person",
        "last_name": contact_id,
        "organization": "",
        "phone_count": len(phones),
        "email_count": len(emails),
        "phones": phones,
        "emails": emails,
    }


def bridge_with(monkeypatch, directory: list[dict[str, object]]) -> AppleContactsBridge:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        if script_name == "search_contacts.applescript":
            return {"items": []}
        if script_name == "get_contact.applescript":
            return {"found": True, "contact": next({**item, "note": ""} for item in directory if item["contact_id"] == args[0])}
        limit, offset = map(int, args)
        return {"items": directory[offset : offset + limit], "total": len(directory)}

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    return bridge


def test_an_email_resolves_only_to_its_exact_owner(monkeypatch) -> None:
    longer, owner = contact_item("longer", email="xann@example.com"), contact_item("owner", email="ann@example.com")

    recipient = bridge_with(monkeypatch, [longer, owner]).resolve_message_recipient("ann@example.com", channel="email")
    assert (recipient.contact.contact_id, recipient.recipient_value) == ("owner", "ann@example.com")

    with pytest.raises(ContactsBridgeError) as error:
        bridge_with(monkeypatch, [longer]).resolve_message_recipient("ann@example.com", channel="email")
    assert error.value.error_code == "CONTACT_NOT_FOUND"


@pytest.mark.parametrize(
    ("others", "stored", "query"),
    [
        (["+1 555 123 45678"], "+1 555 123 4567", "5551234567"),
        (["+1 (999) 123-4567"], "+1 (555) 123-4567", "+1 555 123 4567"),
        (["(212) 555-1234", "(310) 555-1234"], "555 1234", "555-1234"),
        (["+1 555 123 4567"], "12345", "12345"),
        ([], "+34 612 345 678", "612345678"),
        ([], "+44 (0)20 7946 0958", "20 7946 0958"),
        ([], "(555) 123-4567", "+1 555 123 4567"),
    ],
)
def test_a_phone_number_resolves_to_its_exact_owner(monkeypatch, others, stored, query) -> None:
    directory = [contact_item(f"other-{index}", phone=phone) for index, phone in enumerate(others)]
    bridge = bridge_with(monkeypatch, [*directory, contact_item("owner", phone=stored)])

    recipient = bridge.resolve_message_recipient(query)

    assert (recipient.contact.contact_id, recipient.recipient_value) == ("owner", stored)


@pytest.mark.parametrize(
    ("stored", "query", "code"),
    [
        (["+1 555 123 45678"], "5551234567", "CONTACT_NOT_FOUND"),
        (["+1 (555) 123-4567"], "9991234567", "CONTACT_NOT_FOUND"),
        (["+1 (555) 123-4567"], "1234567", "CONTACT_NOT_FOUND"),
        (["+999 612 345 678"], "612345678", "CONTACT_NOT_FOUND"),
        (["+44 0 0 20 7946 0958"], "20 7946 0958", "CONTACT_NOT_FOUND"),
        (["+34 612 345 678", "612345678"], "612345678", "AMBIGUOUS_CONTACT"),
        (["555-123-4567 x5", "+1 555-123-4567 x5"], "555-123-4567 x5", "AMBIGUOUS_CONTACT"),
        # A short code that is only part of a number.
        (["+1 555 123 4567"], "1234", "AMBIGUOUS_PHONE_NUMBER"),
    ],
)
def test_a_phone_number_without_one_exact_owner_is_refused(monkeypatch, stored, query, code) -> None:
    bridge = bridge_with(monkeypatch, [contact_item(f"c{index}", phone=phone) for index, phone in enumerate(stored)])

    with pytest.raises(ContactsBridgeError) as error:
        bridge.resolve_message_recipient(query)

    assert error.value.error_code == code


@pytest.mark.parametrize("field", ["phones", "emails"])
@pytest.mark.parametrize("value", ["", "   "])
def test_update_contact_refuses_blank_method_value(monkeypatch, field, value) -> None:
    bridge = AppleContactsBridge(Path("/tmp/scripts"))
    monkeypatch.setattr(bridge, "_run_script", lambda *args: pytest.fail("script must not run"))

    with pytest.raises(ContactsBridgeError) as error:
        bridge.update_contact("contact-1", **{field: [ContactMethod(label="mobile", value=value)]})

    assert error.value.error_code == "INVALID_INPUT"


def ann(**overrides: object) -> dict[str, object]:
    return {
        **contact_item("ann"),
        "name": "Ann Example",
        "phones": [{"label": "home", "value": "+1 (212) 555-0100"}, {"label": "mobile", "value": "+1 (917) 555-0199"}],
        "emails": [{"label": "home", "value": "ann@home.com"}, {"label": "work", "value": "ann@work.com"}],
        **overrides,
    }


@pytest.mark.parametrize("channel", ["phone", "any"])
def test_resolving_a_phone_returns_that_phone_not_the_first(monkeypatch, channel) -> None:
    bridge = bridge_with(monkeypatch, [ann()])

    recipient = bridge.resolve_message_recipient("917-555-0199", channel=channel)

    assert recipient.contact.contact_id == "ann"
    assert recipient.recipient_kind == "phone"
    assert (recipient.recipient_label, recipient.recipient_value) == ("mobile", "+1 (917) 555-0199")


@pytest.mark.parametrize("channel", ["email", "any"])
def test_resolving_an_email_returns_that_email_ignoring_case(monkeypatch, channel) -> None:
    bridge = bridge_with(monkeypatch, [ann()])

    recipient = bridge.resolve_message_recipient("ANN@work.com", channel=channel)

    assert recipient.recipient_kind == "email"
    assert (recipient.recipient_label, recipient.recipient_value) == ("work", "ann@work.com")


def test_one_number_stored_twice_in_different_forms_is_not_ambiguous(monkeypatch) -> None:
    bridge = bridge_with(monkeypatch, [ann(phones=[
        {"label": "home", "value": "+1 (212) 555-0100"},
        {"label": "iPhone", "value": "(917) 555-0199"},
        {"label": "mobile", "value": "+1 917 555 0199"},
    ])])

    recipient = bridge.resolve_message_recipient("+19175550199")

    assert recipient.recipient_value == "+1 917 555 0199"


@pytest.mark.parametrize("national", [[], [{"label": "home", "value": "6123456789"}]])
def test_two_different_numbers_of_one_contact_matching_a_query_are_ambiguous(monkeypatch, national) -> None:
    bridge = bridge_with(monkeypatch, [ann(phones=[
        *national,
        {"label": "US", "value": "+1 612 345 6789"},
        {"label": "UK", "value": "+44 612 345 6789"},
    ])])

    with pytest.raises(ContactsBridgeError) as error:
        bridge.resolve_message_recipient("612 345 6789")

    assert error.value.error_code == "AMBIGUOUS_PHONE_NUMBER"


def test_ambiguous_name_lists_candidates_without_their_methods(monkeypatch) -> None:
    people = [contact_item(f"id-{index}", phone=f"+1 555 010 000{index}") | {"first_name": "Alex", "name": f"Alex {index}"} for index in range(7)]
    bridge = bridge_with(monkeypatch, people)
    monkeypatch.setattr(bridge, "search_contacts", lambda query, limit: [bridge._normalize_summary(item) for item in people])

    with pytest.raises(ContactsBridgeError) as error:
        bridge.resolve_message_recipient("Alex")

    assert error.value.error_code == "AMBIGUOUS_CONTACT"
    assert "Alex 0 (contact_id: id-0); Alex 1 (contact_id: id-1)" in error.value.message
    assert "id-4" in error.value.message and "id-5" not in error.value.message
    assert "and 2 more" in error.value.message
    assert "555" not in error.value.message


@pytest.mark.parametrize(
    ("stored", "query", "channel"),
    [({"phone": "+1 555 123 4567"}, "5551234567", "phone"), ({"email": "Desk@example.com"}, "desk@example.com", "email")],
)
def test_ambiguous_method_names_the_stored_method_that_matched(monkeypatch, stored, query, channel) -> None:
    bridge = bridge_with(monkeypatch, [contact_item("one", **stored), contact_item("two", **stored)])

    with pytest.raises(ContactsBridgeError) as error:
        bridge.resolve_message_recipient(query, channel=channel)

    value = next(iter(stored.values()))
    assert f"Person one (contact_id: one, {value}); Person two (contact_id: two, {value})" in error.value.message


def test_ambiguous_name_says_where_each_candidate_works(monkeypatch) -> None:
    people = [contact_item("one") | {"organization": "Brightloom"}, contact_item("two") | {"organization": "Ridge Climbing Gym"}, contact_item("three")]
    bridge = bridge_with(monkeypatch, people)
    monkeypatch.setattr(bridge, "search_contacts", lambda query, limit: [bridge._normalize_summary(item) for item in people])

    with pytest.raises(ContactsBridgeError) as error:
        bridge.resolve_message_recipient("Pers")

    assert "Person one, Brightloom (contact_id: one); Person two, Ridge Climbing Gym (contact_id: two); Person three (contact_id: three)" in error.value.message


def test_candidates_with_the_same_name_and_organization_show_what_differs(monkeypatch) -> None:
    same = {"name": "Dana Moreau", "organization": "Brightloom"}
    people = [
        contact_item("one", phone="+1 415 555 0121", email="dana@one.example") | same,
        contact_item("two", phone="+1 212 555 0121", email="dana@two.example") | same,
        contact_item("three", phone="+1 415 555 0133") | same,
        contact_item("four", phone="+1 415 555 0144"),
    ]
    bridge = bridge_with(monkeypatch, people)
    monkeypatch.setattr(bridge, "search_contacts", lambda query, limit: [bridge._normalize_summary(item) for item in people])

    with pytest.raises(ContactsBridgeError) as error:
        bridge.resolve_message_recipient("Da")

    # Two share a phone ending, so their email addresses tell them apart.
    assert "(contact_id: one, dana@one.example)" in error.value.message
    assert "(contact_id: two, dana@two.example)" in error.value.message
    assert "(contact_id: three, phone ending 0133)" in error.value.message
    assert "Person four (contact_id: four)" in error.value.message


def _named(monkeypatch, name: str, organization: str = "") -> AppleContactsBridge:
    first, _, last = name.partition(" ")
    person = contact_item("c1", phone="+1 555 010 0001") | {"name": name, "first_name": first, "last_name": last, "organization": organization}
    bridge = bridge_with(monkeypatch, [person])
    monkeypatch.setattr(bridge, "search_contacts", lambda query, limit: [bridge._normalize_summary(person)])
    return bridge


@pytest.mark.parametrize(
    ("query", "name", "organization"),
    [("Ann", "Joanna Lee", ""), ("Jon", "Jonathan Reyes", ""), ("Bright", "Dana Moreau", "Brightloom")],
)
def test_the_only_partial_match_is_refused_and_named(monkeypatch, query, name, organization) -> None:
    with pytest.raises(ContactsBridgeError) as error:
        _named(monkeypatch, name, organization).resolve_message_recipient(query)

    assert error.value.error_code == "AMBIGUOUS_CONTACT"
    assert f"The closest match is {name} (contact_id: c1)" in error.value.message


@pytest.mark.parametrize(
    ("query", "name", "organization"),
    [
        ("joanna", "Joanna Lee", ""), ("Lee, Joanna", "Joanna Lee", ""), ("Zoe", "Zoë Park", ""), ("Jean", "Jean-Luc Picard", ""),
        ("O'Brien", "Miles O\u2019Brien", ""), ("Mary", "Mary Jane Watson", ""), ("Dana Brightloom", "Dana Moreau", "Brightloom"), ("Brightloom", "Dana Moreau", "Brightloom"),
    ],
)
def test_whole_words_of_a_name_still_find_the_person(monkeypatch, query, name, organization) -> None:
    assert _named(monkeypatch, name, organization).resolve_message_recipient(query).contact.name == name
