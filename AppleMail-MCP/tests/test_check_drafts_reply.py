"""The manual check for issue #110, with Mail replaced by canned script output.

These pin the exact lines a person is told to expect, and that the check never
tries the reply unless this version refuses it. They do not show what real
Mail does; the check itself is for that.
"""

from pathlib import Path

import pytest

from apple_mail_mcp import check_drafts_reply, mail_bridge
from apple_mail_mcp.check_drafts_reply import FAIL, INCONCLUSIVE, PASS, run_check
from apple_mail_mcp.config import Settings
from apple_mail_mcp.mail_bridge import AppleMailBridge

SUBJECT = "apple-mcp-110-check-0a1b2c3d"
VERSION = Settings().version


def _mailboxes(*names: str) -> str:
    return "".join(f"Personal\x1f{name}\x1e" for name in names)


def _found(mailbox: str, subject: str = SUBJECT, apple_id: str = "7") -> str:
    return "\x1f".join(["Personal", mailbox, apple_id, subject, "me@example.com", "date", "true", ""]) + "\x1e"


def _run(monkeypatch, stdout_for, wait_seconds: float = 30.0) -> tuple[int, list[str], list[str]]:
    """Run the check on a real bridge. Returns (exit code, printed lines, scripts run)."""
    scripts: list[str] = []
    lines: list[str] = []
    now = [0.0]

    def fake_run(command, **kwargs):
        script = Path(command[1]).name
        scripts.append(script)
        return mail_bridge.CompletedProcess(command, 0, stdout_for(script, command[2:], scripts), "")

    monkeypatch.setattr(mail_bridge, "run", fake_run)
    code = run_check(
        AppleMailBridge(script_timeout=7),
        wait_seconds=wait_seconds,
        out=lines.append,
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
        clock=lambda: now[0],
        subject=SUBJECT,
    )
    return code, lines, scripts


def test_a_pass_prints_exactly_the_documented_lines(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts", "Sent Messages")
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        if script == "search_messages.applescript":
            return _found("Drafts")
        raise AssertionError(f"{script} must not run")

    code, lines, scripts = _run(monkeypatch, stdout_for)

    assert code == PASS
    assert lines == [
        f"apple-mcp-mail {VERSION}, safe_manage, drafts hidden. Nothing is sent.",
        "1. Mail answers: 3 mailboxes. Recognised as Drafts: Drafts",
        f"2. Created a hidden draft with the subject {SUBJECT} (visible: false)",
        "3. Found it in the mailbox 'Drafts'",
        "4. Hidden reply to that draft: refused with DRAFT_SOURCE_UNSUPPORTED in 0.0s",
        "5. Hidden forward to that draft: refused with DRAFT_SOURCE_UNSUPPORTED in 0.0s",
        "6. Mail still answers: 3 mailboxes in 0.0s",
        "7. Drafts holds no reply or forward to the test draft",
        "PASS",
        f"Delete the draft '{SUBJECT}' from Drafts by hand. Mail keeps it loaded until Mail next quits.",
    ]
    assert "reply_message.applescript" not in scripts and "forward_message.applescript" not in scripts
    assert "Personal" not in " ".join(lines)


def test_the_test_draft_has_no_recipients_and_is_created_hidden(monkeypatch) -> None:
    composed: list[list[str]] = []

    def stdout_for(script, args, scripts):
        if script == "compose_draft.applescript":
            composed.append(args)
            return "99\x1ffalse\x1f\x1e"
        return _mailboxes("Drafts") if script == "list_mailboxes.applescript" else _found("Drafts")

    _run(monkeypatch, stdout_for)

    to, cc, bcc, subject = composed[0][:4]
    assert (to, cc, bcc, subject) == ("", "", "", SUBJECT)
    assert "false" in composed[0]
    assert "send_message.applescript" not in composed


def test_no_recognised_drafts_mailbox_creates_nothing_and_asks_for_the_names(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        assert script == "list_mailboxes.applescript", f"{script} must not run"
        return _mailboxes("INBOX", "Entwürfe")

    code, lines, scripts = _run(monkeypatch, stdout_for)

    assert code == INCONCLUSIVE
    assert scripts == ["list_mailboxes.applescript"]
    assert lines[1] == "1. Mail answers: 2 mailboxes. Recognised as Drafts: none"
    assert lines[2].startswith("INCONCLUSIVE: no mailbox here has a name this version recognises as Drafts")
    assert lines[-1] == "   Entwürfe, INBOX"


def test_a_draft_that_never_shows_up_is_inconclusive_and_the_reply_is_not_tried(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts")
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        if script == "search_messages.applescript":
            return ""
        raise AssertionError(f"{script} must not run")

    code, lines, scripts = _run(monkeypatch, stdout_for, wait_seconds=6)

    assert code == INCONCLUSIVE
    assert scripts.count("search_messages.applescript") == 4
    assert lines[3] == "INCONCLUSIVE: the draft did not show up in Drafts within 6s, so the reply was not tried."
    assert lines[-1] == f"   Delete the draft '{SUBJECT}' by hand."


def test_a_reply_that_got_through_fails_the_check(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts")
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        if scripts.count("search_messages.applescript") == 1:
            return _found("Drafts")
        return _found("Drafts") + _found("Drafts", subject=f"Re: {SUBJECT}", apple_id="8")

    code, lines, _scripts = _run(monkeypatch, stdout_for)

    assert code == FAIL
    assert "7. FAIL: Drafts holds 1 reply or forward to the test draft" in lines
    assert "PASS" not in lines


def test_mail_going_quiet_afterwards_fails_the_check(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            if scripts.count("list_mailboxes.applescript") == 2:
                raise mail_bridge.TimeoutExpired(["osascript"], 7)
            return _mailboxes("INBOX", "Drafts")
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        return _found("Drafts")

    code, lines, _scripts = _run(monkeypatch, stdout_for)

    assert code == FAIL
    assert lines[-1].startswith("6. FAIL: Mail stopped answering afterwards: AppleScript 'list_mailboxes.applescript' timed out after 7s.")


def test_the_check_refuses_to_run_off_macos(monkeypatch, capsys) -> None:
    monkeypatch.setattr(check_drafts_reply.sys, "platform", "linux")
    monkeypatch.setattr(check_drafts_reply, "run_check", lambda *args, **kwargs: pytest.fail("must not run"))

    assert check_drafts_reply.main([]) == INCONCLUSIVE
    assert "needs macOS" in capsys.readouterr().out
