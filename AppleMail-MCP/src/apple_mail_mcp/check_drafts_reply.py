"""Manual check for issue #110, run against real Mail by a person.

    uvx --from apple-mcp-mail python -m apple_mail_mcp.check_drafts_reply

With drafts hidden, a reply saved as a draft to a message that is itself in
the Drafts mailbox hung Mail. Since 1.1.10 the server refuses that reply, and
the matching forward, before anything is sent to Mail. This check shows the
refusal on a real Drafts mailbox and that Mail still answers afterwards.

It creates one hidden draft with no recipients and a made-up subject, and it
never sends mail: it runs in safe_manage, where nothing is sent. It never
tries the reply unless this version will refuse it, so it cannot cause the
hang. It prints mailbox names and counts, never account names or addresses.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from uuid import uuid4

from apple_mail_mcp.config import Settings
from apple_mail_mcp.mail_bridge import AppleMailBridge, decode_message_id, is_drafts_mailbox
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
    out(f"apple-mcp-mail {settings.version}, safe_manage, drafts hidden. Nothing is sent.")

    listed = mail_list_mailboxes(bridge=bridge)
    if isinstance(listed, ErrorResponse):
        out(f"FAIL: Mail did not list its mailboxes: {listed.message}")
        return FAIL
    names = sorted({mailbox.name for mailbox in listed.mailboxes})
    drafts_names = [name for name in names if is_drafts_mailbox(name)]
    out(f"1. Mail answers: {listed.count} mailboxes. Recognised as Drafts: {', '.join(drafts_names) or 'none'}")
    if not drafts_names:
        out("INCONCLUSIVE: no mailbox here has a name this version recognises as Drafts, so it would not refuse the reply.")
        out("   Nothing was created. Please report these mailbox names, with anything private removed:")
        out("   " + ", ".join(names))
        return INCONCLUSIVE

    draft = mail_compose_draft(to=[], subject=token, body="Made by the issue 110 check. Safe to delete.", bridge=bridge, settings=settings)
    if isinstance(draft, ErrorResponse):
        out(f"FAIL: could not create the test draft: {draft.error_code}: {draft.message}")
        return FAIL
    out(f"2. Created a hidden draft with the subject {token} (visible: {str(draft.visible).lower()})")

    def find() -> list[MessageSummary]:
        found: list[MessageSummary] = []
        for name in drafts_names:
            result = mail_search_messages(query=token, mailbox=name, bridge=bridge, settings=settings)
            if not isinstance(result, ErrorResponse):
                found.extend(row for row in result.results if token in row.subject)
        return found

    deadline = clock() + wait_seconds
    rows = find()
    while not rows and clock() < deadline:
        sleep(2.0)
        rows = find()
    if not rows:
        out(f"INCONCLUSIVE: the draft did not show up in {', '.join(drafts_names)} within {wait_seconds:g}s, so the reply was not tried.")
        out("   If your drafts go to a mailbox with another name, please report that name.")
        out(f"   Delete the draft '{token}' by hand.")
        return INCONCLUSIVE
    source = rows[0]
    mailbox = decode_message_id(source.message_id)[1]
    out(f"3. Found it in the mailbox '{mailbox}'")
    if not is_drafts_mailbox(mailbox):
        out("INCONCLUSIVE: that mailbox name is not recognised as Drafts, so the reply was not tried.")
        return INCONCLUSIVE

    verdict = PASS
    attempts = (
        ("reply", lambda: mail_reply_message(source.message_id, "This reply must be refused.", bridge=bridge, settings=settings)),
        ("forward", lambda: mail_forward_message(source.message_id, ["nobody@example.invalid"], bridge=bridge, settings=settings)),
    )
    for step, (action, attempt) in enumerate(attempts, start=4):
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
        out(f"6. FAIL: Mail stopped answering afterwards: {listed.message}")
        return FAIL
    out(f"6. Mail still answers: {listed.count} mailboxes in {elapsed:.1f}s")

    # Mail can re-save a loaded draft, so only a message with another subject
    # ("Re: ..." or "Fwd: ...") counts as a reply or forward that got through.
    extras = [row for row in find() if row.subject.strip() != token]
    if not extras:
        out("7. Drafts holds no reply or forward to the test draft")
    else:
        out(f"7. FAIL: Drafts holds {len(extras)} reply or forward to the test draft")
        verdict = FAIL

    if verdict == PASS:
        out("PASS")
    out(f"Delete the draft '{token}' from Drafts by hand. Mail keeps it loaded until Mail next quits.")
    return verdict


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m apple_mail_mcp.check_drafts_reply",
        description="Check against real Mail that a hidden reply to a message in Drafts is refused and Mail keeps answering (issue #110). Creates one hidden draft with no recipients. Never sends mail.",
    )
    parser.add_argument("--wait", type=float, default=30.0, help="Seconds to wait for the draft to appear in Drafts (default 30).")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        print("This check needs macOS and Mail.")
        return INCONCLUSIVE
    return run_check(AppleMailBridge(), wait_seconds=args.wait)


if __name__ == "__main__":
    raise SystemExit(main())
