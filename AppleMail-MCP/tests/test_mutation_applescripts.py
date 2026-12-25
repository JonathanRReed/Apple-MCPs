"""Issue #23 guards and safe native checks; these never execute Mail mutations.

Source checks prevent reintroducing the live-list lookup pattern. On macOS we
also compile the actual packaged scripts and execute only their pure handlers.
Neither kind of check replaces a live Mail/Gmail round-trip test.
"""

import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "src" / "apple_mail_mcp" / "applescripts"
LOOKUP_SCRIPTS = (
    "delete_message.applescript",
    "move_message.applescript",
    "get_message.applescript",
    "mark_message.applescript",
    "reply_message.applescript",
    "forward_message.applescript",
    "save_attachments.applescript",
)
SENDER_SCRIPTS = (
    "compose_draft.applescript",
    "send_message.applescript",
    "reply_message.applescript",
    "forward_message.applescript",
)


@pytest.mark.parametrize("name", LOOKUP_SCRIPTS)
def test_lookup_resolves_objects_instead_of_retaining_live_loop_references(name):
    source = (SCRIPTS / name).read_text()
    code = "\n".join(line.split("--", 1)[0] for line in source.splitlines())
    assert not re.search(r"repeat\s+with\s+(?:theAccount|theMailbox|theMessage)\s+in", code, re.IGNORECASE)
    assert "(get every account whose name is accountName)" in code
    assert "(get every mailbox of sourceAccount whose name is mailboxName)" in code
    assert "(get first message of sourceMailbox whose id is numericMessageId)" in code
    assert 'if errorNumber is in {-1728, -1719} then error "MESSAGE_NOT_FOUND"' in code
    # Walking `id of` every message took minutes on a few-thousand-message mailbox.
    assert not re.search(r"id of \w+\) as text\) is appleId", code)
    assert 'error "INVALID_MESSAGE_ID"' in code
    assert 'if (id of targetMessage) is not numericMessageId then error "MESSAGE_ID_MISMATCH"' in code
    if name == "move_message.applescript":
        assert "(get every account whose name is targetAccountName)" in code
        assert "(get every mailbox of destAccount whose name is targetMailboxName)" in code
        assert code.index("set destMailbox to") < code.index("set targetMessage to")


@pytest.mark.parametrize(
    ("name", "message"),
    [("send_message.applescript", "newMessage"), ("reply_message.applescript", "replyMessage"), ("forward_message.applescript", "forwardMessage")],
)
def test_send_requires_recipients_and_checks_boolean_false(name, message):
    source = (SCRIPTS / name).read_text()
    guard = source.index('if recipientCount is 0 then error "NO_RECIPIENTS"')
    send = source.index(f"set sendResult to send {message}")
    for kind in ("to", "cc", "bcc"):
        assert source.index(f"count of {kind} recipients of {message}") < guard
    check = source.index('if class of sendResult is boolean and sendResult is false then error "SEND_NOT_CONFIRMED"')
    assert guard < send < check < source.index("on error number -2753", check)


@pytest.fixture(scope="module", params=LOOKUP_SCRIPTS)
def compiled_script(request, tmp_path_factory):
    if sys.platform != "darwin":
        pytest.skip("AppleScript compilation and execution require macOS")
    destination = tmp_path_factory.mktemp("mail-script") / (request.param + ".scpt")
    result = subprocess.run(
        ["osacompile", "-o", str(destination), str(SCRIPTS / request.param)],
        capture_output=True, text=True, timeout=45, check=False,
    )
    assert result.returncode == 0, result.stderr
    return destination


def run_pure_handler(compiled_script, body, *args):
    harness = (
        "on run argv\n"
        "    set subjectScript to load script (POSIX file (item 1 of argv))\n"
        f"    {body}\n"
        "end run\n"
    )
    return subprocess.run(
        ["osascript", "-", str(compiled_script), *args],
        input=harness, capture_output=True, text=True, timeout=15, check=False,
    )


def test_native_resolver_materializes_the_selected_value(compiled_script):
    result = run_pure_handler(compiled_script, '''set matches to {"Original"}
    set chosen to subjectScript's requireSingleMatch(matches, "MISSING", "AMBIGUOUS")
    set item 1 of matches to "Changed"
    return chosen''')
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "Original"


@pytest.mark.parametrize("compiled_script", ["delete_message.applescript"], indirect=True)
@pytest.mark.parametrize("items,error", [('{}', "MISSING"), ('{"a", "b"}', "AMBIGUOUS")])
def test_native_resolver_rejects_missing_and_ambiguous_targets(compiled_script, items, error):
    result = run_pure_handler(
        compiled_script,
        f'return subjectScript\'s requireSingleMatch({items}, "MISSING", "AMBIGUOUS")',
    )
    assert result.returncode != 0
    assert error in result.stderr


def test_read_settles_a_duplicate_mailbox_name_by_message_id_but_mutations_do_not():
    """An account can hold two mailboxes with one name (a nested second INBOX).

    Reading resolves it through the unique message id; every script that changes
    mail or opens a reply or forward keeps refusing.
    """
    def code_of(name):
        return "\n".join(line.split("--", 1)[0] for line in (SCRIPTS / name).read_text().splitlines())

    read = code_of("get_message.applescript")
    assert "my mailboxHoldingMessage((get every mailbox of sourceAccount whose name is mailboxName), numericMessageId)" in read
    assert "(get every message of candidateMailbox whose id is numericMessageId)" in read
    for name in set(LOOKUP_SCRIPTS) - {"get_message.applescript", "save_attachments.applescript"}:
        mutation = code_of(name)
        assert "mailboxHoldingMessage" not in mutation
        assert '"MAILBOX_NOT_FOUND", "MAILBOX_AMBIGUOUS")' in mutation


@pytest.fixture(scope="module")
def compiled_get_message(tmp_path_factory):
    if sys.platform != "darwin":
        pytest.skip("AppleScript compilation and execution require macOS")
    destination = tmp_path_factory.mktemp("mail-read-script") / "get_message.scpt"
    result = subprocess.run(
        ["osacompile", "-o", str(destination), str(SCRIPTS / "get_message.applescript")],
        capture_output=True, text=True, timeout=45, check=False,
    )
    assert result.returncode == 0, result.stderr
    return destination


def test_read_resolver_returns_the_only_mailbox_without_asking_mail(compiled_get_message):
    result = run_pure_handler(compiled_get_message, 'return subjectScript\'s mailboxHoldingMessage({"Only"}, 42)')
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "Only"


def test_read_resolver_reports_a_missing_mailbox(compiled_get_message):
    result = run_pure_handler(compiled_get_message, "return subjectScript's mailboxHoldingMessage({}, 42)")
    assert result.returncode != 0
    assert "MAILBOX_NOT_FOUND" in result.stderr


def resolve_among_duplicates(compiled_get_message, mailboxes, answer):
    """Run the real resolver over same-named mailboxes with Mail's answer stubbed.

    `mailboxHoldsMessage` is the resolver's only call into Mail. The child script
    replaces it, so nothing here launches or reads Mail.
    """
    source = (SCRIPTS / "get_message.applescript").read_text()
    resolver = source[source.index("on mailboxHoldingMessage("):source.index("end mailboxHoldingMessage")]
    assert "on mailboxHoldsMessage(candidateMailbox, numericMessageId)" in source
    assert "my mailboxHoldsMessage(candidateMailbox, numericMessageId)" in resolver
    assert "application" not in resolver
    return run_pure_handler(compiled_get_message, f'''script stubbedMail
        property parent : subjectScript
        on mailboxHoldsMessage(candidateMailbox, numericMessageId)
            if numericMessageId is not 42 then error "the resolver passed the wrong id"
            {answer}
        end mailboxHoldsMessage
    end script
    return stubbedMail's mailboxHoldingMessage({mailboxes}, 42)''')


REAL_INBOX_FAILS = 'if candidateMailbox is "INBOX (real)" then error "Mail got an error" number {}\n            return {}'


@pytest.mark.parametrize(("answer", "expected"), [
    pytest.param('return candidateMailbox is "INBOX (imported)"', "INBOX (imported)", id="one-holds-it"),
    pytest.param("return false", "MESSAGE_NOT_FOUND", id="none-holds-it"),
    pytest.param("return true", "MAILBOX_AMBIGUOUS", id="both-hold-it"),
    # A mailbox that did not answer may hold the message, so this is not "not found".
    pytest.param(REAL_INBOX_FAILS.format(-1712, "false"), "(-1712)", id="one-timed-out-and-the-other-lacks-it"),
    pytest.param(REAL_INBOX_FAILS.format(-1712, "true"), "INBOX (imported)", id="one-timed-out-and-the-other-holds-it"),
    # -1728 is Mail's "can't get that object": this mailbox has no such message.
    pytest.param(REAL_INBOX_FAILS.format(-1728, "false"), "MESSAGE_NOT_FOUND", id="neither-has-such-a-message"),
])
def test_read_resolver_settles_two_mailboxes_with_one_name(compiled_get_message, answer, expected):
    result = resolve_among_duplicates(compiled_get_message, '{"INBOX (real)", "INBOX (imported)"}', answer)
    if expected == "INBOX (imported)":
        assert (result.returncode, result.stdout.strip()) == (0, expected), result.stderr
    else:
        assert result.returncode != 0
        assert expected in result.stderr
        assert expected == "MESSAGE_NOT_FOUND" or "MESSAGE_NOT_FOUND" not in result.stderr


@pytest.mark.parametrize("compiled_script", ["delete_message.applescript"], indirect=True)
def test_native_message_id_is_parsed_without_rounding(compiled_script):
    result = run_pure_handler(compiled_script, "return subjectScript's parseMessageID(item 2 of argv)", "12345")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "12345"


@pytest.mark.parametrize("compiled_script", ["delete_message.applescript"], indirect=True)
@pytest.mark.parametrize("value", ["", "1.5", "-1", "1e2", "NaN", "99999999999999999999999999"])
def test_native_message_id_rejects_invalid_values(compiled_script, value):
    result = run_pure_handler(compiled_script, "return subjectScript's parseMessageID(item 2 of argv)", value)
    assert result.returncode != 0
    assert "INVALID_MESSAGE_ID" in result.stderr


@pytest.mark.parametrize("name", SENDER_SCRIPTS)
def test_sender_scripts_set_mail_sender_before_touching_system_events(name):
    """`from_account` must go through Mail's `sender` property; System Events is a fallback only."""
    source = (SCRIPTS / name).read_text()
    code = "\n".join(line.split("--", 1)[0] for line in source.splitlines())
    assert "on applySender(theMessage, senderRaw, senderEmail, senderString)" in code
    assert "set sender of theMessage to senderString" in code
    # The raw account name is never written to `sender`; Mail ignores it.
    assert not re.search(r"set sender of \w+ to senderRaw", code)
    assert code.count("my selectSenderPopup(") == 1
    assert "my applySender(" in code
    assert "my senderStringForAccount(senderEmail, my fullNameForAccount(matchedAccount))" in code
    assert "my emailForAccount(matchedAccount, senderRaw)" in code
    assert 'if senderEmail is not "" then\n        set currentSender to ""' in code
    assert "if my senderAddress(currentSender) is senderEmail then" in code
    assert "my senderMatches(currentSender" not in code


@pytest.mark.parametrize("name", SENDER_SCRIPTS)
def test_sender_scripts_resolve_the_account_before_opening_a_compose_window(name):
    code = (SCRIPTS / name).read_text()
    run_handler = code[code.index("on run argv"):]
    resolve = run_handler.index("my resolveAccountBySender(senderRaw)")
    compose = min(
        run_handler.index(marker)
        for marker in ("make new outgoing message", "reply targetMessage", "forward targetMessage")
        if marker in run_handler
    )
    assert resolve < compose


@pytest.fixture(scope="module", params=SENDER_SCRIPTS)
def compiled_sender_script(request, tmp_path_factory):
    if sys.platform != "darwin":
        pytest.skip("AppleScript compilation and execution require macOS")
    destination = tmp_path_factory.mktemp("mail-sender-script") / (request.param + ".scpt")
    result = subprocess.run(
        ["osacompile", "-o", str(destination), str(SCRIPTS / request.param)],
        capture_output=True, text=True, timeout=45, check=False,
    )
    assert result.returncode == 0, result.stderr
    return destination


@pytest.mark.parametrize("compiled_sender_script", ["compose_draft.applescript"], indirect=True)
@pytest.mark.parametrize(
    ("email", "name", "expected"),
    [
        ("me@example.com", "Jonathan Reed", "Jonathan Reed <me@example.com>"),
        ("me@example.com", "", "me@example.com"),
        ("me@example.com", "Reed, Jonathan", '"Reed, Jonathan" <me@example.com>'),
        ("me@example.com", 'Jon "JR" Reed', '"Jon \\"JR\\" Reed" <me@example.com>'),
        ("", "Jonathan Reed", ""),
    ],
)
def test_sender_string_quotes_display_names_and_never_uses_the_account_name(compiled_sender_script, email, name, expected):
    result = run_pure_handler(
        compiled_sender_script,
        "return subjectScript's senderStringForAccount(item 2 of argv, item 3 of argv)",
        email,
        name,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.rstrip("\n") == expected


@pytest.mark.parametrize("compiled_sender_script", ["compose_draft.applescript"], indirect=True)
@pytest.mark.parametrize(
    ("sender", "expected"),
    [
        ("Jonathan Reed <me@example.com>", "me@example.com"),
        ('"Reed, Jonathan" <me@example.com>', "me@example.com"),
        ("  me@example.com ", "me@example.com"),
        ("", ""),
    ],
)
def test_sender_address_extracts_the_angle_bracket_address(compiled_sender_script, sender, expected):
    result = run_pure_handler(compiled_sender_script, "return subjectScript's senderAddress(item 2 of argv)", sender)
    assert result.returncode == 0, result.stderr
    assert result.stdout.rstrip("\n") == expected


def test_recipient_addresses_are_read_through_mail():
    # Outside a Mail tell block `address` is not Mail's term, so the read fails
    # inside its try and every message reports no recipients.
    handler = (SCRIPTS / "get_message.applescript").read_text().split("on joinRecipientAddresses", 1)[1].split("end joinRecipientAddresses", 1)[0]
    assert 'tell application "Mail" to set recipientAddress to address of recipientItem' in handler


@pytest.mark.parametrize(("name", "variable"), (("reply_message.applescript", "replyMessage"), ("forward_message.applescript", "forwardMessage")))
def test_reply_and_forward_never_read_the_outgoing_content(name, variable):
    # In Mail, reading `content` of a new reply or forward makes the next write
    # to it do nothing, so the body is lost and a blank message goes out.
    code = "\n".join(line.split("--", 1)[0] for line in (SCRIPTS / name).read_text().splitlines())
    uses = re.findall(rf"^.*\bcontent of {variable}\b.*$", code, re.MULTILINE)
    assert uses
    for line in uses:
        assert re.fullmatch(rf"\s*(set content of {variable} to \w+|tell content of {variable})", line), line


@pytest.mark.parametrize("name", ("reply_message.applescript", "forward_message.applescript"))
def test_reply_and_forward_send_only_when_asked(name):
    code = "\n".join(line.split("--", 1)[0] for line in (SCRIPTS / name).read_text().splitlines())
    assert 'if (count of argv) ≥ 7 then set sendNow to ((item 7 of argv) is not "false")' in code
    sends = list(re.finditer(r"^[ \t]*(?:set \w+ to )?send \w+$", code, re.MULTILINE))
    assert len(sends) == 1
    send_branch = code.index("if sendNow then\n")
    draft_branch = code.index("\n        else\n", send_branch)
    assert send_branch < sends[0].start() < draft_branch
    assert re.match(r"\s*else\s+try\s+save \w+", code[draft_branch:])
    assert "return my boolText(sendNow)" in code


DRAFT_SCRIPTS = (
    ("compose_draft.applescript", "newMessage", "if draftSaved then"),
    ("reply_message.applescript", "replyMessage", "if draftSaved and not showDraft then"),
    ("forward_message.applescript", "forwardMessage", "if draftSaved and not showDraft then"),
)


@pytest.mark.parametrize(("name", "variable", "guard"), DRAFT_SCRIPTS)
def test_draft_scripts_hide_only_a_saved_draft_and_never_close(name, variable, guard):
    # Issue #103. On macOS 27 a hidden draft that is never saved reaches Drafts
    # only at Mail's next autosave. Closing the draft or its window while the
    # save is still running deletes it. So a draft is saved, then hidden, and
    # one Mail failed to save stays on screen instead of vanishing unsaved.
    code = "\n".join(line.split("--", 1)[0] for line in (SCRIPTS / name).read_text().splitlines())
    run_handler = code[code.index("on run argv"):]
    assert run_handler.index("set draftSaved to false") < run_handler.index(f"save {variable}")
    assert re.search(rf"try\s*save {variable}\s*set draftSaved to true\s*end try", run_handler)
    assert re.search(rf"{re.escape(guard)}\s*try\s*set visible of {variable} to false", run_handler)
    assert run_handler.count(f"set visible of {variable} to false") == 1
    assert not re.search(r"^\s*close\b", code, re.MULTILINE)


def test_compose_draft_refuses_to_report_an_unsaved_draft_that_has_no_window():
    # A hidden draft without a sender never has a window. If Mail does not
    # save it, nobody can find it, so the script must fail and say to check
    # Drafts before retrying (Mail may still autosave it).
    code = "\n".join(line.split("--", 1)[0] for line in (SCRIPTS / "compose_draft.applescript").read_text().splitlines())
    assert re.search(r'else if not openInWindow then\s*error "DRAFT_SAVE_UNCONFIRMED: [^"]*check Drafts[^"]*before retrying', code)


@pytest.mark.parametrize(("name", "variable"), (("reply_message.applescript", "replyMessage"), ("forward_message.applescript", "forwardMessage")))
def test_reply_and_forward_report_whether_the_draft_window_is_open(name, variable):
    code = "\n".join(line.split("--", 1)[0] for line in (SCRIPTS / name).read_text().splitlines())
    run_handler = code[code.index("on run argv"):]
    draft_branch = run_handler.split(f"send {variable}", 1)[1]
    assert f"set draftVisible to visible of {variable}" in draft_branch
    assert run_handler.count(f"visible of {variable}") == 2
    assert run_handler.index("set draftVisible to true") < run_handler.index("if sendNow then")
    assert "& fieldSeparator & my boolText(draftVisible) & recordSeparator" in run_handler


def test_compose_draft_with_a_sender_starts_in_a_window_and_is_hidden_after_the_save():
    # The From pop-up fallback clicks in Mail's front window, and on macOS 27
    # Mail ignores `set visible ... to true` on a draft created hidden. So a
    # draft with from_account must start visible, or the fallback would click
    # in some other window. Hidden drafts without a sender never open one.
    code = "\n".join(line.split("--", 1)[0] for line in (SCRIPTS / "compose_draft.applescript").read_text().splitlines())
    run_handler = code[code.index("on run argv"):]
    assert re.search(r'set openInWindow to shouldBeVisible\s*if senderRaw is not "" then\s*set openInWindow to true', run_handler)
    assert "make new outgoing message with properties {visible:openInWindow," in run_handler
    assert not re.search(r"set visible of \w+ to true", code)
    assert run_handler.index("my applySender(") < run_handler.index("save newMessage") < run_handler.index("set visible of newMessage to false")


@pytest.mark.parametrize(("name", "position"), (("reply_message.applescript", 8), ("forward_message.applescript", 9)))
def test_reply_and_forward_keep_the_draft_window_unless_told_to_hide_it(name, position):
    code = (SCRIPTS / name).read_text()
    assert "set showDraft to true" in code
    assert f'if (count of argv) ≥ {position} then set showDraft to ((item {position} of argv) is not "false")' in code


def compile_script(name, tmp_path):
    if sys.platform != "darwin":
        pytest.skip("AppleScript compilation and execution require macOS")
    destination = tmp_path / (name + ".scpt")
    result = subprocess.run(
        ["osacompile", "-o", str(destination), str(SCRIPTS / name)],
        capture_output=True, text=True, timeout=45, check=False,
    )
    assert result.returncode == 0, result.stderr
    return destination


def test_send_message_compiles(tmp_path):
    compile_script("send_message.applescript", tmp_path)


def test_received_date_becomes_the_same_instant_in_any_date_format(tmp_path):
    from apple_mail_mcp.mail_bridge import _parse_date

    result = run_pure_handler(
        compile_script("get_message.applescript", tmp_path),
        "set theDate to current date\n"
        "    set day of theDate to 1\n"
        "    set year of theDate to 2026\n"
        "    set month of theDate to (item 2 of argv) as integer\n"
        "    set day of theDate to (item 3 of argv) as integer\n"
        "    set time of theDate to 9 * hours\n"
        "    return subjectScript's localISODate(theDate)",
        "2", "9",
    )

    assert result.returncode == 0, result.stderr
    assert _parse_date(result.stdout.strip()) == datetime(2026, 2, 9, 9).timestamp()


def test_reading_one_message_does_not_load_foundation():
    # Loading it costs more processor time than the rest of the script.
    source = (SCRIPTS / "get_message.applescript").read_text()
    assert "current application" not in source and "use framework" not in source


@pytest.mark.parametrize("compiled_script", ["reply_message.applescript"], indirect=True)
@pytest.mark.parametrize(("actual", "unapproved"), [
    ('{"A@Example.com", "b@example.com"}', ""),
    ('{"a@example.com", "stranger@example.net"}', "stranger@example.net"),
    ("{}", ""),
])
def test_reply_is_held_to_the_approved_recipients(compiled_script, actual, unapproved):
    result = run_pure_handler(
        compiled_script,
        f"return subjectScript's firstUnapprovedAddress({actual}, (item 2 of argv))",
        "a@example.com\x1db@example.com",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == unapproved


@pytest.mark.parametrize("compiled_sender_script", SENDER_SCRIPTS, indirect=True)
@pytest.mark.parametrize(
    ("candidate", "sender_raw", "sender_email", "expected"),
    [
        ("me@example.com", "Work", "me@example.com", "true"),
        ("Jonathan Reed <ME@EXAMPLE.COM>", "Work", "me@example.com", "true"),
        ("notme@example.com", "Work", "me@example.com", "false"),
        ("me@example.com.evil.test", "Work", "me@example.com", "false"),
        ("Work Account", "Work", "me@example.com", "false"),
        ("Work", "Work", "", "false"),
        ("evil@example.com <me@example.com> extra", "Work", "me@example.com", "false"),
        ("Name <a@example.com> <me@example.com>", "Work", "me@example.com", "false"),
    ],
)
def test_sender_matching_requires_exact_canonical_email(compiled_sender_script, candidate, sender_raw, sender_email, expected):
    result = run_pure_handler(
        compiled_sender_script,
        "return (subjectScript's senderMatches(item 2 of argv, item 3 of argv, item 4 of argv)) as text",
        candidate,
        sender_raw,
        sender_email,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


@pytest.mark.parametrize("name", SENDER_SCRIPTS)
def test_sender_popup_fallback_verifies_outgoing_message_sender_and_rejects_ambiguous_accounts(name):
    code = "\n".join(line.split("--", 1)[0] for line in (SCRIPTS / name).read_text().splitlines())
    assert "on verifyMessageSender(theMessage, senderEmail)" in code
    assert "my verifyMessageSender(theMessage, senderEmail)" in code
    assert 'error "ACCOUNT_AMBIGUOUS"' in code
    assert 'error "SENDER_EMAIL_NOT_FOUND"' in code
    assert "normalizeText" not in code
    assert "currentSenderMatches" not in code


@pytest.mark.parametrize("name", ["send_message.applescript", "forward_message.applescript"])
def test_send_and_forward_verify_recipients_before_sending(name, tmp_path):
    compiled = compile_script(name, tmp_path)
    ok = run_pure_handler(
        compiled,
        'subjectScript\'s verifyRecipients({"Alice <ALICE@example.com>", "bob@example.com"}, {"alice@example.com", "Bob <bob@example.com>"})\nreturn "ok"',
    )
    assert ok.returncode == 0, ok.stderr
    assert ok.stdout.strip() == "ok"

    mismatch = run_pure_handler(
        compiled,
        'subjectScript\'s verifyRecipients({"alice@example.com", "hidden@example.com"}, {"alice@example.com"})',
    )
    assert mismatch.returncode != 0
    assert "RECIPIENT_MISMATCH" in mismatch.stderr


def test_the_script_hands_over_the_whole_body():
    code = (SCRIPTS / "get_message.applescript").read_text()
    assert "50000" not in code


def test_mark_leaves_a_status_alone_when_it_was_not_given():
    code = (SCRIPTS / "mark_message.applescript").read_text()
    assert re.search(r'if readFlag is not "" then set read status of targetMessage to \(readFlag is "true"\)', code)
    assert re.search(r'if flaggedFlag is not "" then set flagged status of targetMessage to \(flaggedFlag is "true"\)', code)
    assert len(re.findall(r"\bset (?:read|flagged) status of", code)) == 2


TEXT_SCRIPTS = (
    "get_message.applescript", "list_mailboxes.applescript", "compose_draft.applescript",
    "send_message.applescript", "reply_message.applescript", "forward_message.applescript",
)


@pytest.mark.parametrize("name", TEXT_SCRIPTS)
def test_text_survives_the_trip_from_mail_to_python(name, tmp_path):
    from apple_mail_mcp.mail_bridge import _restore_text

    original = "C:\\new\\readme \\\\server\\x \\\u0338 \\ line\ntab\t \x1d\x1e\x1f \u2028\u2029 \u200b caf\u00e9 \U0001f600 \\"
    result = run_pure_handler(
        compile_script(name, tmp_path),
        "return subjectScript's sanitizeText(item 2 of argv)",
        original,
    )

    assert result.returncode == 0, result.stderr
    encoded = result.stdout.removesuffix("\n")
    assert not set(encoded) & {"\n", "\r", "\x1d", "\x1e", "\x1f"}
    assert _restore_text(encoded) == original


FAKE_ACCOUNTS = '''
script fakeMail
    property parent : subjectScript
    property requests : 0
    on accountIds()
        set my requests to (my requests) + 1
        return {"1", "2", "3", "4"}
    end accountIds
    on accountName(accountId)
        set my requests to (my requests) + 1
        return item (accountId as integer) of {"Work", "Home", "Work", "Empty"}
    end accountName
    on mailboxNames(accountId)
        set my requests to (my requests) + 1
        if accountId is "1" then return {"INBOX", "Sent\\\\Old", missing value}
        if accountId is "2" then return {"INBOX", "a" & (character id 31) & "b" & linefeed & "c"}
        if accountId is "3" then return {"Archive"}
        return {}
    end mailboxNames
end script
'''


@pytest.mark.parametrize(
    ("account", "requests", "expected"),
    [
        (
            "", 9,
            [("Work", "INBOX"), ("Work", "Sent\\Old"), ("Work", ""), ("Home", "INBOX"), ("Home", "a\x1fb\nc"), ("Work", "Archive")],
        ),
        # Names match without regard to case, and two accounts may share one.
        ("work", 7, [("Work", "INBOX"), ("Work", "Sent\\Old"), ("Work", ""), ("Work", "Archive")]),
        ("Empty", 6, []),
        ("Nobody", 5, []),
    ],
)
def test_mailboxes_are_listed_with_one_request_for_the_names_of_each_account(account, requests, expected, tmp_path, monkeypatch):
    from apple_mail_mcp.mail_bridge import AppleMailBridge

    # A script object needs the loaded script to be a variable before it is made, so it lives in its own handler.
    harness = (
        f"on listed(subjectScript, account)\n{FAKE_ACCOUNTS}\nset output to fakeMail's listMailboxes(account)\n"
        "return ((requests of fakeMail) as text) & linefeed & output\nend listed\n"
        "on run argv\nreturn my listed(load script (POSIX file (item 1 of argv)), item 2 of argv)\nend run\n"
    )
    result = subprocess.run(
        ["osascript", "-", str(compile_script("list_mailboxes.applescript", tmp_path)), account],
        input=harness, capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stderr
    count, _, raw = result.stdout.removesuffix("\n").partition("\n")

    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda name, args: raw)
    assert [(record.account, record.name) for record in bridge.list_mailboxes(account)] == expected
    assert int(count) == requests


def test_the_mailbox_list_asks_mail_only_in_its_three_readers():
    source = (SCRIPTS / "list_mailboxes.applescript").read_text()
    assert re.findall(r'tell application "Mail" to return \(get (.+)\)', source) == [
        "id of every account", "name of account id accountId", "name of every mailbox of account id accountId",
    ]
    assert source.count('tell application "Mail"') == 3


def test_every_kind_of_line_ending_arrives_as_one_line_feed(tmp_path):
    from apple_mail_mcp.mail_bridge import _restore_text

    result = run_pure_handler(
        compile_script("get_message.applescript", tmp_path),
        "return subjectScript's sanitizeText(item 2 of argv)",
        "a\r\nb\rc\nd",
    )

    assert _restore_text(result.stdout.removesuffix("\n")) == "a\nb\nc\nd"
