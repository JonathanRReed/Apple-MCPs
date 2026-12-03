"""The manual check for issue #110, with Mail replaced by canned script output.

These pin the exact lines a person is told to expect, that the check never
tries the reply unless this version refuses it, and that it never prints PASS
on a search it could not trust. They do not show what real Mail does; the
check itself is for that.
"""

from dataclasses import dataclass
from pathlib import Path

import pytest

from apple_mail_mcp import check_drafts_reply, mail_bridge
from apple_mail_mcp.check_drafts_reply import FAIL, INCONCLUSIVE, PASS, run_check
from apple_mail_mcp.config import Settings
from apple_mail_mcp.mail_bridge import AppleMailBridge

SUBJECT = "apple-mcp-110-check-0a1b2c3d"
VERSION = Settings().version


@dataclass
class ScriptError:
    """A script that exits with an error and this text on stderr."""

    stderr: str


def _mailboxes(*names: str) -> str:
    return "".join(f"Personal\x1f{name}\x1e" for name in names)


def _found(mailbox: str, subject: str = SUBJECT, apple_id: str = "7", account: str = "Personal") -> str:
    return "\x1f".join([account, mailbox, apple_id, subject, "me@example.com", "date", "true", ""]) + "\x1e"


def _run(monkeypatch, stdout_for, wait_seconds: float = 30.0) -> tuple[int, list[str], list[str]]:
    """Run the check on a real bridge. Returns (exit code, printed lines, scripts run)."""
    scripts: list[str] = []
    lines: list[str] = []
    now = [0.0]

    def fake_run(command, **kwargs):
        script = Path(command[1]).name
        scripts.append(script)
        answer = stdout_for(script, command[2:], scripts)
        if isinstance(answer, ScriptError):
            return mail_bridge.CompletedProcess(command, 1, "", answer.stderr)
        return mail_bridge.CompletedProcess(command, 0, answer, "")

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
        "7. That mailbox still holds the test draft and no reply or forward to it",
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


def test_the_check_runs_only_scripts_that_list_search_or_save_a_draft(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        return _mailboxes("Drafts") if script == "list_mailboxes.applescript" else _found("Drafts")

    _code, _lines, scripts = _run(monkeypatch, stdout_for)

    assert set(scripts) == {"list_mailboxes.applescript", "compose_draft.applescript", "search_messages.applescript"}


def test_no_recognised_drafts_mailbox_creates_nothing_and_asks_for_the_names(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        assert script == "list_mailboxes.applescript", f"{script} must not run"
        return _mailboxes("INBOX", "Client Acme Unsent")

    code, lines, scripts = _run(monkeypatch, stdout_for)

    assert code == INCONCLUSIVE
    assert scripts == ["list_mailboxes.applescript"]
    assert lines[1] == "1. Mail answers: 2 mailboxes. Recognised as Drafts: none"
    assert lines[2].startswith("INCONCLUSIVE: no mailbox here has a name this version recognises as Drafts")
    assert lines[-1] == "   Nothing was created. Please report the name of the mailbox your drafts go to."
    # Other mailbox names can be private (a client, a project), so none is printed.
    assert "Acme" not in " ".join(lines) and "INBOX" not in " ".join(lines)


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
    assert lines[-1] == f"   Delete the draft '{SUBJECT}' from Drafts by hand. Mail keeps it loaded until Mail next quits."
    assert "reply_message.applescript" not in scripts and "forward_message.applescript" not in scripts


SECRET_ERROR = "search_messages.applescript: execution error: Mail got an error: Can\u2019t get mailbox \"Drafts\" of account \"jo@private.example\". (-1728)"


def _failing_search_from(first_failing_search: int):
    """Canned output where search number `first_failing_search` and later ones fail with an error that names an account."""

    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts")
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        if script == "search_messages.applescript":
            if scripts.count(script) >= first_failing_search:
                return ScriptError(SECRET_ERROR)
            return _found("Drafts")
        raise AssertionError(f"{script} must not run")

    return stdout_for


def test_a_search_that_fails_before_the_reply_is_inconclusive_and_says_so(monkeypatch) -> None:
    code, lines, scripts = _run(monkeypatch, _failing_search_from(1))

    assert code == INCONCLUSIVE
    assert scripts.count("search_messages.applescript") == 1
    assert lines[3].startswith("INCONCLUSIVE: searching Drafts failed (") and lines[3].endswith("), so the reply was not tried.")
    assert "did not show up" not in " ".join(lines)
    assert "private.example" not in " ".join(lines)
    assert "PASS" not in lines


def test_a_final_search_that_fails_is_never_a_pass(monkeypatch) -> None:
    # The reply and forward were refused and Mail answers, but the search that
    # would show a stray reply failed. That must not read as "none found".
    code, lines, _scripts = _run(monkeypatch, _failing_search_from(2))

    assert code == INCONCLUSIVE
    assert lines[4] == "4. Hidden reply to that draft: refused with DRAFT_SOURCE_UNSUPPORTED in 0.0s"
    assert lines[7].startswith("7. INCONCLUSIVE: could not confirm that there is no reply or forward, because the search failed (")
    assert "PASS" not in lines
    assert "private.example" not in " ".join(lines)
    assert lines[-1].startswith(f"Delete the draft '{SUBJECT}'")


def test_a_final_search_that_no_longer_finds_the_test_draft_is_never_a_pass(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts")
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        return _found("Drafts") if scripts.count("search_messages.applescript") == 1 else ""

    code, lines, _scripts = _run(monkeypatch, stdout_for)

    assert code == INCONCLUSIVE
    assert lines[7] == "7. INCONCLUSIVE: could not confirm that there is no reply or forward, because the search no longer finds the test draft in that mailbox"
    assert "PASS" not in lines


def test_a_final_search_that_skipped_the_test_drafts_mailbox_is_never_a_pass(monkeypatch) -> None:
    # Two accounts have a Drafts mailbox. The search script skips a mailbox
    # Mail cannot read without reporting it, so the last search can come back
    # with rows from the other account only. That is not "none found".
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts") + "Work\x1fDrafts\x1e"
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        if scripts.count("search_messages.applescript") == 1:
            return _found("Drafts")
        return _found("Drafts", account="Work", apple_id="3")

    code, lines, _scripts = _run(monkeypatch, stdout_for)

    assert code == INCONCLUSIVE
    assert lines[7] == "7. INCONCLUSIVE: could not confirm that there is no reply or forward, because the search no longer finds the test draft in that mailbox"
    assert "PASS" not in lines


def test_two_mailboxes_with_the_drafts_name_in_one_account_are_never_a_pass(monkeypatch) -> None:
    # The account has two folders named Drafts. A row from one looks the same
    # as a row from the other, so a search that skipped the test draft's
    # folder cannot be told from one that did not.
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts", "drafts")
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        if scripts.count("search_messages.applescript") == 1:
            return _found("Drafts")
        return _found("Drafts", apple_id="8")

    code, lines, _scripts = _run(monkeypatch, stdout_for)

    assert code == INCONCLUSIVE
    assert lines[4] == "4. Hidden reply to that draft: refused with DRAFT_SOURCE_UNSUPPORTED in 0.0s"
    assert lines[7] == (
        "7. INCONCLUSIVE: could not confirm that there is no reply or forward, because that account has more than one mailbox with that name and the search cannot tell them apart"
    )
    assert "PASS" not in lines


def test_a_test_draft_left_visible_is_inconclusive_and_the_reply_is_not_tried(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts")
        if script == "compose_draft.applescript":
            return "99\x1ftrue\x1f\x1e"
        raise AssertionError(f"{script} must not run")

    code, lines, scripts = _run(monkeypatch, stdout_for)

    assert code == INCONCLUSIVE
    assert scripts == ["list_mailboxes.applescript", "compose_draft.applescript"]
    assert lines[2] == "INCONCLUSIVE: Mail left the test draft's window open, so this is not the hidden case and the reply was not tried."
    assert lines[3] == f"   Close that window, then delete the draft '{SUBJECT}' from Drafts by hand."
    assert "PASS" not in lines and not any("Created a hidden draft" in line for line in lines)


def test_a_version_that_would_not_refuse_never_tries_the_reply(monkeypatch) -> None:
    # The check asks the guard itself first. If the guard would let the call
    # through, the tool is not called, so the check cannot cause the hang.
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts")
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        if script == "search_messages.applescript":
            return _found("Drafts")
        raise AssertionError(f"{script} must not run")

    monkeypatch.setattr(check_drafts_reply, "refuse_hidden_draft_from_drafts", lambda *args, **kwargs: None)
    monkeypatch.setattr(check_drafts_reply, "mail_reply_message", lambda *args, **kwargs: pytest.fail("the reply must not be tried"))
    monkeypatch.setattr(check_drafts_reply, "mail_forward_message", lambda *args, **kwargs: pytest.fail("the forward must not be tried"))

    code, lines, _scripts = _run(monkeypatch, stdout_for)

    assert code == FAIL
    assert lines[4] == "4. FAIL: this version would not refuse a hidden reply to that draft, so it was not tried"
    assert lines[5] == "5. FAIL: this version would not refuse a hidden forward to that draft, so it was not tried"
    assert "PASS" not in lines


def test_a_tool_that_does_not_refuse_fails_the_check(monkeypatch) -> None:
    def stdout_for(script, args, scripts):
        if script == "list_mailboxes.applescript":
            return _mailboxes("INBOX", "Drafts")
        if script == "compose_draft.applescript":
            return "99\x1ffalse\x1f\x1e"
        return _found("Drafts")

    monkeypatch.setattr(check_drafts_reply, "mail_reply_message", lambda *args, **kwargs: check_drafts_reply.ErrorResponse(ok=False, error_code="REPLY_FAILED", message=SECRET_ERROR))

    code, lines, _scripts = _run(monkeypatch, stdout_for)

    assert code == FAIL
    assert lines[4] == "4. FAIL: hidden reply to that draft was not refused (REPLY_FAILED, 0.0s)"
    assert lines[5] == "5. Hidden forward to that draft: refused with DRAFT_SOURCE_UNSUPPORTED in 0.0s"
    assert "private.example" not in " ".join(lines)
    assert "PASS" not in lines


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
    assert lines[-2].startswith("6. FAIL: Mail stopped answering afterwards (")
    assert lines[-1].startswith(f"Delete the draft '{SUBJECT}'")
    assert "PASS" not in lines


def test_the_check_refuses_to_run_off_macos(monkeypatch, capsys) -> None:
    monkeypatch.setattr(check_drafts_reply.sys, "platform", "linux")
    monkeypatch.setattr(check_drafts_reply, "run_check", lambda *args, **kwargs: pytest.fail("must not run"))

    assert check_drafts_reply.main([]) == INCONCLUSIVE
    assert capsys.readouterr().out == "INCONCLUSIVE: this check needs macOS and Mail.\n"
