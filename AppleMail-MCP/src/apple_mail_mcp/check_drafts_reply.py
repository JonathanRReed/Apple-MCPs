"""Manual check for issue #110, run against real Mail by a person.

    uvx --from 'apple-mcp-mail>=1.1.10' python -m apple_mail_mcp.check_drafts_reply

With drafts hidden, a reply saved as a draft to a message that is itself in
the Drafts mailbox hung Mail. Since 1.1.10 the server refuses that reply, and
the matching forward, before anything is sent to Mail. This check shows the
refusal on a real Drafts mailbox and that Mail still answers afterwards.

It creates one hidden draft with no recipients and a made-up subject, and it
never sends mail: it runs in safe_manage, where nothing is sent. Before each
attempt it confirms for itself that the call will be refused, and it does not
make the call otherwise, so it cannot cause the hang.

It prints counts, error codes and the name of a mailbox it recognises as
Drafts. It does not print other mailbox names, account names, addresses or
Mail's own error text. Look the output over before you share it anyway.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from uuid import uuid4

from apple_mail_mcp.config import Settings
from apple_mail_mcp.mail_bridge import AppleMailBridge, MailDraftsSourceError, decode_message_id, is_drafts_mailbox, refuse_hidden_draft_from_drafts
from apple_mail_mcp.models import ErrorResponse, MessageSummary, SafetyProfile
from apple_mail_mcp.tools import (
    mail_compose_draft,
    mail_forward_message,
    mail_list_mailboxes,
    mail_reply_message,
    mail_search_messages,
)

REFUSAL_CODE = "DRAFT_SOURCE_UNSUPPORTED"
PASS, FAIL, INCONCLUSIVE = 0, 1, 2


def _will_be_refused(message_id: str, action: str) -> bool:
    """Ask the guard directly, without calling the tool that would reach Mail."""
    try:
        refuse_hidden_draft_from_drafts(message_id, action, send=False, visible=False)
    except MailDraftsSourceError:
        return True
    return False


def run_check(
    bridge: AppleMailBridge,
    wait_seconds: float = 30.0,
    out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    subject: str | None = None,
) -> int:
    settings = Settings(safety_profile=SafetyProfile.SAFE_MANAGE, visible_drafts=False)
    token = subject or f"apple-mcp-110-check-{uuid4().hex[:8]}"
    cleanup = f"Delete the draft '{token}' from Drafts by hand. Mail keeps it loaded until Mail next quits."
    out(f"apple-mcp-mail {settings.version}, safe_manage, drafts hidden. Nothing is sent.")

    listed = mail_list_mailboxes(bridge=bridge)
    if isinstance(listed, ErrorResponse):
        out(f"FAIL: Mail did not list its mailboxes ({listed.error_code}). Nothing was created.")
        return FAIL
    drafts_names = sorted({mailbox.name for mailbox in listed.mailboxes if is_drafts_mailbox(mailbox.name)})
    out(f"1. Mail answers: {listed.count} mailboxes. Recognised as Drafts: {', '.join(drafts_names) or 'none'}")
    if not drafts_names:
        out("INCONCLUSIVE: no mailbox here has a name this version recognises as Drafts, so it would not refuse the reply.")
        out("   Nothing was created. Please report the name of the mailbox your drafts go to.")
        return INCONCLUSIVE

    draft = mail_compose_draft(to=[], subject=token, body="Made by the issue 110 check. Safe to delete.", bridge=bridge, settings=settings)
    if isinstance(draft, ErrorResponse):
        out(f"FAIL: could not create the test draft ({draft.error_code}). Check Drafts for '{token}' and delete it if it is there.")
        return FAIL
    if draft.visible:
        # The report was about a source draft that Mail holds hidden. A window
        # left open is a different case, so nothing more is tried.
        out("INCONCLUSIVE: Mail left the test draft's window open, so this is not the hidden case and the reply was not tried.")
        out(f"   Close that window, then delete the draft '{token}' from Drafts by hand.")
        return INCONCLUSIVE
    out(f"2. Created a hidden draft with the subject {token} (visible: false)")

    def find() -> tuple[list[MessageSummary], str | None]:
        """Messages in Drafts with the test subject in theirs, and the first search error if any."""
        found: list[MessageSummary] = []
        problem: str | None = None
        for name in drafts_names:
            result = mail_search_messages(query=token, mailbox=name, bridge=bridge, settings=settings)
            if isinstance(result, ErrorResponse):
                problem = problem or result.error_code
            else:
                found.extend(row for row in result.results if token in row.subject)
        return found, problem

    deadline = clock() + wait_seconds
    rows, problem = find()
    while not rows and not problem and clock() < deadline:
        sleep(2.0)
        rows, problem = find()
    if problem:
        out(f"INCONCLUSIVE: searching Drafts failed ({problem}), so the reply was not tried.")
        out(f"   {cleanup}")
        return INCONCLUSIVE
    if not rows:
        out(f"INCONCLUSIVE: the draft did not show up in {', '.join(drafts_names)} within {wait_seconds:g}s, so the reply was not tried.")
        out("   If your drafts go to a mailbox with another name, please report that name.")
        out(f"   {cleanup}")
        return INCONCLUSIVE
    source = rows[0]
    home = decode_message_id(source.message_id)[:2]
    out(f"3. Found it in the mailbox '{home[1]}'")

    verdict = PASS
    attempts = (
        ("reply", lambda: mail_reply_message(source.message_id, "This reply must be refused.", bridge=bridge, settings=settings)),
        ("forward", lambda: mail_forward_message(source.message_id, ["nobody@example.invalid"], bridge=bridge, settings=settings)),
    )
    for step, (action, attempt) in enumerate(attempts, start=4):
        if not _will_be_refused(source.message_id, action):
            out(f"{step}. FAIL: this version would not refuse a hidden {action} to that draft, so it was not tried")
            verdict = FAIL
            continue
        started = clock()
        result = attempt()
        elapsed = clock() - started
        code = result.error_code if isinstance(result, ErrorResponse) else "no error"
        if code == REFUSAL_CODE:
            out(f"{step}. Hidden {action} to that draft: refused with {REFUSAL_CODE} in {elapsed:.1f}s")
        else:
            out(f"{step}. FAIL: hidden {action} to that draft was not refused ({code}, {elapsed:.1f}s)")
            verdict = FAIL

    started = clock()
    listed = mail_list_mailboxes(bridge=bridge)
    elapsed = clock() - started
    if isinstance(listed, ErrorResponse):
        out(f"6. FAIL: Mail stopped answering afterwards ({listed.error_code})")
        out(cleanup)
        return FAIL
    out(f"6. Mail still answers: {listed.count} mailboxes in {elapsed:.1f}s")

    # Mail can re-save a loaded draft, so only a message with another subject
    # ("Re: ..." or "Fwd: ...") counts as a reply or forward that got through.
    # The search skips a mailbox Mail cannot read and says nothing about it,
    # so "none found" is only believed for the mailbox that holds the test
    # draft, and only when the search still returns the test draft from it.
    # An account with two mailboxes of that name gives rows that cannot be
    # told apart, so nothing is claimed there either.
    rows, problem = find()
    extras = [row for row in rows if row.subject.strip() != token]
    still_there = any(decode_message_id(row.message_id)[:2] == home for row in rows)
    same_name = sum((mailbox.account.casefold(), mailbox.name.casefold()) == (home[0].casefold(), home[1].casefold()) for mailbox in listed.mailboxes)
    if extras:
        out(f"7. FAIL: Drafts holds {len(extras)} reply or forward to the test draft")
        verdict = FAIL
    elif problem or not still_there or same_name > 1:
        if problem:
            reason = f"the search failed ({problem})"
        elif not still_there:
            reason = "the search no longer finds the test draft in that mailbox"
        else:
            reason = "that account has more than one mailbox with that name and the search cannot tell them apart"
        out(f"7. INCONCLUSIVE: could not confirm that there is no reply or forward, because {reason}")
        verdict = verdict or INCONCLUSIVE
    else:
        out("7. That mailbox still holds the test draft and no reply or forward to it")

    if verdict == PASS:
        out("PASS")
    out(cleanup)
    return verdict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m apple_mail_mcp.check_drafts_reply",
        description="Check against real Mail that a hidden reply to a message in Drafts is refused and Mail keeps answering (issue #110). Creates one hidden draft with no recipients. Never sends mail.",
    )
    parser.add_argument("--wait", type=float, default=30.0, help="Seconds to wait for the draft to appear in Drafts (default 30).")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        print("INCONCLUSIVE: this check needs macOS and Mail.")
        return INCONCLUSIVE
    return run_check(AppleMailBridge(), wait_seconds=args.wait)


if __name__ == "__main__":
    raise SystemExit(main())
