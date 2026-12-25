import json
from datetime import UTC, datetime
from pathlib import Path
from subprocess import TimeoutExpired
from types import SimpleNamespace

import pytest

from apple_mail_mcp import mail_bridge
from apple_mail_mcp.config import Settings
from apple_mail_mcp.mail_bridge import (
    AppleMailBridge,
    MailBridgeError,
    MailScriptTimeoutError,
    MailSendStatusUnknownError,
    decode_message_id,
    encode_message_id,
)
from apple_mail_mcp.models import MoveRecord, SafetyProfile
from apple_mail_mcp.tools import (
    mail_compose_draft,
    mail_forward_message,
    mail_get_message,
    mail_get_thread,
    mail_list_mailboxes,
    mail_reply_latest_in_thread,
    mail_reply_message,
    mail_search_messages,
    mail_send_message,
)


def _mailbox_line(account: str, mailbox: str, *messages: tuple[str, str, str, str, str]) -> str:
    """What the search script prints for one mailbox. Each message is (id, subject, sender, date text, epoch)."""
    ids, subjects, senders, date_texts, epochs = zip(*messages, strict=True)
    return json.dumps({
        "account": account, "mailbox": mailbox, "ids": [int(apple_id) for apple_id in ids], "subjects": subjects, "senders": senders,
        "utcDates": [f"{datetime.fromtimestamp(int(epoch), UTC):%Y-%m-%d %H:%M:%S} +0000" if epoch else None for epoch in epochs],
        "dateTexts": "\n".join(date_texts), "readFlags": [True] * len(ids), "recipients": [],
    })


def test_mail_automation_denial_names_the_settings_switch(monkeypatch):
    monkeypatch.setattr(mail_bridge, "run", lambda command, **kwargs: mail_bridge.CompletedProcess(
        command, 1, "", "list_mailboxes.applescript: execution error: MailにApple Eventsを送信する権限がありません。 (-1743)",
    ))
    result = mail_list_mailboxes(bridge=AppleMailBridge())

    assert result.error_code == "MAILBOX_LIST_FAILED"
    assert "System Settings > Privacy & Security > Automation > " in result.suggestion
    assert " > Mail." in result.suggestion


def test_decode_message_id_rejects_invalid_shape() -> None:
    try:
        decode_message_id("broken-id")
    except MailBridgeError as exc:
        assert "Invalid message_id" in str(exc)
        return

    raise AssertionError("decode_message_id should reject invalid IDs")


def test_send_message_returns_resolved_from_account(monkeypatch) -> None:
    bridge = AppleMailBridge()

    def fake_run_script(script_name: str, args: list[str]) -> str:
        assert script_name == "send_message.applescript"
        assert args[-1] == "sender@example.com"
        return "true\x1fSubject\x1fiCloud Account\x1e"

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    result = bridge.send_message(
        to=["recipient@example.com"],
        cc=None,
        bcc=None,
        subject="Subject",
        body="Body",
        attachments=None,
        from_account="sender@example.com",
    )

    assert result.sent is True
    assert result.from_account == "iCloud Account"


def test_search_messages_without_account_searches_all_accounts(monkeypatch) -> None:
    bridge = AppleMailBridge()

    def fake_run_script(script_name: str, args: list[str]) -> str:
        assert args[:2] == ["", ""]
        return _mailbox_line("Work", "Inbox", ("42", "Hello", "a@example.com", "date", "100"))

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    results = bridge.search_messages("*")

    assert [(item.account, item.subject) for item in results] == [("Work", "Hello")]


@pytest.mark.parametrize(
    ("number", "suggestion"),
    [(-1743, "Privacy & Security > Automation"), (-1712, "timed out")],
)
def test_search_reports_native_query_failure(monkeypatch, number, suggestion) -> None:
    def fake_run(command, **kwargs):
        assert Path(command[1]).name == "search_messages.applescript"
        return mail_bridge.CompletedProcess(command, 1, "", f"execution error: Mail got an error. ({number})")

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    result = mail_search_messages("*", bridge=AppleMailBridge())

    assert result.ok is False
    assert result.error_code == "MESSAGE_SEARCH_FAILED"
    assert str(number) in result.message
    assert suggestion in result.suggestion


@pytest.mark.parametrize("failure", (None, MailBridgeError("FORWARD_ATTACHMENT_FAILED")))
def test_forward_message_removes_the_attachment_copies(monkeypatch, failure) -> None:
    bridge = AppleMailBridge()
    seen: list[Path] = []

    def fake_run_script(script_name: str, args: list[str]) -> str:
        attachment_dir = Path(args[7])
        assert attachment_dir.is_dir()
        (attachment_dir / "copy.pdf").write_text("private")
        seen.append(attachment_dir)
        if failure:
            raise failure
        return "true\x1fFwd: Hello\x1f\x1e"

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    message_id = encode_message_id("iCloud", "INBOX", "42")

    if failure:
        with pytest.raises(MailBridgeError):
            bridge.forward_message(message_id, to=["x@example.com"], body="FYI")
    else:
        bridge.forward_message(message_id, to=["x@example.com"], body="FYI")

    assert seen and not seen[0].exists()


def test_reply_message_passes_send_flag_and_reports_draft(monkeypatch) -> None:
    bridge = AppleMailBridge()
    calls: list[list[str]] = []

    def fake_run_script(script_name: str, args: list[str]) -> str:
        assert script_name == "reply_message.applescript"
        calls.append(args)
        return f"{args[6]}\x1fRe: Hello\x1ffalse\x1f\x1e"

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    message_id = encode_message_id("iCloud", "INBOX", "42")

    draft = bridge.reply_message(message_id, body="Hi", send=False)
    sent = bridge.reply_message(message_id, body="Hi")

    assert calls[0][6] == "false" and calls[1][6] == "true"
    assert draft.sent is False and draft.draft is True
    assert sent.sent is True and sent.draft is False


@pytest.mark.parametrize(
    ("script", "call", "position"),
    [
        ("reply_message.applescript", lambda bridge, **kwargs: bridge.reply_message(MESSAGE_ID, body="Hi", send=False, **kwargs), 7),
        ("forward_message.applescript", lambda bridge, **kwargs: bridge.forward_message(MESSAGE_ID, to=["x@example.com"], send=False, **kwargs), 8),
    ],
)
def test_draft_replies_and_forwards_pass_the_window_setting(monkeypatch, script, call, position) -> None:
    bridge = AppleMailBridge()
    calls: list[list[str]] = []

    def fake_run_script(script_name: str, args: list[str]) -> str:
        assert script_name == script
        calls.append(args)
        return "false\x1fRe: Hello\x1ffalse\x1f\x1e"

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    call(bridge)
    call(bridge, visible=False)

    assert [args[position] for args in calls] == ["true", "false"]
    assert all(len(args) == position + 1 for args in calls)


@pytest.mark.parametrize(
    ("script", "call", "row", "expected"),
    [
        ("reply_message.applescript", lambda bridge: bridge.reply_message(MESSAGE_ID, body="Hi", send=False, visible=False), "false\x1fRe: Hello\x1ffalse\x1f\x1ffalse", False),
        ("reply_message.applescript", lambda bridge: bridge.reply_message(MESSAGE_ID, body="Hi", send=False, visible=False), "false\x1fRe: Hello\x1ffalse\x1f\x1ftrue", True),
        ("reply_message.applescript", lambda bridge: bridge.reply_message(MESSAGE_ID, body="Hi", send=False, visible=False), "false\x1fRe: Hello\x1ffalse\x1f", True),
        ("reply_message.applescript", lambda bridge: bridge.reply_message(MESSAGE_ID, body="Hi", visible=False), "true\x1fRe: Hello\x1ffalse\x1f\x1ftrue", None),
        ("forward_message.applescript", lambda bridge: bridge.forward_message(MESSAGE_ID, to=["x@example.com"], send=False, visible=False), "false\x1fFwd: Hello\x1fWork\x1ffalse", False),
        ("forward_message.applescript", lambda bridge: bridge.forward_message(MESSAGE_ID, to=["x@example.com"], send=False, visible=False), "false\x1fFwd: Hello\x1f\x1ftrue", True),
        ("forward_message.applescript", lambda bridge: bridge.forward_message(MESSAGE_ID, to=["x@example.com"], send=False, visible=False), "false\x1fFwd: Hello\x1f", True),
        ("forward_message.applescript", lambda bridge: bridge.forward_message(MESSAGE_ID, to=["x@example.com"], visible=False), "true\x1fFwd: Hello\x1f\x1ftrue", None),
    ],
)
def test_draft_window_state_comes_from_mail_not_from_the_request(monkeypatch, script, call, row, expected) -> None:
    # A draft Mail failed to save or hide is still on screen, so `visible`
    # follows the script's report. A missing field means a window, as before
    # drafts could be hidden. A sent message has no draft window.
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda script_name, args: row + "\x1e")

    assert call(bridge).visible is expected


def test_run_osascript_times_out_with_actionable_error(monkeypatch) -> None:
    bridge = AppleMailBridge(script_timeout=0.5)

    def fake_run(command, **kwargs):
        assert command[0] == "osascript"
        assert kwargs["timeout"] == 0.5
        raise TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(mail_bridge, "run", fake_run)

    with pytest.raises(MailBridgeError) as excinfo:
        bridge._run_osascript(Path("/tmp/compose_draft.applescript"), [])

    message = str(excinfo.value)
    assert "compose_draft.applescript" in message
    assert "timed out after 0.5s" in message
    assert "consent" in message


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, 120), ("abc", 120), ("4", 120), ("5", 5), (" 12 ", 12)],
)
def test_script_timeout_env_parsing(monkeypatch, raw, expected) -> None:
    if raw is None:
        monkeypatch.delenv("APPLE_MAIL_MCP_SCRIPT_TIMEOUT_SECONDS", raising=False)
    else:
        monkeypatch.setenv("APPLE_MAIL_MCP_SCRIPT_TIMEOUT_SECONDS", raw)

    assert AppleMailBridge().script_timeout == expected


MESSAGE_ID = encode_message_id("Work", "INBOX", "42")
GET_MESSAGE_ROW = "\x1f".join(
    ["Work", "INBOX", "42", "Hello", "a@example.com", "", "", "date", "true", "Body", ""]
) + "\x1e"


@pytest.mark.parametrize(("suffix", "unavailable"), [("", False), ("\x1f1", False), ("\x1f1\x1ffalse", False), ("\x1f1\x1ftrue", True)])
def test_get_message_distinguishes_an_empty_body_from_a_read_failure(monkeypatch, suffix, unavailable) -> None:
    row = GET_MESSAGE_ROW.replace("\x1fBody\x1f", "\x1f\x1f").removesuffix("\x1e") + suffix + "\x1e"

    def fake_run(command, **kwargs):
        assert Path(command[1]).name == "get_message.applescript"
        return mail_bridge.CompletedProcess(command, 0, row, "")

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    result = mail_get_message(MESSAGE_ID, bridge=AppleMailBridge())

    assert result.body_text == ""
    assert result.body_unavailable is unavailable
    assert result.to_dict()["body_unavailable"] is unavailable


def _bridge_timing_out_on(monkeypatch, *timing_out: str) -> AppleMailBridge:
    """A real bridge whose osascript times out for the named scripts only."""
    bridge = AppleMailBridge(script_timeout=7)

    def fake_run(command, **kwargs):
        script = Path(command[1]).name
        if script in timing_out:
            raise TimeoutExpired(command, kwargs["timeout"])
        stdout = {"get_message.applescript": GET_MESSAGE_ROW}.get(script, "")
        return mail_bridge.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    return bridge


FULL_ACCESS = Settings(safety_profile=SafetyProfile.FULL_ACCESS)
SAFE_MANAGE = Settings(safety_profile=SafetyProfile.SAFE_MANAGE)


@pytest.fixture
def thread_bridge(monkeypatch):
    def make_bridge(anchor_date, anchor_epoch, search_messages, anchor_cc=""):
        bridge = AppleMailBridge()
        replied_to = []

        def fake_run_script(script_name, args):
            if script_name == "get_message.applescript":
                return "\x1f".join(["Work", "INBOX", "42", "Hello", "Ann <a@example.com>", "me@example.com", anchor_cc, anchor_date, "true", "Body", "", datetime.fromtimestamp(int(anchor_epoch)).isoformat()])
            if script_name == "search_messages.applescript":
                assert args[:2] == ["INBOX", "Work"]
                return _mailbox_line("Work", "INBOX", *(
                    (apple_id, "Re: Hello", sender[0] if sender else "A@Example.com", display_date, epoch)
                    for apple_id, display_date, epoch, *sender in search_messages
                ))
            assert script_name == "reply_message.applescript"
            assert args[:2] == ["Work", "INBOX"]
            replied_to.append(args[2])
            return "true\x1fRe: Hello\x1ffalse"

        monkeypatch.setattr(bridge, "_run_script", fake_run_script)
        return bridge, replied_to

    return make_bridge


def test_reply_latest_orders_localized_dates_by_received_time(thread_bridge) -> None:
    january = "Wednesday, January 7, 2026 at 9:00:00 AM"
    february = "Monday, February 9, 2026 at 9:00:00 AM"
    bridge, replied_to = thread_bridge(january, "1767776400", [("42", january, "1767776400"), ("43", february, "1770627600")])

    result = mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", bridge=bridge, settings=FULL_ACCESS)

    assert result.sent is True
    assert replied_to == ["43"]
    page = mail_get_thread(MESSAGE_ID, limit=1, bridge=bridge, settings=FULL_ACCESS)
    assert [message.date_received for message in page.messages] == [january]


def test_reply_latest_searches_past_the_page_and_candidate_limits(thread_bridge) -> None:
    rows = [(str(42 + index), f"2026-01-07 09:{index // 60:02d}:{index % 60:02d}", str(1767776400 + index)) for index in range(102)]
    bridge, replied_to = thread_bridge(rows[0][1], rows[0][2], rows)

    result = mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", limit=1, bridge=bridge, settings=FULL_ACCESS)

    assert result.sent is True
    assert replied_to == ["143"]
    page = mail_get_thread(MESSAGE_ID, limit=1, bridge=bridge, settings=FULL_ACCESS)
    assert ([message.message_id for message in page.messages], page.has_more) == ([MESSAGE_ID], True)


def test_reply_latest_can_select_the_anchor_when_it_is_absent_from_search(thread_bridge) -> None:
    bridge, replied_to = thread_bridge(
        "Monday, February 9, 2026 at 9:00:00 AM",
        "1770627600",
        [("43", "Wednesday, January 7, 2026 at 9:00:00 AM", "1767776400")],
    )

    result = mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", bridge=bridge, settings=FULL_ACCESS)

    assert result.sent is True
    assert replied_to == ["42"]


def test_reply_latest_stops_when_a_message_has_no_received_time(thread_bridge) -> None:
    bridge, replied_to = thread_bridge("2026-01-07", "1767776400", [("43", "", "")])

    result = mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", bridge=bridge, settings=FULL_ACCESS)

    assert replied_to == []
    assert result.error_code == "THREAD_REPLY_FAILED"
    assert "mail_reply_message" in result.suggestion


NEWER_FROM_A_STRANGER = [("43", "Monday, February 9, 2026 at 9:00:00 AM", "1770627600", "Ann <ann@elsewhere.example>")]


def test_reply_latest_does_not_send_to_someone_who_was_not_on_the_message(thread_bridge) -> None:
    bridge, replied_to = thread_bridge("Wednesday, January 7, 2026 at 9:00:00 AM", "1767776400", NEWER_FROM_A_STRANGER)

    result = mail_reply_latest_in_thread(MESSAGE_ID, "Here are the account details", bridge=bridge, settings=FULL_ACCESS)

    assert replied_to == []
    assert result.error_code == "THREAD_REPLY_FAILED"
    assert "ann@elsewhere.example" in result.message
    assert "mail_reply_message" in result.suggestion


def test_reply_latest_sends_to_someone_copied_on_the_message(thread_bridge) -> None:
    bridge, replied_to = thread_bridge("Wednesday, January 7, 2026 at 9:00:00 AM", "1767776400", NEWER_FROM_A_STRANGER, anchor_cc="ANN@elsewhere.example")

    result = mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", bridge=bridge, settings=FULL_ACCESS)

    assert result.sent is True
    assert replied_to == ["43"]


def test_reply_latest_still_drafts_for_review_when_nothing_is_sent(thread_bridge) -> None:
    bridge, replied_to = thread_bridge("Wednesday, January 7, 2026 at 9:00:00 AM", "1767776400", NEWER_FROM_A_STRANGER)

    mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", bridge=bridge, settings=SAFE_MANAGE)

    assert replied_to == ["43"]


def test_reply_latest_sends_nothing_when_the_thread_search_fails(thread_bridge, monkeypatch) -> None:
    bridge, replied_to = thread_bridge("2026-01-07", "1767776400", [])
    run_script = bridge._run_script

    def failing_search(script_name, args):
        if script_name == "search_messages.applescript":
            raise MailBridgeError("AppleScript 'search_messages.applescript' timed out after 30s.")
        return run_script(script_name, args)

    monkeypatch.setattr(bridge, "_run_script", failing_search)

    result = mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", bridge=bridge, settings=FULL_ACCESS)

    assert replied_to == []
    assert result.error_code == "THREAD_REPLY_FAILED"


SEND_PATHS = [
    pytest.param(
        "send_message.applescript",
        lambda bridge: mail_send_message(["x@example.com"], subject="Hi", from_account="UTD", bridge=bridge, settings=FULL_ACCESS),
        "'UTD' account's Sent mailbox",
        id="send",
    ),
    pytest.param(
        "reply_message.applescript",
        lambda bridge: mail_reply_message(MESSAGE_ID, "Thanks", bridge=bridge, settings=FULL_ACCESS),
        "'Work' account's Sent mailbox",
        id="reply",
    ),
    pytest.param(
        "reply_message.applescript",
        lambda bridge: mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", from_account="me@example.com", bridge=bridge, settings=FULL_ACCESS),
        "'me@example.com' account's Sent mailbox",
        id="reply-latest-in-thread",
    ),
    pytest.param(
        "forward_message.applescript",
        lambda bridge: mail_forward_message(MESSAGE_ID, ["x@example.com"], bridge=bridge, settings=FULL_ACCESS),
        "'Work' account's Sent mailbox",
        id="forward-send",
    ),
]


@pytest.mark.parametrize(("script", "call", "where"), SEND_PATHS)
@pytest.mark.parametrize("code", ["NO_RECIPIENTS", "SEND_NOT_CONFIRMED"])
def test_send_script_errors_report_whether_the_message_may_have_gone_out(monkeypatch, script, call, where, code) -> None:
    def fake_run(command, **kwargs):
        if Path(command[1]).name == script:
            return mail_bridge.CompletedProcess(command, 1, "", f"execution error: {code} (-2700)")
        stdout = GET_MESSAGE_ROW if Path(command[1]).name == "get_message.applescript" else ""
        return mail_bridge.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    result = call(AppleMailBridge())

    assert result.ok is False
    assert result.error_code == code
    if code == "NO_RECIPIENTS":
        assert result.message == "The message has no recipients. Nothing was sent."
    else:
        assert result.message == "Mail did not confirm the send. The message may still have gone out. Check the Sent and Outbox mailboxes before trying again."
        assert result.suggestion is None


@pytest.mark.parametrize(("script", "call", "where"), SEND_PATHS)
def test_send_timeout_reports_unknown_status_not_failure(monkeypatch, script, call, where) -> None:
    # Killing osascript does not cancel a send Mail already started, so a
    # timeout must tell the agent to check Sent instead of inviting a retry.
    result = call(_bridge_timing_out_on(monkeypatch, script))

    assert result.ok is False
    assert result.error_code == "SEND_STATUS_UNKNOWN"
    assert "timed out after 7s" in result.message
    assert where in result.suggestion
    assert "Sent Messages" in result.suggestion
    assert "Do not retry" in result.suggestion
    # A search for words from the body finds nothing in Sent, and an agent then sent the mail again.
    assert "query '*'" in result.suggestion
    assert "let them decide" in result.suggestion


def test_send_timeout_without_from_account_names_the_sending_account(monkeypatch) -> None:
    bridge = _bridge_timing_out_on(monkeypatch, "send_message.applescript")

    with pytest.raises(MailSendStatusUnknownError) as excinfo:
        bridge.send_message(["x@example.com"], None, None, "Hi", "Body", None)

    assert "the sending account's Sent mailbox" in excinfo.value.suggestion
    assert isinstance(excinfo.value.__cause__, MailScriptTimeoutError)


NON_SEND_PATHS = [
    pytest.param(
        "compose_draft.applescript",
        lambda bridge: mail_compose_draft(["x@example.com"], subject="Hi", bridge=bridge, settings=FULL_ACCESS),
        "DRAFT_CREATE_FAILED",
        id="draft",
    ),
    pytest.param(
        "forward_message.applescript",
        lambda bridge: mail_forward_message(MESSAGE_ID, ["x@example.com"], bridge=bridge, settings=SAFE_MANAGE),
        "FORWARD_FAILED",
        id="forward-draft",
    ),
    pytest.param(
        "get_message.applescript",
        lambda bridge: mail_get_message(MESSAGE_ID, bridge=bridge),
        "MESSAGE_LOOKUP_FAILED",
        id="get-message",
    ),
    pytest.param(
        "get_message.applescript",
        lambda bridge: mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", bridge=bridge, settings=FULL_ACCESS),
        "THREAD_REPLY_FAILED",
        id="reply-latest-thread-lookup",
    ),
]


@pytest.mark.parametrize(("script", "call", "code"), NON_SEND_PATHS)
def test_non_send_timeout_keeps_ordinary_error(monkeypatch, script, call, code) -> None:
    result = call(_bridge_timing_out_on(monkeypatch, script))

    assert result.ok is False
    assert result.error_code == code
    assert "timed out after 7s" in result.message
    assert "SEND_STATUS_UNKNOWN" not in result.message


def _bridge_with_applescript_timeout_on(monkeypatch, *timing_out: str) -> AppleMailBridge:
    """A real bridge whose script exits with AppleScript's own Apple Event timeout (-1712)."""
    bridge = AppleMailBridge(script_timeout=300)

    def fake_run(command, **kwargs):
        script = Path(command[1]).name
        if script in timing_out:
            return mail_bridge.CompletedProcess(command, 1, "", f"{script}: execution error: Mail got an error: AppleEvent timed out. (-1712)")
        stdout = {"get_message.applescript": GET_MESSAGE_ROW}.get(script, "")
        return mail_bridge.CompletedProcess(command, 0, stdout, "")

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    return bridge


@pytest.mark.parametrize(("script", "call", "where"), SEND_PATHS)
def test_applescript_event_timeout_on_send_reports_unknown_status(monkeypatch, script, call, where) -> None:
    # Release review round 2: AppleScript's own -1712 timeout (reachable when the
    # script timeout is set high) also leaves Mail's send running, so it must not
    # read as a plain failure that invites a duplicate retry.
    result = call(_bridge_with_applescript_timeout_on(monkeypatch, script))

    assert result.ok is False
    assert result.error_code == "SEND_STATUS_UNKNOWN"
    assert where in result.suggestion


@pytest.mark.parametrize(("script", "call", "code"), NON_SEND_PATHS)
def test_applescript_event_timeout_on_non_send_keeps_ordinary_error(monkeypatch, script, call, code) -> None:
    result = call(_bridge_with_applescript_timeout_on(monkeypatch, script))

    assert result.ok is False
    assert result.error_code == code


@pytest.mark.parametrize(
    "bad_recipient",
    [
        "alice@example.com\x1dbob@example.com",
        "alice@example.com\nbcc:bob@example.com",
        "alice@example.com\x00bob@example.com",
        "alice@example.com, bob@example.com",
        "   ",
    ],
)
def test_mail_recipient_validation_rejects_control_and_multi_address_values(monkeypatch, bad_recipient) -> None:
    called: list[str] = []
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda script_name, args: called.append(script_name) or "")

    for result in (
        mail_send_message([bad_recipient], subject="Hi", body="Body", bridge=bridge, settings=FULL_ACCESS),
        mail_compose_draft([bad_recipient], subject="Hi", body="Body", bridge=bridge, settings=FULL_ACCESS),
        mail_forward_message(MESSAGE_ID, [bad_recipient], body="FYI", bridge=bridge, settings=FULL_ACCESS),
    ):
        assert result.ok is False
        assert result.error_code == "INVALID_INPUT"
    assert called == []


def test_mail_recipient_validation_allows_quoted_comma_display_name(monkeypatch) -> None:
    bridge = AppleMailBridge()
    captured: list[list[str]] = []

    def fake_run_script(script_name: str, args: list[str]) -> str:
        captured.append(args)
        return "true\x1fHi\x1f\x1e"

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    result = mail_send_message([' "Reed, Jonathan" <me@example.com> '], subject="Hi", body="Body", bridge=bridge, settings=FULL_ACCESS)
    assert result.sent is True
    assert result.to == ['"Reed, Jonathan" <me@example.com>']
    assert captured[0][0] == '"Reed, Jonathan" <me@example.com>'


def test_send_recipient_mismatch_error_maps_cleanly(monkeypatch) -> None:
    def fake_run(command, **kwargs):
        return mail_bridge.CompletedProcess(command, 1, "", "execution error: RECIPIENT_MISMATCH (-2700)")

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    result = mail_send_message(["alice@example.com"], subject="Hi", body="Body", bridge=AppleMailBridge(), settings=FULL_ACCESS)
    assert result.ok is False
    assert result.error_code == "RECIPIENT_MISMATCH"


def test_archive_thread_refuses_to_move_when_stranger_shares_subject(thread_bridge, monkeypatch) -> None:
    from apple_mail_mcp.tools import mail_archive_thread

    bridge, _ = thread_bridge("Wednesday, January 7, 2026 at 9:00:00 AM", "1767776400", NEWER_FROM_A_STRANGER)
    moved: list[str] = []
    monkeypatch.setattr(bridge, "move_message", lambda *a, **k: moved.append("moved"))

    result = mail_archive_thread(MESSAGE_ID, archive_mailbox="Archive", bridge=bridge, settings=FULL_ACCESS)
    assert result.ok is False
    assert result.error_code == "THREAD_ARCHIVE_FAILED"
    assert "ann@elsewhere.example" in result.message
    assert moved == []


def test_reply_latest_refuses_when_newest_timestamps_tie(thread_bridge) -> None:
    same_epoch = "1770627600"
    bridge, replied_to = thread_bridge(
        "Wednesday, January 7, 2026 at 9:00:00 AM",
        "1767776400",
        [
            ("43", "Monday, February 9, 2026 at 9:00:00 AM", same_epoch),
            ("44", "Monday, February 9, 2026 at 9:00:00 AM", same_epoch),
        ],
    )

    result = mail_reply_latest_in_thread(MESSAGE_ID, "Thanks", bridge=bridge, settings=FULL_ACCESS)
    assert result.ok is False
    assert result.error_code == "THREAD_REPLY_FAILED"
    assert replied_to == []


def test_get_thread_filters_candidates_from_other_account_or_mailbox(monkeypatch) -> None:
    bridge = AppleMailBridge()

    def fake_run_script(script_name: str, args: list[str]) -> str:
        if script_name == "get_message.applescript":
            return "\x1f".join(["Work", "INBOX", "42", "Hello", "a@example.com", "me@example.com", "", "date", "true", "Body", "", "2026-01-07T09:00:00"])
        return "\n".join([
            _mailbox_line("Other", "INBOX", ("99", "Re: Hello", "a@example.com", "date", "200")),
            _mailbox_line("Work", "Archive", ("98", "Re: Hello", "a@example.com", "date", "201")),
        ])

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    thread = mail_get_thread(MESSAGE_ID, bridge=bridge, settings=FULL_ACCESS)
    assert [msg.message_id for msg in thread.messages] == [MESSAGE_ID]


@pytest.mark.parametrize("reply", ["AW: Plan", "WG: AW: Plan", "RV: Plan", "回复\uff1aPlan", "答复: Plan", "转发\uff1aPlan", "رد: Plan", "إعادة توجيه: Plan"])
def test_a_reply_from_a_mail_app_in_another_language_joins_the_thread(monkeypatch, reply) -> None:
    bridge = AppleMailBridge()

    def fake_run_script(script_name: str, args: list[str]) -> str:
        if script_name == "get_message.applescript":
            return "\x1f".join(["Work", "INBOX", "42", "Plan", "a@example.com", "me@example.com", "", "date", "true", "Body", "", "2026-01-07T09:00:00"])
        return _mailbox_line("Work", "INBOX", ("43", reply, "a@example.com", "date", "200"), ("44", "Award: Plan", "a@example.com", "date", "201"))

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    thread = mail_get_thread(MESSAGE_ID, bridge=bridge, settings=FULL_ACCESS)
    assert {msg.subject for msg in thread.messages} == {"Plan", reply}


def test_wildcard_search_refuses_unbounded_limit(monkeypatch) -> None:
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda *a, **k: pytest.fail("osascript must not run"))
    with pytest.raises(MailBridgeError, match="positive limit"):
        bridge.search_messages("*", limit=None)


def test_a_backslash_in_any_mail_text_is_not_a_line_break(monkeypatch) -> None:
    account, mailbox = r"Work\new", r"Old\notes"
    wire = {name: name.replace("\\", "\\\\") for name in (account, mailbox, r"C:\new")}
    row = [wire[account], wire[mailbox], "42", wire[r"C:\new"], "a@example.com", wire[r"C:\new"], "", "date", "true", wire[r"C:\new"] + "\\nnext", wire[r"C:\new"]]
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda name, args: "\x1f".join(row))

    message = bridge.get_message(encode_message_id(account, mailbox, "42"))

    assert decode_message_id(message.message_id) == (account, mailbox, "42")
    assert (message.subject, message.to, message.attachments[0].name) == (r"C:\new", [r"C:\new"], r"C:\new")
    assert message.body_text == "C:\\new\nnext"


def test_reply_recipients_and_move_target_are_read_as_mail_gave_them(monkeypatch) -> None:
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda name, args: 'a@example.com\x1f"c\\nd"@example.com\x1f')
    assert bridge.reply_recipients(MESSAGE_ID, True) == (['a@example.com', '"c\\nd"@example.com'], [])

    monkeypatch.setattr(bridge, "_run_script", lambda name, args: "true\x1fOld\\notes\x1e")
    assert bridge.move_message(MESSAGE_ID, "Old\\notes").target_mailbox == "Old\\notes"


@pytest.mark.parametrize("code, next_step", [
    ("MESSAGE_NOT_FOUND", "mail_search_messages"),
    ("INVALID_MESSAGE_ID", "mail_search_messages"),
    ("MAILBOX_NOT_FOUND", "mail_list_mailboxes"),
    ("TARGET_MAILBOX_AMBIGUOUS", "rename"),
])
def test_a_missing_message_or_mailbox_says_what_to_do_next(monkeypatch, code, next_step) -> None:
    monkeypatch.setattr(mail_bridge, "run", lambda command, **kwargs: mail_bridge.CompletedProcess(command, 1, "", f"1:2: execution error: {code} (-2700)"))

    result = mail_get_message(MESSAGE_ID, bridge=AppleMailBridge())

    assert code in result.message and next_step in result.suggestion


def test_a_malformed_or_empty_lookup_says_what_to_do_next(monkeypatch) -> None:
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda name, args: "")

    assert "mail_search_messages" in mail_get_message("broken-id", bridge=bridge).suggestion
    assert "mail_search_messages" in mail_get_message(MESSAGE_ID, bridge=bridge).suggestion


@pytest.mark.parametrize("call, next_step", [
    (lambda: mail_search_messages("*", limit="many"), "whole number"),
    (lambda: mail_get_thread(MESSAGE_ID, limit=0), "whole number"),
    (lambda: mail_send_message(["a@example.com, b@example.com"], settings=FULL_ACCESS), "one address per item"),
    (lambda: mail_compose_draft(["a@example.com"], from_account="x\n", settings=FULL_ACCESS), "mail_list_mailboxes"),
    (lambda: mail_compose_draft(["a@example.com"], attachments=["/tmp/x"], settings=FULL_ACCESS), "Mail attachment folder"),
])
def test_invalid_input_says_what_to_do_next(call, next_step) -> None:
    result = call()

    assert result.error_code == "INVALID_INPUT"
    assert next_step in result.suggestion


def test_a_thread_that_was_not_read_in_full_is_not_archived(monkeypatch) -> None:
    from apple_mail_mcp.tools import mail_archive_thread

    bridge = AppleMailBridge()
    calls: list[str] = []

    def fake_run_script(script_name: str, args: list[str]) -> str:
        calls.append(script_name)
        return GET_MESSAGE_ROW if script_name == "get_message.applescript" else '{"account": "Work", "mailbox": "INBOX", "reason": "Mail got an error. (-10000)"}'

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    result = mail_archive_thread(MESSAGE_ID, bridge=bridge, settings=FULL_ACCESS)

    assert result.error_code == "THREAD_ARCHIVE_FAILED" and "(-10000)" in result.suggestion
    assert "move_message.applescript" not in calls


def test_a_long_body_says_it_was_cut_and_can_be_read_to_the_end(monkeypatch) -> None:
    body = "".join(f"{number:05d}\U0001f600" for number in range(18_000))
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda name, args: GET_MESSAGE_ROW.replace("Body", body))

    whole = mail_get_message(MESSAGE_ID, bridge=bridge)
    assert (whole.body_text, whole.body_truncated, whole.body_next_offset) == (body, False, None)

    first = mail_get_message(MESSAGE_ID, body_offset=0, bridge=bridge)
    assert (len(first.body_text), first.body_truncated, first.body_next_offset) == (50_000, True, 50_000)

    text, page = first.body_text, first
    while page.body_truncated:
        page = mail_get_message(MESSAGE_ID, body_offset=page.body_next_offset, bridge=bridge)
        text += page.body_text
    assert text == body
    assert page.body_next_offset is None and page.preview == body[:240]
    assert mail_get_message(MESSAGE_ID, body_offset=-1, bridge=bridge).error_code == "INVALID_INPUT"


def test_get_message_lists_attachment_types_and_sizes(monkeypatch) -> None:
    def attachments(names, types, sizes):
        row = GET_MESSAGE_ROW.removesuffix("\x1e") + "\x1f".join([names, "100", "false", types, sizes])
        bridge = AppleMailBridge()
        monkeypatch.setattr(bridge, "_run_script", lambda name, args: row)
        return [(item.name, item.mime_type, item.size_bytes) for item in mail_get_message(MESSAGE_ID, bridge=bridge).attachments]

    assert attachments("a.pdf\x1d\x1db.png", "application/pdf\x1dtext/plain\x1d", "12\x1d3\x1d4.5E+3") == [
        ("a.pdf", "application/pdf", 12), ("b.png", "image/png", 4500),
    ]
    # Mail's own type wins, and without one the file name decides.
    assert attachments("a.pdf", "application/octet-stream", "") == [("a.pdf", "application/octet-stream", None)]
    assert attachments("A.PDF\x1db.tar.gz\x1dc", "", "") == [("A.PDF", "application/pdf", None), ("b.tar.gz", None, None), ("c", None, None)]


@pytest.mark.parametrize("arguments, sent, reported", [
    ({"is_read": True}, ["true", ""], (True, False)),
    ({"is_flagged": True}, ["", "true"], (False, True)),
    ({"is_read": False, "is_flagged": False}, ["false", "false"], (False, False)),
])
def test_mark_message_changes_only_what_was_asked(monkeypatch, arguments, sent, reported) -> None:
    from apple_mail_mcp.tools import mail_mark_message

    bridge = AppleMailBridge()
    calls: list[list[str]] = []

    def fake_run_script(script_name: str, args: list[str]) -> str:
        calls.append(args)
        return "\x1f".join(str(value).lower() for value in reported) + "\x1e"

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    result = mail_mark_message(MESSAGE_ID, **arguments, bridge=bridge, settings=SAFE_MANAGE)

    assert calls == [["Work", "INBOX", "42", *sent]]
    assert (result.is_read, result.is_flagged) == reported


def test_mark_message_needs_something_to_change() -> None:
    from apple_mail_mcp.tools import mail_mark_message

    result = mail_mark_message(MESSAGE_ID, bridge=AppleMailBridge(), settings=SAFE_MANAGE)

    assert result.error_code == "INVALID_INPUT" and "is_flagged" in result.suggestion


def test_a_thread_archive_that_stops_part_way_says_what_moved(thread_bridge, monkeypatch) -> None:
    from apple_mail_mcp import tools

    messages = [SimpleNamespace(message_id=name, sender="ann@example.com", to=[], cc=[]) for name in ("one", "two", "three")]
    monkeypatch.setattr(tools, "_find_thread_messages", lambda *args, **kwargs: (messages[0], "Plans", messages))

    def move(message_id: str, target_mailbox: str, target_account: str | None = None) -> MoveRecord:
        if message_id == "three":
            raise MailBridgeError("Mail stopped answering.")
        return MoveRecord(message_id=message_id, moved=True, target_mailbox=target_mailbox)

    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "move_message", move)
    result = tools.mail_archive_thread("one", bridge=bridge, settings=FULL_ACCESS)

    assert result.error_code == "THREAD_ARCHIVE_FAILED"
    assert "Mail stopped answering. Before that, 2 of the 3 messages moved to Archive." in result.message


def test_a_new_draft_that_timed_out_may_exist(monkeypatch) -> None:
    bridge = AppleMailBridge()

    def time_out(script_name: str, args: list[str]) -> str:
        raise MailScriptTimeoutError("timed out")

    monkeypatch.setattr(bridge, "_run_script", time_out)
    with pytest.raises(MailScriptTimeoutError) as error:
        bridge.compose_draft(["ann@example.com"], None, None, "Hi", "Body", None, False)

    assert "check the Drafts mailbox" in error.value.suggestion
