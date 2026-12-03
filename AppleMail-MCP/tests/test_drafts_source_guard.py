"""Issue #110: a hidden reply or forward draft on a message that is in Drafts.

With drafts hidden, `mail_reply_message` on a message in the Drafts mailbox
never returned and Mail had to be force quit. Which Mail call blocked is not
known, so the server refuses that one combination before any script runs.

Nothing here talks to Mail. The refusal is proven by `osascript` never being
started, and the cases that must not change are proven by the exact command
line they still produce. None of this replaces a run against real Mail.
"""

import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from subprocess import TimeoutExpired

import pytest
from mcp import Client

from apple_mail_mcp import mail_bridge, tools
from apple_mail_mcp.config import Settings
from apple_mail_mcp.mail_bridge import (
    AppleMailBridge,
    MailDraftsSourceError,
    MailScriptTimeoutError,
    encode_message_id,
    is_drafts_mailbox,
)
from apple_mail_mcp.models import SafetyProfile
from apple_mail_mcp.tools import mail_forward_message, mail_reply_latest_in_thread, mail_reply_message

DRAFTS_ID = encode_message_id("iCloud", "Drafts", "42")
INBOX_ID = encode_message_id("iCloud", "INBOX", "42")

HIDDEN_DRAFTS = Settings(safety_profile=SafetyProfile.SAFE_MANAGE, visible_drafts=False)
VISIBLE_DRAFTS = Settings(safety_profile=SafetyProfile.SAFE_MANAGE, visible_drafts=True)
HIDDEN_FULL_ACCESS = Settings(safety_profile=SafetyProfile.FULL_ACCESS, visible_drafts=False)

GET_MESSAGE_ROW = "\x1f".join(["iCloud", "Drafts", "42", "Hello", "a@example.com", "", "", "date", "true", "Body", ""]) + "\x1e"


@pytest.mark.parametrize(
    "name",
    [
        "Drafts",
        "drafts",
        " DRAFTS ",
        "Draft",
        "[Gmail]/Drafts",
        "[Google Mail]/Drafts",
        "INBOX/Drafts",
        "INBOX.Drafts",
        "Entwürfe",
        "ENTWÜRFE",
        "Entwu\u0308rfe",  # the same name with a combining mark, as some servers send it
        "[Gmail]/Entwürfe",
        "[Gmail]/Brouillons",
        "Borradores",
        "INBOX.Concepten",
        "Черновики",
        "下書き",
        "草稿",
        "임시보관함",
    ],
)
def test_drafts_mailbox_names_are_recognised_in_any_case(name) -> None:
    assert is_drafts_mailbox(name) is True


@pytest.mark.parametrize("name", ["INBOX", "Inbox", "Sent Messages", "Archive", "Projects/Drafts", "Old Drafts", "Draft ideas", "Drafts/2026", "[Gmail]/All Mail", "[Gmail]/", "INBOX/Work/Drafts", "Projets/Brouillons", "Entwürfe 2026", ""])
def test_other_mailboxes_are_not_taken_for_drafts(name) -> None:
    # Whole names only: a folder that merely ends in "Drafts" keeps working.
    assert is_drafts_mailbox(name) is False


def _bridge_recording_osascript(monkeypatch, stdout_by_script: dict[str, str] | None = None) -> tuple[AppleMailBridge, list[list[str]]]:
    """A real bridge. Every osascript command line it would run is recorded, none is run."""
    commands: list[list[str]] = []
    stdout_by_script = stdout_by_script or {}

    def fake_run(command, **kwargs):
        commands.append(list(command))
        script = Path(command[1]).name
        default = {"get_message.applescript": GET_MESSAGE_ROW, "reply_message.applescript": "false\x1fRe: Hello\x1ffalse\x1f\x1ffalse\x1e", "forward_message.applescript": "false\x1fFwd: Hello\x1f\x1ffalse\x1e"}
        return mail_bridge.CompletedProcess(command, 0, stdout_by_script.get(script, default.get(script, "")), "")

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    return AppleMailBridge(script_timeout=7), commands


REFUSED_CALLS = [
    pytest.param(lambda bridge: bridge.reply_message(DRAFTS_ID, body="Hi", send=False, visible=False), "reply", id="reply"),
    pytest.param(lambda bridge: bridge.reply_message(DRAFTS_ID, body="Hi", reply_all=True, from_account="iCloud", send=False, visible=False), "reply", id="reply-with-sender"),
    pytest.param(lambda bridge: bridge.forward_message(DRAFTS_ID, to=["x@example.com"], send=False, visible=False), "forward", id="forward"),
    pytest.param(lambda bridge: bridge.forward_message(encode_message_id("Work", "[Gmail]/Drafts", "7"), to=["x@example.com"], body="FYI", send=False, visible=False), "forward", id="forward-gmail"),
]


@pytest.mark.parametrize(("call", "action"), REFUSED_CALLS)
def test_hidden_draft_from_a_drafts_message_is_refused_before_any_script_runs(monkeypatch, call, action) -> None:
    bridge, commands = _bridge_recording_osascript(monkeypatch)

    with pytest.raises(MailDraftsSourceError) as excinfo:
        call(bridge)

    assert commands == []
    message = str(excinfo.value)
    assert message.startswith("DRAFT_SOURCE_UNSUPPORTED: ")
    assert "APPLE_MAIL_MCP_VISIBLE_DRAFTS is off" in message
    assert f"no {action} draft was created" in message
    assert "Do not retry with this message_id" in excinfo.value.suggestion
    assert "mail_compose_draft" in excinfo.value.suggestion


def _reply_args(message_id: str, send: str, window: str) -> list[str]:
    account, mailbox, apple_id = mail_bridge.decode_message_id(message_id)
    return [account, mailbox, apple_id, "Hi", "false", "", send, window]


def _forward_args(message_id: str, send: str, window: str) -> list[str]:
    account, mailbox, apple_id = mail_bridge.decode_message_id(message_id)
    return [account, mailbox, apple_id, "x@example.com", "", "", send, window]


UNCHANGED_REPLIES = [
    # (message, send, visible) -> the script arguments 1.1.9 produced.
    pytest.param(INBOX_ID, False, False, _reply_args(INBOX_ID, "false", "false"), id="inbox-hidden-draft"),
    pytest.param(INBOX_ID, False, True, _reply_args(INBOX_ID, "false", "true"), id="inbox-visible-draft"),
    pytest.param(INBOX_ID, True, False, _reply_args(INBOX_ID, "true", "false"), id="inbox-sent"),
    pytest.param(DRAFTS_ID, False, True, _reply_args(DRAFTS_ID, "false", "true"), id="drafts-visible-draft"),
    pytest.param(DRAFTS_ID, True, False, _reply_args(DRAFTS_ID, "true", "false"), id="drafts-sent-hidden"),
    pytest.param(DRAFTS_ID, True, True, _reply_args(DRAFTS_ID, "true", "true"), id="drafts-sent-visible"),
]


@pytest.mark.parametrize(("message_id", "send", "visible", "expected"), UNCHANGED_REPLIES)
def test_every_other_reply_runs_the_same_script_with_the_same_arguments(monkeypatch, message_id, send, visible, expected) -> None:
    bridge, commands = _bridge_recording_osascript(monkeypatch)

    bridge.reply_message(message_id, body="Hi", send=send, visible=visible)

    assert len(commands) == 1
    assert commands[0][0] == "osascript"
    assert Path(commands[0][1]).name == "reply_message.applescript"
    assert commands[0][2:] == expected


@pytest.mark.parametrize(
    ("message_id", "send", "visible", "expected"),
    [
        pytest.param(INBOX_ID, False, False, _forward_args(INBOX_ID, "false", "false"), id="inbox-hidden-draft"),
        pytest.param(INBOX_ID, False, True, _forward_args(INBOX_ID, "false", "true"), id="inbox-visible-draft"),
        pytest.param(INBOX_ID, True, False, _forward_args(INBOX_ID, "true", "false"), id="inbox-sent"),
        pytest.param(DRAFTS_ID, False, True, _forward_args(DRAFTS_ID, "false", "true"), id="drafts-visible-draft"),
        pytest.param(DRAFTS_ID, True, False, _forward_args(DRAFTS_ID, "true", "false"), id="drafts-sent-hidden"),
    ],
)
def test_every_other_forward_runs_the_same_script_with_the_same_arguments(monkeypatch, message_id, send, visible, expected) -> None:
    bridge, commands = _bridge_recording_osascript(monkeypatch)

    bridge.forward_message(message_id, to=["x@example.com"], send=send, visible=visible)

    assert len(commands) == 1
    assert Path(commands[0][1]).name == "forward_message.applescript"
    arguments = commands[0][2:]
    # The eighth argument is a temporary folder for attachments, new on each call.
    assert arguments[:7] == expected[:7]
    assert arguments[8] == expected[7]
    assert len(arguments) == 9


TOOL_CALLS = [
    pytest.param(lambda bridge, settings, message_id: mail_reply_message(message_id, "Thanks", bridge=bridge, settings=settings), id="mail_reply_message"),
    pytest.param(lambda bridge, settings, message_id: mail_forward_message(message_id, ["x@example.com"], bridge=bridge, settings=settings), id="mail_forward_message"),
    pytest.param(lambda bridge, settings, message_id: mail_reply_latest_in_thread(message_id, "Thanks", bridge=bridge, settings=settings), id="mail_reply_latest_in_thread"),
]


@pytest.mark.parametrize("call", TOOL_CALLS)
def test_tools_return_a_typed_refusal_and_never_reach_mail(monkeypatch, call) -> None:
    # mail_reply_latest_in_thread looks the thread up in the anchor's mailbox
    # first. For a Drafts anchor even that lookup must not run.
    bridge, commands = _bridge_recording_osascript(monkeypatch)

    result = call(bridge, HIDDEN_DRAFTS, DRAFTS_ID)

    assert commands == []
    assert result.ok is False
    assert result.error_code == "DRAFT_SOURCE_UNSUPPORTED"
    # Only the reply was reported to hang, and the message says no more than that.
    assert "A hidden reply to a message in Drafts has hung Mail" in result.message
    assert "forward to a message in Drafts has hung Mail" not in result.message
    assert "Nothing was sent to Mail" in result.message
    assert "mail_compose_draft" in result.suggestion


@pytest.mark.parametrize("call", TOOL_CALLS)
@pytest.mark.parametrize(
    ("settings", "message_id"),
    [
        pytest.param(HIDDEN_DRAFTS, INBOX_ID, id="inbox-hidden"),
        pytest.param(VISIBLE_DRAFTS, DRAFTS_ID, id="drafts-visible"),
        pytest.param(HIDDEN_FULL_ACCESS, DRAFTS_ID, id="drafts-sent"),
    ],
)
def test_tools_still_reach_mail_for_every_other_case(monkeypatch, call, settings, message_id) -> None:
    account, mailbox, _apple_id = mail_bridge.decode_message_id(message_id)
    row = "\x1f".join([account, mailbox, "42", "Hello", "a@example.com", "", "", "date", "true", "Body", ""]) + "\x1e"
    sent = "true" if settings.safety_profile == SafetyProfile.FULL_ACCESS else "false"
    bridge, commands = _bridge_recording_osascript(
        monkeypatch,
        {
            "get_message.applescript": row,
            "reply_message.applescript": f"{sent}\x1fRe: Hello\x1ffalse\x1f\x1ftrue\x1e",
            "forward_message.applescript": f"{sent}\x1fFwd: Hello\x1f\x1ftrue\x1e",
        },
    )

    result = call(bridge, settings, message_id)

    scripts = [Path(command[1]).name for command in commands]
    assert scripts[-1] in {"reply_message.applescript", "forward_message.applescript"}
    assert not hasattr(result, "error_code"), result
    assert result.sent is (sent == "true")


def test_the_refusal_reaches_an_mcp_client_as_an_error_with_the_code(monkeypatch) -> None:
    bridge, commands = _bridge_recording_osascript(monkeypatch)
    server = tools.create_server(settings=HIDDEN_DRAFTS, bridge=bridge)

    async def run():
        async with Client(server) as client:
            return await client.call_tool("mail_reply_message", {"message_id": DRAFTS_ID, "body": "Thanks"})

    result = asyncio.run(run())
    text = json.dumps(result.structured_content, default=str) + " ".join(getattr(item, "text", "") for item in result.content)

    assert commands == []
    assert result.is_error is True
    assert "DRAFT_SOURCE_UNSUPPORTED" in text
    assert '"ok": false' in text or '"ok":false' in text


def _bridge_failing(monkeypatch, failure: str) -> AppleMailBridge:
    def fake_run(command, **kwargs):
        script = Path(command[1]).name
        if script in {"reply_message.applescript", "forward_message.applescript"}:
            if failure == "killed":
                raise TimeoutExpired(command, kwargs["timeout"])
            return mail_bridge.CompletedProcess(command, 1, "", f"{script}: execution error: Mail got an error: AppleEvent timed out. (-1712)")
        return mail_bridge.CompletedProcess(command, 0, GET_MESSAGE_ROW.replace("Drafts", "INBOX"), "")

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    return AppleMailBridge(script_timeout=7)


@pytest.mark.parametrize("failure", ["killed", "apple-event-timeout"])
@pytest.mark.parametrize(
    ("call", "code"),
    [
        pytest.param(lambda bridge: mail_reply_message(INBOX_ID, "Thanks", bridge=bridge, settings=HIDDEN_DRAFTS), "REPLY_FAILED", id="reply"),
        pytest.param(lambda bridge: mail_forward_message(INBOX_ID, ["x@example.com"], bridge=bridge, settings=HIDDEN_DRAFTS), "FORWARD_FAILED", id="forward"),
        pytest.param(lambda bridge: mail_reply_latest_in_thread(INBOX_ID, "Thanks", bridge=bridge, settings=HIDDEN_DRAFTS), "THREAD_REPLY_FAILED", id="reply-latest"),
    ],
)
def test_a_draft_that_times_out_says_mail_may_be_stuck_and_not_to_retry(monkeypatch, failure, call, code) -> None:
    # Stopping osascript does not stop Mail. If Mail is stuck, a blind retry
    # hangs again, and if it was only slow, a retry makes a second draft.
    result = call(_bridge_failing(monkeypatch, failure))

    assert result.ok is False
    assert result.error_code == code
    assert "timed out" in result.message or "(-1712)" in result.message
    assert "Do not retry yet" in result.suggestion
    assert "mail_list_mailboxes" in result.suggestion
    assert "force quit" in result.suggestion
    assert "Drafts mailbox" in result.suggestion


def test_a_lookup_that_times_out_gets_no_draft_advice(monkeypatch) -> None:
    def fake_run(command, **kwargs):
        raise TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(mail_bridge, "run", fake_run)

    result = mail_reply_latest_in_thread(INBOX_ID, "Thanks", bridge=AppleMailBridge(script_timeout=7), settings=HIDDEN_DRAFTS)

    assert result.error_code == "THREAD_REPLY_FAILED"
    assert result.suggestion is None


@pytest.mark.skipif(sys.platform != "darwin", reason="needs osascript")
def test_a_script_that_never_answers_is_stopped_at_the_timeout(tmp_path) -> None:
    # The real kill path, with a script that only sleeps. It names no
    # application, so nothing is launched and Mail is not involved.
    script = tmp_path / "never_answers.applescript"
    script.write_text("delay 60\n")
    bridge = AppleMailBridge(script_timeout=1)

    started = time.monotonic()
    with pytest.raises(MailScriptTimeoutError) as excinfo:
        bridge._run_osascript(script, [])
    elapsed = time.monotonic() - started

    # The script sleeps for 60s, so anything well short of that shows it was stopped.
    assert "timed out after 1s" in str(excinfo.value)
    assert elapsed < 30


def test_the_server_keeps_answering_while_a_mail_call_is_stuck(monkeypatch) -> None:
    # A stuck script holds one worker thread until its timeout. Other
    # requests, such as listing tools, must still be answered meanwhile.
    stuck = threading.Event()
    release = threading.Event()

    def fake_run(command, **kwargs):
        stuck.set()
        if not release.wait(timeout=20):
            raise AssertionError("the stuck call was never released")
        raise TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    server = tools.create_server(settings=HIDDEN_DRAFTS, bridge=AppleMailBridge(script_timeout=7))

    async def run():
        async with Client(server) as client:
            pending = asyncio.create_task(client.call_tool("mail_reply_message", {"message_id": INBOX_ID, "body": "Thanks"}))
            for _ in range(1000):
                if stuck.is_set():
                    break
                await asyncio.sleep(0.01)
            assert stuck.is_set(), "the reply never reached the script runner"
            listed = await asyncio.wait_for(client.list_tools(), timeout=5)
            still_waiting = not pending.done()
            release.set()
            return listed, still_waiting, await asyncio.wait_for(pending, timeout=5)

    listed, still_waiting, result = asyncio.run(run())
    text = json.dumps(result.structured_content, default=str)

    assert len(listed.tools) > 5
    assert still_waiting is True
    assert "REPLY_FAILED" in text and "Do not retry yet" in text
