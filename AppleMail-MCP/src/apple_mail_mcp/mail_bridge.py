from __future__ import annotations

import ctypes
import json
import os
import sys
from datetime import datetime
from email.utils import getaddresses
from importlib.resources import as_file, files
from itertools import repeat, zip_longest
from math import isfinite
from mimetypes import guess_type
from os.path import splitext
from pathlib import Path
from re import sub
from shutil import copyfileobj
from subprocess import CompletedProcess, TimeoutExpired, run
from tempfile import TemporaryDirectory
from time import time, tzset
from unicodedata import category, normalize
from urllib.parse import quote, unquote

from apple_mail_mcp.config import VISIBLE_DRAFTS_ENV_VAR, load_settings
from apple_mail_mcp.models import (
    AttachmentRecord,
    AttachmentSaveRecord,
    DeleteRecord,
    DraftRecord,
    FailedAttachment,
    ForwardRecord,
    MailboxRecord,
    MarkRecord,
    MessagePage,
    MessageRecord,
    MessageSummary,
    MoveRecord,
    ReplyRecord,
    SavedAttachment,
    SearchGap,
    SendRecord,
)
from apple_mcp_common.apple_events import classify_apple_event_error

FIELD_SEPARATOR = "\x1f"
LIST_SEPARATOR = "\x1d"
RECORD_SEPARATOR = "\x1e"
BODY_PAGE_CHARACTERS = 50_000
ALL_MAILBOXES = "*"  # search_messages.applescript knows it too


class MailBridgeError(Exception):
    def __init__(self, message: str, suggestion: str | None = None, *, code: str | None = None) -> None:
        super().__init__(message)
        self.suggestion = suggestion
        self.code = code


class InvalidInputError(ValueError):
    def __init__(self, message: str, suggestion: str) -> None:
        super().__init__(message)
        self.suggestion = suggestion


class MailScriptTimeoutError(MailBridgeError):
    pass


class MailDraftsSourceError(MailBridgeError):
    """A hidden reply or forward draft was asked for on a message that is itself in Drafts.

    The reply has hung Mail (issue #110), and which Mail call blocks is not
    known. So both are refused here, before any script runs.
    """

    def __init__(self, message: str, suggestion: str) -> None:
        super().__init__(message)
        self.suggestion = suggestion


class MailSendStatusUnknownError(MailBridgeError):
    """A send-type script timed out, so the message may or may not have gone out.

    Killing osascript does not cancel an Apple event Mail has already received,
    so a timeout after `send` is not proof of failure. Callers must not retry
    blindly or the recipient can get the message twice.
    """

    def __init__(self, message: str, suggestion: str) -> None:
        super().__init__(message)
        self.suggestion = suggestion


_FIND_MESSAGE = "Call mail_search_messages and pass a message_id exactly as it returns it. A message gets a new one when it moves."
_FIND_NAMES = "Call mail_list_mailboxes and use an account and mailbox exactly as it returns them."
_SAME_NAME = "Ask the user to rename one of them in Mail, then search again for a new message_id."
# Codes raised by the AppleScript files, and what the agent should do next.
_NEXT_STEPS = {
    "MESSAGE_NOT_FOUND": _FIND_MESSAGE,
    "MESSAGE_ID_MISMATCH": _FIND_MESSAGE,
    "INVALID_MESSAGE_ID": _FIND_MESSAGE,
    "ACCOUNT_NOT_FOUND": _FIND_NAMES,
    "MAILBOX_NOT_FOUND": _FIND_NAMES,
    "TARGET_ACCOUNT_NOT_FOUND": _FIND_NAMES,
    "TARGET_MAILBOX_NOT_FOUND": _FIND_NAMES,
    "ACCOUNT_AMBIGUOUS": f"Two Mail accounts share this name. {_SAME_NAME}",
    "MAILBOX_AMBIGUOUS": f"Two mailboxes in this account share this name. {_SAME_NAME}",
    "TARGET_ACCOUNT_AMBIGUOUS": f"Two Mail accounts share this name. {_SAME_NAME}",
    "TARGET_MAILBOX_AMBIGUOUS": f"Two mailboxes in the target account share this name. {_SAME_NAME}",
}


def encode_message_id(account: str, mailbox: str, apple_id: str) -> str:
    return "|".join(quote(part, safe="") for part in (account, mailbox, apple_id))


def decode_message_id(message_id: str) -> tuple[str, str, str]:
    parts = message_id.split("|")
    if len(parts) != 3:
        raise MailBridgeError(f"Invalid message_id: '{message_id}'.", _FIND_MESSAGE)
    account, mailbox, apple_id = (unquote(part) for part in parts)
    return account, mailbox, apple_id


DRAFTS_MAILBOX_NAMES = frozenset(
    normalize("NFC", name)
    for name in {
        "drafts",
        "draft",
        "entwürfe",
        "brouillons",
        "borradores",
        "bozze",
        "rascunhos",
        "concepten",
        "utkast",
        "kladder",
        "luonnokset",
        "черновики",
        "下書き",
        "草稿",
        "임시보관함",
        "المسودات",
        "ड्राफ़्ट",
    }
)
DRAFTS_MAILBOX_PARENTS = ("[gmail]/", "[google mail]/", "inbox/", "inbox.")


def is_drafts_mailbox(mailbox: str) -> bool:
    """Whether a mailbox name is a Drafts mailbox's name.

    Whole names only, so a folder such as "Projects/Drafts" or "Old Drafts" is
    left alone. Mail matches mailbox names without regard to case, so this
    does too. A Drafts mailbox under any other name is not recognised.
    """
    name = normalize("NFC", mailbox).strip().casefold()
    for parent in DRAFTS_MAILBOX_PARENTS:
        if name.startswith(parent):
            name = name[len(parent) :]
            break
    return name in DRAFTS_MAILBOX_NAMES


def refuse_hidden_draft_from_drafts(message_id: str, action: str, send: bool, visible: bool) -> None:
    """Refuse a hidden reply or forward draft whose source message is in Drafts.

    Issue #110: with drafts hidden, a reply saved as a draft to a message in
    the Drafts mailbox never returned and Mail had to be force quit. The call
    is refused before anything is sent to Mail, which is safe whichever Mail
    call was the one that blocked. No forward has been seen to hang; it is
    refused because it takes the same steps. A reply or forward that is sent,
    one whose window stays open, and one to a message in any other mailbox
    are untouched.
    """
    if send or visible:
        return
    _account, mailbox, _apple_id = decode_message_id(message_id)
    if not is_drafts_mailbox(mailbox):
        return
    # Only the reply has been seen to hang. A forward takes the same steps.
    why = "so it was not attempted" if action == "reply" else f"and a {action} takes the same steps, so it was not attempted either"
    raise MailDraftsSourceError(
        f"DRAFT_SOURCE_UNSUPPORTED: This message is in the '{mailbox}' mailbox and {VISIBLE_DRAFTS_ENV_VAR} is off. "
        f"A hidden reply to a message in Drafts has hung Mail, {why}. "
        f"Nothing was sent to Mail and no {action} draft was created.",
        "Do not retry with this message_id. Reply to or forward the received message instead, or write the text "
        "as a new draft with mail_compose_draft. See 'Mail: timeouts and sends' in the troubleshooting guide.",
    )


# A draft-mode reply or forward never sends, so its timeout keeps the ordinary
# error code. It still must not invite a blind retry: stopping osascript does
# not stop Mail, and Mail may be stuck.
DRAFT_TIMEOUT_SUGGESTION = (
    "Do not retry yet. Mail may have stopped responding, and the draft may or may not have been saved. "
    "Call mail_list_mailboxes: if that also times out, ask the user to quit Mail (force quit if it will not quit) "
    "and open it again. Then check the Drafts mailbox for the draft before trying again, or a second copy may be created."
)


_ESCAPES = {"\\": "\\", "n": "\n", "d": LIST_SEPARATOR, "e": RECORD_SEPARATOR, "f": FIELD_SEPARATOR}


def _restore_text(value: str) -> str:
    """Undo sanitizeText from the AppleScript files."""
    return sub(r"\\([\\ndef])", lambda match: _ESCAPES[match[1]], value)


def _parse_bool(value: str) -> bool:
    return value.strip().lower() == "true"


def _parse_number(value: str) -> float | None:
    try:
        epoch = float(value)
    except ValueError:
        return None
    return epoch if isfinite(epoch) else None


def _parse_date(value: str | None) -> float | None:
    """Read a local ISO date, or the UTC text that an NSDate gives."""
    try:
        return datetime.fromisoformat((value or "").replace(" +0000", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        return None


def _fold(text: str) -> str:
    return normalize("NFC", normalize("NFC", text).casefold())


def _contains(text: str, wanted: str) -> bool:
    """Match as Mail's own `contains` does: any case, but accents count."""
    return _fold(wanted) in _fold(text)


def _gap_reason(reason: str) -> str:
    if reason == "NO_INBOX":
        return "No inbox was found for this account. Call mail_list_mailboxes and pass its inbox name as mailbox."
    if reason.endswith("(-1712)"):
        return "The search ran out of time here. Search this account and mailbox alone, and leave out recipient, which is the slowest to read."
    return f"Mail could not read it: {reason}"


def _group_gaps(gaps: list[SearchGap]) -> list[SearchGap]:
    """Report the mailboxes of an account that failed for the same reason as one gap."""
    grouped: dict[tuple[str, str], list[str]] = {}
    for gap in gaps:
        grouped.setdefault((gap.account, gap.reason), []).append(gap.mailbox or "")
    return [
        SearchGap(account, ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else ""), reason)
        for (account, reason), names in grouped.items()
    ]


def _split_records(raw: str) -> list[list[str]]:
    if not raw:
        return []
    records: list[list[str]] = []
    for record in raw.split(RECORD_SEPARATOR):
        if not record:
            continue
        records.append(record.split(FIELD_SEPARATOR))
    return records


def _send_status_unknown(exc: MailScriptTimeoutError, action: str, account: str | None) -> MailSendStatusUnknownError:
    where = f"the '{account}' account's" if account else "the sending account's"
    return MailSendStatusUnknownError(
        f"SEND_STATUS_UNKNOWN: {exc} Mail may already have {action}; stopping osascript does not cancel a send Mail has started.",
        f"Do not retry yet, or it may be sent twice. List the newest mail in {where} Sent mailbox: mail_search_messages with "
        "query '*' and mailbox 'Sent Messages' (or that account's name for it from mail_list_mailboxes). Words from the body "
        "find nothing, as only subjects and senders are searched. If it is not there, it may still be waiting to go out, "
        "so tell the user and let them decide whether to send it again.",
    )


def _draft_visible(row: list[str], index: int) -> bool:
    # The script reports whether the draft's window is open. A window is
    # assumed when the field is missing, which is what the draft tools did
    # before they could hide one.
    return _parse_bool(row[index]) if len(row) > index and row[index] else True


def _has_control_characters(value: str) -> bool:
    return any(ord(char) < 32 or ord(char) == 127 or char in {"\u2028", "\u2029"} for char in value)


_ONE_ADDRESS = 'Pass a list with one address per item, such as ["ann@example.com", "bob@example.com"].'


def validate_recipients(values: list[str] | None, *, field_name: str = "recipients") -> list[str]:
    """Validate and normalize recipient addresses before delimiter serialization."""
    if values is None:
        return []
    normalized: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            raise InvalidInputError(f"{field_name} entries must be strings", _ONE_ADDRESS)
        if _has_control_characters(raw):
            raise InvalidInputError(f"{field_name} entries must not contain control characters", _ONE_ADDRESS)
        cleaned = raw.strip()
        if not cleaned:
            raise InvalidInputError(f"{field_name} entries must not be empty", _ONE_ADDRESS)
        if len(getaddresses([cleaned])) > 1:
            raise InvalidInputError(f"{field_name} entries must each contain a single recipient address", _ONE_ADDRESS)
        normalized.append(cleaned)
    return normalized


def validate_sender_account(from_account: str | None) -> str | None:
    if from_account is None:
        return None
    if _has_control_characters(from_account):
        raise InvalidInputError("from_account must not contain control characters", _FIND_NAMES)
    return from_account.strip() or None


def _split_list(raw: str) -> list[str]:
    if not raw:
        return []
    return [_restore_text(item) for item in raw.split(LIST_SEPARATOR) if item]


def _type_from_name(name: str) -> str | None:
    guessed, compression = guess_type(name)
    return None if compression else guessed  # for a.tar.gz the guess is only about the tar inside


def _attachment_records(names: str, types: str, sizes: str) -> list[AttachmentRecord]:
    """Pair up Mail's three lists. An unnamed attachment is left out, as nothing can refer to it."""
    records = []
    columns = (raw.split(LIST_SEPARATOR) for raw in (names, types, sizes))
    for index, (name, mime_type, size) in enumerate(zip_longest(*columns, fillvalue=""), start=1):
        if name:
            size_bytes = _parse_number(size)
            file_name = _restore_text(name)
            # Mail on macOS 27 gives no types.
            record = AttachmentRecord(file_name, _restore_text(mime_type) or _type_from_name(file_name), None if size_bytes is None else int(size_bytes))
            record.index = index
            records.append(record)
    return records


def safe_file_name(name: str) -> str:
    """Turn a sender's file name into one that stays in its folder and shows its real extension."""
    visible = "".join(char for char in name if category(char) not in {"Cc", "Cf", "Cs", "Zl", "Zp"})
    cleaned = " ".join(sub(r"[/\\:]", "_", visible).split()).lstrip(". ") or "attachment"
    stem, extension = splitext(cleaned)
    if len(extension.encode()) > 40:
        stem, extension = cleaned, ""
    return stem.encode()[: 200 - len(extension.encode())].decode(errors="ignore") + extension


def _quarantine(path: Path) -> None:
    """Mark a file as downloaded, so macOS checks it before it opens."""
    if sys.platform != "darwin":
        return
    libc = ctypes.CDLL(None, use_errno=True)
    value = f"0081;{int(time()):x};Mail;".encode()
    if libc.setxattr(os.fsencode(path), b"com.apple.quarantine", value, len(value), 0, 1) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def _save_new_file(source: Path, folder: Path, name: str) -> Path:
    """Copy into a file that did not exist before. An existing file or symlink gets a numbered neighbour."""
    stem, extension = splitext(name)
    for number in range(1, 1000):
        path = folder / (name if number == 1 else f"{stem} ({number}){extension}")
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            continue
        try:
            with os.fdopen(descriptor, "wb") as target, source.open("rb") as content:
                _quarantine(path)
                copyfileobj(content, target)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return path
    raise OSError(f"Too many files are already named {name}")


class AppleMailBridge:
    def __init__(self, scripts_dir: Path | None = None, script_timeout: float | None = None) -> None:
        self.scripts_dir = scripts_dir
        self.script_timeout = script_timeout if script_timeout is not None else load_settings().script_timeout_seconds

    def _run_osascript(self, script_path: Path, args: list[str]) -> CompletedProcess[str]:
        try:
            return run(
                ["osascript", str(script_path), *args],
                capture_output=True,
                text=True,
                check=False,
                timeout=self.script_timeout,
            )
        except TimeoutExpired as exc:
            raise MailScriptTimeoutError(
                f"AppleScript '{script_path.name}' timed out after {self.script_timeout:g}s. "
                "Mail or System Events did not answer; if the request named a sender account, "
                "macOS may be waiting on an Automation or Accessibility consent prompt for this process."
            ) from exc
        except OSError as exc:
            raise MailBridgeError(f"Could not run 'osascript': {exc}. This server requires macOS with osascript available.") from exc

    def _run_script(self, script_name: str, args: list[str]) -> str:
        if self.scripts_dir is not None:
            script_path = self.scripts_dir / script_name
            if not script_path.exists():
                raise MailBridgeError(f"Script '{script_name}' was not found.")

            result = self._run_osascript(script_path, args)
        else:
            bundled_script = files("apple_mail_mcp").joinpath("applescripts").joinpath(script_name)
            with as_file(bundled_script) as script_path:
                result = self._run_osascript(script_path, args)
        if result.returncode != 0:
            message = result.stderr.strip() or result.stdout.strip() or f"AppleScript '{script_name}' failed."
            if message.endswith("NO_RECIPIENTS (-2700)"):
                raise MailBridgeError("The message has no recipients. Nothing was sent.", code="NO_RECIPIENTS")
            if message.endswith("RECIPIENT_MISMATCH (-2700)"):
                raise MailBridgeError(
                    "Mail's outgoing recipients did not match the validated recipient list. Nothing was sent.",
                    code="RECIPIENT_MISMATCH",
                )
            if message.endswith("SEND_NOT_CONFIRMED (-2700)"):
                raise MailBridgeError(
                    "Mail did not confirm the send. The message may still have gone out. "
                    "Check the Sent and Outbox mailboxes before trying again.",
                    code="SEND_NOT_CONFIRMED",
                )
            can_use_gui_sender_picker = script_name in {
                "compose_draft.applescript",
                "send_message.applescript",
                "reply_message.applescript",
                "forward_message.applescript",
            }
            failure = classify_apple_event_error(message, "Mail", other_target="System Events" if can_use_gui_sender_picker else None)
            # AppleScript's own Apple Event timeout stops the script without cancelling
            # Mail's operation, exactly like our subprocess timeout, so a send may
            # still complete. Report it the same way.
            if failure and failure.kind == "timeout":
                raise MailScriptTimeoutError(f"AppleScript '{script_name}' hit an Apple Event timeout: {message}", failure.suggestion)
            code = message.removesuffix(" (-2700)").rsplit(" ", 1)[-1]
            raise MailBridgeError(message, failure.suggestion if failure else _NEXT_STEPS.get(code))
        return result.stdout.rstrip("\n\r")

    def list_mailboxes(self, account: str | None = None) -> list[MailboxRecord]:
        raw = self._run_script("list_mailboxes.applescript", [account or ""])
        return [
            MailboxRecord(account=_restore_text(row[0]), name=_restore_text(row[1]))
            for row in _split_records(raw)
            if len(row) >= 2
        ]

    def search_messages(
        self,
        query: str,
        mailbox: str | None = None,
        unread_only: bool = False,
        limit: int | None = 10,
        account: str | None = None,
        *,
        sender: str | None = None,
        recipient: str | None = None,
        since: float | None = None,
        before: float | None = None,
        unread_first: bool = False,
    ) -> MessagePage:
        """Return the newest matches from every mailbox searched. Without a limit, any gap is an error.

        ``unread_first`` returns unread matches, with the newest one of every account as far as the
        limit allows, and then the newest read ones.
        """
        query = "" if query.strip() in {"*", "%"} else query
        if limit is None and not query.strip():
            raise MailBridgeError("Wildcard Mail search requires a positive limit.")
        try:
            raw = self._run_script(
                "search_messages.applescript",
                [
                    mailbox or "", account or "", "true" if limit is None else "false",
                    # The script stops itself early enough to hand back what it has.
                    str(max(1, int(self.script_timeout * 0.85))),
                    "true" if recipient else "false",
                ],
            )
        except MailBridgeError as exc:
            if account and "ACCOUNT_NOT_FOUND" in str(exc):
                raise MailBridgeError(
                    f"ACCOUNT_NOT_FOUND: No Mail account named '{account}'. Call mail_list_mailboxes to get valid account names.",
                    _FIND_NAMES,
                ) from exc
            raise

        def wanted(subject: str, sender_text: str, received_at: float | None, is_read: bool, recipients: list[str]) -> bool:
            if query and not (_contains(subject, query) or (limit is not None and _contains(sender_text, query))):
                return False
            if unread_only and is_read:
                return False
            if since is not None and (received_at is None or received_at < since):
                return False
            if before is not None and (received_at is None or received_at >= before):
                return False
            return (not sender or _contains(sender_text, sender)) and (not recipient or _contains("\n".join(recipients), recipient))

        found: dict[tuple[str, int], MessageSummary] = {}
        gaps: list[SearchGap] = []
        boxes = [json.loads(line) for line in raw.split("\n") if line]
        if mailbox == ALL_MAILBOXES:
            # Gmail lists a message under each label and in All Mail. Keep the inbox copy, or the one in the smallest mailbox.
            boxes.sort(key=lambda box: (box["mailbox"].upper() != "INBOX", len(box.get("ids", []))))
        for box in boxes:
            if "reason" in box:
                gaps.append(SearchGap(box["account"], box["mailbox"] or None, _gap_reason(box["reason"])))
                continue
            recipients = box["recipients"] or repeat([])
            for apple_id, subject, sender_text, date, date_text, is_read, addresses in zip(
                box["ids"], box["subjects"], box["senders"], box["utcDates"], box["dateTexts"].split("\n"), box["readFlags"], recipients, strict=False,
            ):
                received_at = _parse_date(date)
                if not wanted(subject or "", sender_text or "", received_at, is_read, addresses):
                    continue
                message = MessageSummary(
                    message_id=encode_message_id(box["account"], box["mailbox"], str(apple_id)),
                    subject=subject or "",
                    sender=sender_text or "",
                    date_received="" if received_at is None else date_text,
                    mailbox=box["mailbox"],
                    account=box["account"],
                    is_read=is_read,
                    # The preview is the subject. Reading a body during a search can hang.
                    preview=subject or "",
                )
                message.set_received_at(received_at)
                # Mail's id is unique across all of its mailboxes.
                found.setdefault((box["account"], apple_id), message)
        newest = sorted(found.values(), key=lambda item: item.received_at if item.received_at is not None else float("-inf"), reverse=True)
        chosen = newest[:limit]
        if unread_first:
            unread = [item for item in newest if not item.is_read]
            first = {item.account: item.message_id for item in reversed(unread)}
            kept = {item.message_id for item in sorted(unread, key=lambda item: first[item.account] != item.message_id)[:limit]}
            chosen = [*(item for item in unread if item.message_id in kept), *(item for item in newest if item.is_read)][:limit]
        page = MessagePage(chosen)
        page.has_more = len(newest) > len(page)
        page.gaps = tuple(_group_gaps(gaps) if mailbox == ALL_MAILBOXES else gaps)
        return page

    def get_message(self, message_id: str, body_offset: int | None = None) -> MessageRecord:
        """Read a message. With body_offset, body_text is one page from there; without it, the whole body."""
        account, mailbox, apple_id = decode_message_id(message_id)
        raw = self._run_script("get_message.applescript", [account, mailbox, apple_id])
        rows = _split_records(raw)
        if not rows:
            raise MailBridgeError(f"Message '{message_id}' was not found.", _FIND_MESSAGE)

        row = rows[0]
        if len(row) < 11:
            raise MailBridgeError("Message payload was incomplete.")

        account_name, mailbox_name, apple_id, subject, sender, to_raw, cc_raw, date_received, is_read, body_text, attachments_raw = row[:11]
        restored_body_text = _restore_text(body_text)
        body_page = restored_body_text if body_offset is None else restored_body_text[body_offset : body_offset + BODY_PAGE_CHARACTERS]
        next_offset = (body_offset or 0) + len(body_page)
        truncated = next_offset < len(restored_body_text)
        message = MessageRecord(
            message_id=encode_message_id(_restore_text(account_name), _restore_text(mailbox_name), apple_id),
            subject=_restore_text(subject),
            sender=_restore_text(sender),
            date_received=_restore_text(date_received),
            mailbox=_restore_text(mailbox_name),
            account=_restore_text(account_name),
            is_read=_parse_bool(is_read),
            preview=restored_body_text[:240],
            to=_split_list(to_raw),
            cc=_split_list(cc_raw),
            body_text=body_page,
            attachments=_attachment_records(attachments_raw, *(row[13:15] if len(row) > 14 else ("", ""))),
            body_unavailable=len(row) > 12 and _parse_bool(row[12]),
            body_truncated=truncated,
            body_next_offset=next_offset if truncated else None,
        )
        if len(row) > 11:
            tzset()  # The Mac may have changed time zone since this server started.
            message.set_received_at(_parse_date(row[11]))
        return message

    def save_attachments(self, message_id: str, names: list[str] | None, folder: Path) -> AttachmentSaveRecord:
        available = self.get_message(message_id).attachments
        unknown = [name for name in names or [] if name not in {item.name for item in available}]
        if unknown or not available:
            listed = ", ".join(repr(item.name) for item in available)
            raise InvalidInputError(
                f"This message has no attachment named {unknown[0]!r}" if unknown else "This message has no attachments",
                f"Pass names from this list: {listed}." if listed else "Call mail_get_message to check which message holds the file.",
            )
        wanted = {str(item.index): item.name for item in available if not names or item.name in names}
        result = AttachmentSaveRecord(message_id=message_id, folder=str(folder))
        account, mailbox, apple_id = decode_message_id(message_id)
        with TemporaryDirectory(prefix="apple-mail-mcp-", ignore_cleanup_errors=True) as staging:
            for index in wanted:
                Path(staging, index).mkdir()
            raw = self._run_script("save_attachments.applescript", [account, mailbox, apple_id, staging, *wanted])
            failures = {row[0]: _restore_text(row[1]) for row in _split_records(raw) if len(row) == 2}
            for index, name in wanted.items():
                reason = failures.get(index, "Mail did not report on it.")
                if not reason:
                    try:
                        path = _save_new_file(Path(staging, index, "attachment"), folder, safe_file_name(name))
                        result.saved.append(SavedAttachment(name=name, path=str(path), size_bytes=path.stat().st_size))
                        continue
                    except OSError as exc:
                        reason = exc.strerror or str(exc)
                result.failed.append(FailedAttachment(name=name, reason=reason))
        if not result.saved:
            raise MailBridgeError(
                "No attachment was saved. " + " ".join(f"{item.name}: {item.reason}" for item in result.failed),
                "Ask the user to open the message in Mail so its attachments download, then call mail_save_attachments again.",
                code="ATTACHMENT_SAVE_FAILED",
            )
        result.count = len(result.saved)
        return result

    def reply_recipients(self, message_id: str, reply_all: bool) -> tuple[list[str], list[str]]:
        account, mailbox, apple_id = decode_message_id(message_id)
        raw = self._run_script("reply_recipients.applescript", [account, mailbox, apple_id, str(reply_all).lower()])
        parts = raw.split(FIELD_SEPARATOR)
        if len(parts) != 3:
            raise MailBridgeError("Could not read the reply recipients.")
        address, to, cc = parts
        reply_to = [addr for _, addr in getaddresses([address]) if addr]
        if not reply_to:
            raise MailBridgeError("Could not determine the reply address.")
        return [*dict.fromkeys([*reply_to, *filter(None, to.split(LIST_SEPARATOR))])], [*filter(None, cc.split(LIST_SEPARATOR))]

    def compose_draft(
        self,
        to: list[str],
        cc: list[str] | None,
        bcc: list[str] | None,
        subject: str,
        body: str,
        attachments: list[str] | None,
        visible: bool,
        from_account: str | None = None,
    ) -> DraftRecord:
        normalized_to = validate_recipients(to, field_name="to")
        normalized_cc = validate_recipients(cc, field_name="cc")
        normalized_bcc = validate_recipients(bcc, field_name="bcc")
        normalized_from = validate_sender_account(from_account)
        try:
            raw = self._run_script(
                "compose_draft.applescript",
                [
                    LIST_SEPARATOR.join(normalized_to),
                    LIST_SEPARATOR.join(normalized_cc),
                    LIST_SEPARATOR.join(normalized_bcc),
                    subject,
                    body,
                    LIST_SEPARATOR.join(attachments or []),
                    "true" if visible else "false",
                    normalized_from or "",
                ],
            )
        except MailScriptTimeoutError as exc:
            exc.suggestion = DRAFT_TIMEOUT_SUGGESTION
            raise
        rows = _split_records(raw)
        if not rows or len(rows[0]) < 2:
            raise MailBridgeError("Draft payload was incomplete.")

        draft_id, visible_flag = rows[0][:2]
        resolved_from_account = _restore_text(rows[0][2]) if len(rows[0]) >= 3 and rows[0][2] else normalized_from
        return DraftRecord(
            draft_id=_restore_text(draft_id),
            subject=subject,
            to=normalized_to,
            cc=normalized_cc,
            bcc=normalized_bcc,
            visible=_parse_bool(visible_flag),
            from_account=resolved_from_account,
        )

    def send_message(
        self,
        to: list[str],
        cc: list[str] | None,
        bcc: list[str] | None,
        subject: str,
        body: str,
        attachments: list[str] | None,
        from_account: str | None = None,
    ) -> SendRecord:
        normalized_to = validate_recipients(to, field_name="to")
        normalized_cc = validate_recipients(cc, field_name="cc")
        normalized_bcc = validate_recipients(bcc, field_name="bcc")
        normalized_from = validate_sender_account(from_account)
        try:
            raw = self._run_script(
                "send_message.applescript",
                [
                    LIST_SEPARATOR.join(normalized_to),
                    LIST_SEPARATOR.join(normalized_cc),
                    LIST_SEPARATOR.join(normalized_bcc),
                    subject,
                    body,
                    LIST_SEPARATOR.join(attachments or []),
                    normalized_from or "",
                ],
            )
        except MailScriptTimeoutError as exc:
            raise _send_status_unknown(exc, "sent the message", normalized_from) from exc
        rows = _split_records(raw)
        if not rows or len(rows[0]) < 1:
            raise MailBridgeError("Send payload was incomplete.")
        sent_flag = rows[0][0]
        resolved_from_account = _restore_text(rows[0][2]) if len(rows[0]) >= 3 and rows[0][2] else normalized_from
        return SendRecord(
            subject=subject,
            to=normalized_to,
            cc=normalized_cc,
            bcc=normalized_bcc,
            sent=_parse_bool(sent_flag),
            from_account=resolved_from_account,
        )

    def reply_message(
        self,
        message_id: str,
        body: str,
        reply_all: bool = False,
        from_account: str | None = None,
        send: bool = True,
        visible: bool = True,
        approved_recipients: list[str] | None = None,
    ) -> ReplyRecord:
        account, mailbox, apple_id = decode_message_id(message_id)
        normalized_from = validate_sender_account(from_account)
        normalized_approved = (
            validate_recipients(approved_recipients, field_name="approved_recipients")
            if approved_recipients is not None
            else None
        )
        refuse_hidden_draft_from_drafts(message_id, "reply", send, visible)
        try:
            raw = self._run_script(
                "reply_message.applescript",
                [
                    account,
                    mailbox,
                    apple_id,
                    body,
                    "true" if reply_all else "false",
                    normalized_from or "",
                    "true" if send else "false",
                    "true" if visible else "false",
                    # Present only after a confirmation, so every other reply runs as before.
                    *([LIST_SEPARATOR.join(normalized_approved)] if normalized_approved else []),
                ],
            )
        except MailScriptTimeoutError as exc:
            if not send:
                exc.suggestion = DRAFT_TIMEOUT_SUGGESTION
                raise
            raise _send_status_unknown(exc, "sent the reply", normalized_from or account) from exc
        except MailBridgeError as exc:
            if "REPLY_RECIPIENTS_NOT_APPROVED" not in str(exc):
                raise
            raise MailBridgeError(
                "Mail addressed the reply to someone the confirmation did not show. Nothing was sent.",
                "The unsent reply is open in Mail. Check who it goes to there, then send or discard it yourself.",
            ) from exc
        rows = _split_records(raw)
        if not rows or len(rows[0]) < 3:
            raise MailBridgeError("Reply payload was incomplete.")
        sent_flag, subject, reply_all_flag = rows[0][:3]
        resolved_from_account = _restore_text(rows[0][3]) if len(rows[0]) >= 4 and rows[0][3] else normalized_from
        sent = _parse_bool(sent_flag)
        return ReplyRecord(
            sent=sent,
            draft=not sent,
            subject=_restore_text(subject),
            reply_all=_parse_bool(reply_all_flag),
            from_account=resolved_from_account,
            visible=None if sent else _draft_visible(rows[0], 4),
        )

    def forward_message(
        self,
        message_id: str,
        to: list[str],
        body: str = "",
        from_account: str | None = None,
        send: bool = True,
        visible: bool = True,
    ) -> ForwardRecord:
        account, mailbox, apple_id = decode_message_id(message_id)
        normalized_to = validate_recipients(to, field_name="to")
        normalized_from = validate_sender_account(from_account)
        refuse_hidden_draft_from_drafts(message_id, "forward", send, visible)
        try:
            with TemporaryDirectory(prefix="apple-mail-mcp-") as attachment_dir:
                raw = self._run_script(
                    "forward_message.applescript",
                    [
                        account,
                        mailbox,
                        apple_id,
                        LIST_SEPARATOR.join(normalized_to),
                        body,
                        normalized_from or "",
                        "true" if send else "false",
                        attachment_dir,
                        "true" if visible else "false",
                    ],
                )
        except MailScriptTimeoutError as exc:
            if not send:
                exc.suggestion = DRAFT_TIMEOUT_SUGGESTION
                raise
            raise _send_status_unknown(exc, "sent the forward", normalized_from or account) from exc
        rows = _split_records(raw)
        if not rows or len(rows[0]) < 2:
            raise MailBridgeError("Forward payload was incomplete.")
        sent_flag, subject = rows[0][:2]
        resolved_from_account = _restore_text(rows[0][2]) if len(rows[0]) >= 3 and rows[0][2] else normalized_from
        sent = _parse_bool(sent_flag)
        return ForwardRecord(
            sent=sent,
            draft=not sent,
            subject=_restore_text(subject),
            to=normalized_to,
            from_account=resolved_from_account,
            visible=None if sent else _draft_visible(rows[0], 3),
        )

    def mark_message(self, message_id: str, is_read: bool | None = None, is_flagged: bool | None = None) -> MarkRecord:
        account, mailbox, apple_id = decode_message_id(message_id)
        raw = self._run_script(
            "mark_message.applescript",
            [account, mailbox, apple_id, *("" if value is None else str(value).lower() for value in (is_read, is_flagged))],
        )
        rows = _split_records(raw)
        if not rows or len(rows[0]) < 2:
            raise MailBridgeError("Mark payload was incomplete.")
        return MarkRecord(message_id=message_id, is_read=_parse_bool(rows[0][0]), is_flagged=_parse_bool(rows[0][1]))

    def move_message(
        self,
        message_id: str,
        target_mailbox: str,
        target_account: str | None = None,
    ) -> MoveRecord:
        account, mailbox, apple_id = decode_message_id(message_id)
        raw = self._run_script(
            "move_message.applescript",
            [account, mailbox, apple_id, target_mailbox, target_account or ""],
        )
        rows = _split_records(raw)
        if not rows or len(rows[0]) < 2:
            raise MailBridgeError("Move payload was incomplete.")
        moved_flag, dest_mailbox = rows[0][:2]
        return MoveRecord(
            message_id=message_id,
            moved=_parse_bool(moved_flag),
            target_mailbox=dest_mailbox,
        )

    def delete_message(self, message_id: str) -> DeleteRecord:
        account, mailbox, apple_id = decode_message_id(message_id)
        raw = self._run_script(
            "delete_message.applescript",
            [account, mailbox, apple_id],
        )
        rows = _split_records(raw)
        if not rows or len(rows[0]) < 1:
            raise MailBridgeError("Delete payload was incomplete.")
        return DeleteRecord(message_id=message_id, deleted=_parse_bool(rows[0][0]))
