from __future__ import annotations

import json
import logging
from datetime import datetime
from email.utils import getaddresses
from hashlib import file_digest
from pathlib import Path
from typing import Annotated, Any, Literal
from unicodedata import category, normalize

from mcp.server.mcpserver import Context
from mcp.types import Annotations, InputRequiredResult, PromptMessage, ToolAnnotations
from pydantic import Field

from apple_mail_mcp.config import ATTACHMENT_ROOT_ENV_VAR, CONFIRMATION_ENV_VAR, VISIBLE_DRAFTS_ENV_VAR, Settings, load_settings
from apple_mail_mcp.mail_bridge import (
    AppleMailBridge,
    InvalidInputError,
    MailBridgeError,
    MailDraftsSourceError,
    MailSendStatusUnknownError,
    refuse_hidden_draft_from_drafts,
    validate_recipients,
    validate_sender_account,
)
from apple_mail_mcp.models import (
    AttachmentSaveRecord,
    DeleteRecord,
    DraftRecord,
    ErrorResponse,
    ForwardRecord,
    HealthResponse,
    MailboxListResponse,
    MarkRecord,
    MessagePage,
    MessageRecord,
    MessageSearchResponse,
    MessageSummary,
    MoveRecord,
    ReplyRecord,
    SafetyProfile,
    SendRecord,
    ThreadMutationRecord,
    ThreadRecord,
    error_response,
    normalized_thread_subject,
)
from apple_mail_mcp.permissions import SAFETY_ENV_VAR, SafetyPolicyError, ensure_tool_allowed
from apple_mcp_common.confirmation import (
    ConfirmationError,
    confirmation_required,
    message_question,
    require_approval,
    send_question,
)
from apple_mcp_common.discovery import install_search_first_discovery
from apple_mcp_common.runtime import notify_resources_changed, python_log_level, require_loopback_host
from apple_mcp_common.safety import how_to_set, safety_block_suggestion, safety_mode_warning, untrusted_content_note
from apple_mcp_common.server import AppleMCPServer

LOGGER = logging.getLogger("apple_mail_mcp")
SERVER_INSTRUCTIONS = (
    "Use this server for Apple Mail on macOS. "
    "Search here when the user wants to inspect mailboxes, search messages, read a specific message, create drafts, or send email. "
    "Prefer list and read tools before drafting or sending."
    + " "
    + untrusted_content_note("Email subjects, bodies and attachment names")
)


_ATTACHMENT_ROOT_TITLE = "Mail attachment folder"
_MESSAGE_ID = "Message ID exactly as returned by mail_search_messages, mail_get_thread or mail_get_message; it encodes the account, mailbox and message."
_ACCOUNT_FILTER = "Mail account name as returned by mail_list_mailboxes. Omit to cover all accounts."
_FROM_ACCOUNT = "Sender: an account email address or account name from mail_list_mailboxes. Omit to use Mail's default account."
_RECIPIENTS = "Recipient email addresses, one per item."
_ATTACHMENTS = (
    "Absolute paths of files to attach. Each must be a regular file under the configured "
    "APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT; attachments are rejected when no root is configured."
)
_THREAD_LIMIT = "Maximum number of thread messages to consider (1 or more); the thread is matched by normalized subject in the anchor message's mailbox."
_REPLY_ALL = "True to reply to the sender and all other recipients; false (default) replies to the sender only."
_PROMPT_NAME = "Prompt name as returned by mail_list_prompts."
_PROMPT_ARGUMENTS = "Optional prompt arguments as a JSON object string, for example '{\"topic\": \"invoices\"}'."


_DATE_HELP = 'Pass dates like "2026-01-31", "2026-01-31T14:30" or "2026-01-31T14:30:00Z", with since earlier than before.'


def configure_logging(settings: Settings) -> None:
    logging.basicConfig(level=python_log_level(settings.log_level))


def _resource_json(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, default=str)


def _coerce_int_arg(name: str, value: int | str, *, minimum: int | None = None) -> int:
    try:
        normalized = int(str(value).strip()) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise InvalidInputError(f"{name} must be an integer", f"Pass {name} as a whole number, such as 25.") from exc
    if minimum is not None and normalized < minimum:
        comparator = "greater than zero" if minimum == 1 else f"at least {minimum}"
        raise InvalidInputError(f"{name} must be {comparator}", f"Pass {name} as a whole number, such as 25.")
    return normalized


def _parse_date(name: str, value: str | None) -> float | None:
    """Read a date as Calendar does: ISO 8601, in the Mac's time zone when it has no offset."""
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.strip()).timestamp()
    except (ValueError, OverflowError, OSError) as exc:
        raise InvalidInputError(f"{name} is not an ISO 8601 date: {value!r}", _DATE_HELP) from exc


def health_tool(settings: Settings) -> HealthResponse:
    return HealthResponse(
        ok=True,
        server_name=settings.server_name,
        version=settings.version,
        safety_profile=settings.safety_profile.value,
        transport=settings.transport,
        visible_drafts=settings.visible_drafts,
        capabilities=[
            "list_mailboxes",
            "search_messages",
            "get_message",
            "save_attachments",
            "get_thread",
            "compose_draft",
            "send_message",
            "reply_message",
            "forward_message",
            "mark_message",
            "move_message",
            "delete_message",
            "reply_latest_in_thread",
            "archive_thread",
            "resources",
            "prompts",
        ],
        supports=["stdio", "streamable-http"],
        safety_mode_warning=safety_mode_warning(SAFETY_ENV_VAR, settings.safety_profile.value),
    )


def mailboxes_resource_tool(bridge: AppleMailBridge) -> str:
    mailboxes = bridge.list_mailboxes()
    return _resource_json({"mailboxes": [item.to_dict() for item in mailboxes], "count": len(mailboxes)})


def mail_inbox_triage_prompt_text() -> str:
    return (
        "Review Apple Mail for the most relevant messages, summarize the inbox state, "
        "and suggest next actions. Start with mailbox discovery and focused message search."
    )


def mail_draft_reply_prompt_text() -> str:
    return (
        "Use Apple Mail to find the relevant message, extract the important context, "
        "and draft a clear reply. Read the original message before composing a draft."
    )


def mail_health(settings: Settings | None = None) -> HealthResponse:
    return health_tool(settings or load_settings())


def mail_permission_guide() -> dict[str, object]:
    return {
        "ok": True,
        "domain": "mail",
        "can_prompt_in_app": True,
        "requires_manual_system_settings": False,
        "steps": [
            "Call a Mail tool from this MCP server.",
            "Approve the macOS Automation prompt for Mail if it appears.",
            "If access was denied before, re-enable it in System Settings > Privacy & Security > Automation.",
        ],
    }


async def mail_recheck_permissions(ctx: Context) -> HealthResponse:
    await ctx.report_progress(25, 100, "Rechecking Mail access")
    response = mail_health()
    await notify_resources_changed(ctx)
    await ctx.report_progress(100, 100, "Done")
    return response


def mail_list_mailboxes_tool(bridge: AppleMailBridge, account: str | None = None) -> MailboxListResponse:
    mailboxes = bridge.list_mailboxes(account=account)
    return MailboxListResponse(mailboxes=mailboxes, count=len(mailboxes))


def mail_search_messages_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    query: str,
    mailbox: str | None = None,
    unread_only: bool = False,
    limit: int = 10,
    account: str | None = None,
    sender: str | None = None,
    recipient: str | None = None,
    since: str | None = None,
    before: str | None = None,
) -> MessageSearchResponse:
    bounded_limit = max(1, min(limit or settings.default_search_limit, 100))
    earliest, latest = _parse_date("since", since), _parse_date("before", before)
    if earliest is not None and latest is not None and earliest >= latest:
        raise InvalidInputError("since must be earlier than before", _DATE_HELP)
    page = bridge.search_messages(
        query=query,
        mailbox=mailbox,
        unread_only=unread_only,
        limit=bounded_limit,
        account=account or None,
        sender=sender or None,
        recipient=recipient or None,
        since=earliest,
        before=latest,
    )
    return MessageSearchResponse(results=page, count=len(page), has_more=page.has_more, partial=bool(page.gaps), not_searched=list(page.gaps))


def mail_get_message_tool(bridge: AppleMailBridge, message_id: str, body_offset: int = 0) -> MessageRecord:
    return bridge.get_message(message_id, body_offset=body_offset)


def _attachment_root_help() -> str:
    return f"Ask the user to choose an existing folder. To set it, {how_to_set(ATTACHMENT_ROOT_ENV_VAR, '<folder path>', _ATTACHMENT_ROOT_TITLE)}."


def _resolve_attachment_root(allowed_root: Path | None) -> Path:
    if allowed_root is None:
        raise InvalidInputError("Attachments are disabled; configure APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT to enable them", _attachment_root_help())

    try:
        resolved_root = allowed_root.resolve(strict=True)
    except OSError as exc:
        raise InvalidInputError("The configured attachment root does not exist or cannot be accessed", _attachment_root_help()) from exc
    if not resolved_root.is_dir():
        raise InvalidInputError("The configured attachment root must be a directory", _attachment_root_help())
    return resolved_root


def _validate_attachments(attachments: list[str] | None, allowed_root: Path | None) -> list[str] | None:
    if not attachments:
        return attachments
    resolved_root = _resolve_attachment_root(allowed_root)
    validated: list[str] = []
    for attachment in attachments:
        if "\x1d" in attachment or "\x00" in attachment:
            raise InvalidInputError("Attachment paths must not contain control separators", "Rename the file, then pass its new path.")
        try:
            resolved_attachment = Path(attachment).expanduser().resolve(strict=True)
            resolved_attachment.relative_to(resolved_root)
        except (OSError, ValueError) as exc:
            raise InvalidInputError(f"Attachment is not a file beneath the allowed attachment root: {attachment}", f"Pass the absolute path of a file inside {resolved_root}.") from exc
        if not resolved_attachment.is_file():
            raise InvalidInputError(f"Attachment is not a regular file: {attachment}", f"Pass the absolute path of a file inside {resolved_root}.")
        if "\x1d" in str(resolved_attachment) or "\x00" in str(resolved_attachment):
            raise InvalidInputError("Attachment paths must not contain control separators", "Rename the file, then pass its new path.")
        validated.append(str(resolved_attachment))
    return validated


def mail_save_attachments_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    message_id: str,
    names: list[str] | None = None,
    folder: str | None = None,
) -> AttachmentSaveRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_save_attachments")
    root = _resolve_attachment_root(settings.allowed_attachment_root)
    if root == root.parent:
        raise InvalidInputError("Attachments cannot be saved while the attachment root is '/'", _attachment_root_help())
    destination = root
    if folder:
        try:
            requested = Path(folder).expanduser()
            destination = requested.resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as exc:
            raise InvalidInputError(f"The folder does not exist: {folder}", f"Pass an existing folder inside {root}, or omit folder.") from exc
        if not requested.is_absolute() or not destination.is_dir() or not destination.is_relative_to(root):
            raise InvalidInputError(f"Not a folder inside the allowed attachment folder: {folder}", f"Pass the absolute path of a folder inside {root}, or omit folder.")
    result = bridge.save_attachments(message_id, names, destination)
    LOGGER.info("mail_save_attachments ok saved=%s failed=%s", len(result.saved), len(result.failed))
    return result


def _attachment_details(paths: list[str]) -> list[dict[str, Any]]:
    """What an approval covers for each file: a swapped file with the same name must not go out."""
    details: list[dict[str, Any]] = []
    for path in paths:
        try:
            with open(path, "rb") as file:
                digest = file_digest(file, "sha256").hexdigest()
                details.append({"path": path, "size": file.tell(), "sha256": digest})
        except OSError as exc:
            raise InvalidInputError(f"Attachment could not be read: {path}", "Check that the file still exists and can be read.") from exc
    return details


def mail_compose_draft_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    to: list[str],
    cc: list[str] | None,
    bcc: list[str] | None,
    subject: str,
    body: str,
    attachments: list[str] | None,
    from_account: str | None = None,
) -> DraftRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_compose_draft")
    normalized_to = validate_recipients(to, field_name="to")
    normalized_cc = validate_recipients(cc, field_name="cc") if cc is not None else None
    normalized_bcc = validate_recipients(bcc, field_name="bcc") if bcc is not None else None
    normalized_from = validate_sender_account(from_account)
    attachments = _validate_attachments(attachments, settings.allowed_attachment_root)
    draft = bridge.compose_draft(
        to=normalized_to,
        cc=normalized_cc,
        bcc=normalized_bcc,
        subject=subject,
        body=body,
        attachments=attachments,
        visible=settings.visible_drafts,
        from_account=normalized_from,
    )
    LOGGER.info("mail_compose_draft ok recipients=%s", len(normalized_to))
    return draft


def mail_send_message_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    to: list[str],
    cc: list[str] | None,
    bcc: list[str] | None,
    subject: str,
    body: str,
    attachments: list[str] | None,
    from_account: str | None = None,
) -> SendRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_send_message")
    normalized_to = validate_recipients(to, field_name="to")
    normalized_cc = validate_recipients(cc, field_name="cc") if cc is not None else None
    normalized_bcc = validate_recipients(bcc, field_name="bcc") if bcc is not None else None
    normalized_from = validate_sender_account(from_account)
    confirm = confirmation_required(CONFIRMATION_ENV_VAR, settings.confirm_actions)
    attachments = _validate_attachments(attachments, settings.allowed_attachment_root)
    if confirm:
        files = _attachment_details(attachments or [])
        root = _resolve_attachment_root(settings.allowed_attachment_root) if files else Path()
        question = send_question(
            "Send this email?", normalized_to, cc=normalized_cc or [], bcc=normalized_bcc or [], subject=subject, body=body,
            from_account=normalized_from, attachments=[str(Path(item["path"]).relative_to(root)) for item in files],
        )
        require_approval(
            question, "mail_send_message", to=normalized_to, cc=normalized_cc, bcc=normalized_bcc, subject=subject, body=body,
            from_account=normalized_from, attachments=files,
        )
        # Mail opens the path again itself, so check as late as possible.
        if _attachment_details(attachments or []) != files:
            raise ConfirmationError(
                "CONFIRMATION_CHANGED", "An attachment changed after it was approved. Nothing was sent.",
                "Check the file, then call mail_send_message again to ask for a new confirmation.",
            )
    result = bridge.send_message(
        to=normalized_to,
        cc=normalized_cc,
        bcc=normalized_bcc,
        subject=subject,
        body=body,
        attachments=attachments,
        from_account=normalized_from,
    )
    LOGGER.info("mail_send_message ok recipients=%s", len(normalized_to))
    return result


def _draft_review_hint(visible: bool | None) -> str:
    # Follows what Mail reported, not the setting: a draft Mail could not
    # save or hide is still open on screen.
    if visible is False:
        return f"No window was left open, because {VISIBLE_DRAFTS_ENV_VAR} is off. Ask the user to open it from the Drafts mailbox in Mail to review and send it."
    return "Ask the user to review and send it in Mail."


def mail_reply_message_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    message_id: str,
    body: str,
    reply_all: bool = False,
    from_account: str | None = None,
) -> ReplyRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_reply_message")
    normalized_from = validate_sender_account(from_account)
    send = settings.safety_profile == SafetyProfile.FULL_ACCESS
    approved: dict[str, list[str]] = {}
    if send and confirmation_required(CONFIRMATION_ENV_VAR, settings.confirm_actions):
        original = bridge.get_message(message_id)
        to, cc = bridge.reply_recipients(message_id, reply_all)
        question = send_question(
            "Reply to all on this email?" if reply_all else "Reply to this email?",
            to, cc=cc, subject=original.subject, body=body, from_account=normalized_from,
        )
        require_approval(
            question, "mail_reply_message", message=_approved_message(original), to=to, cc=cc,
            body=body, reply_all=reply_all, from_account=normalized_from,
        )
        # Mail picks the reply's recipients itself, so the script refuses to send to anyone not shown here.
        approved = {"approved_recipients": [*to, *cc]}
    result = bridge.reply_message(
        message_id=message_id,
        body=body,
        reply_all=reply_all,
        from_account=normalized_from,
        send=send,
        visible=settings.visible_drafts,
        **approved,
    )
    if not result.sent:
        result.note = (
            f"Reply saved as a draft in Mail and NOT sent, because {SAFETY_ENV_VAR} is "
            f"'{settings.safety_profile.value}'. {_draft_review_hint(result.visible)} "
            f"To send replies directly, {how_to_set(SAFETY_ENV_VAR, SafetyProfile.FULL_ACCESS.value)}."
        )
    LOGGER.info("mail_reply_message ok reply_all=%s sent=%s", reply_all, result.sent)
    return result


def mail_forward_message_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    message_id: str,
    to: list[str],
    body: str = "",
    from_account: str | None = None,
) -> ForwardRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_forward_message")
    normalized_to = validate_recipients(to, field_name="to")
    normalized_from = validate_sender_account(from_account)
    send = settings.safety_profile == SafetyProfile.FULL_ACCESS
    if send and confirmation_required(CONFIRMATION_ENV_VAR, settings.confirm_actions):
        original = bridge.get_message(message_id)
        question = send_question(
            "Forward this email?", normalized_to, subject=original.subject, body=body or original.body_text,
            from_account=normalized_from, attachments=[item.name for item in original.attachments],
        )
        require_approval(question, "mail_forward_message", message=_approved_message(original), to=normalized_to, body=body, from_account=normalized_from)
    result = bridge.forward_message(
        message_id=message_id,
        to=normalized_to,
        body=body,
        from_account=normalized_from,
        send=send,
        visible=settings.visible_drafts,
    )
    if not result.sent:
        result.note = (
            f"Forward saved as a draft in Mail and NOT sent, because {SAFETY_ENV_VAR} is "
            f"'{settings.safety_profile.value}'. {_draft_review_hint(result.visible)} "
            f"To send forwards directly, {how_to_set(SAFETY_ENV_VAR, SafetyProfile.FULL_ACCESS.value)}."
        )
    LOGGER.info("mail_forward_message ok recipients=%s sent=%s", len(normalized_to), result.sent)
    return result


def mail_mark_message_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    message_id: str,
    is_read: bool | None = None,
    is_flagged: bool | None = None,
) -> MarkRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_mark_message")
    if is_read is None and is_flagged is None:
        raise InvalidInputError("Nothing to change", "Pass is_read, is_flagged or both.")
    result = bridge.mark_message(message_id=message_id, is_read=is_read, is_flagged=is_flagged)
    LOGGER.info("mail_mark_message ok is_read=%s is_flagged=%s", is_read, is_flagged)
    return result


# Letters and punctuation that AppleScript skips when it compares text, or that show as blank.
_IGNORED_IN_NAMES = frozenset("\u0640\u07fa\u115f\u1160\u180a\u1cd3\ufe73")


def _mailbox_role_name(mailbox: str) -> str:
    """The last part of a mailbox name, reduced to what Mail and the user would read it as."""
    text = "".join(char for char in normalize("NFKC", mailbox) if category(char)[0] not in "CM" and char not in _IGNORED_IN_NAMES)
    return text.strip("/ ").rsplit("/", 1)[-1].strip().casefold()


def _ensure_not_outbox(settings: Settings, target_mailbox: str) -> None:
    """Refuse a move into Outbox in a mode that sends no mail.

    Outbox is where Mail holds messages waiting to go out, so a draft moved
    there may be sent. Whether Mail does send it has not been tested against
    the app, and the mailbox is matched by its English name only.
    """
    if settings.safety_profile == SafetyProfile.FULL_ACCESS or _mailbox_role_name(target_mailbox) != "outbox":
        return
    raise SafetyPolicyError(
        f"Moving a message into Outbox is blocked because {SAFETY_ENV_VAR} is '{settings.safety_profile.value}': "
        "Mail may send what is placed there, and this mode sends no mail.",
        safety_block_suggestion(SAFETY_ENV_VAR, SafetyProfile.FULL_ACCESS.value, settings.safety_profile.value),
    )


def _approved_message(message: MessageRecord) -> dict[str, Any]:
    """What an approval covers. Opening the email to check it marks it read, which must not void the approval."""
    return {key: value for key, value in message.to_dict().items() if key not in {"is_read", "preview"}}


def _move_needs_approval(settings: Settings, target_mailbox: str) -> bool:
    """A move into Trash deletes and a move into Outbox may send, so both ask like a delete.

    The mailbox is matched by these English names only, as in `_ensure_not_outbox`.
    """
    if _mailbox_role_name(target_mailbox) not in {"trash", "bin", "deleted messages", "deleted items", "outbox"}:
        return False
    return confirmation_required(CONFIRMATION_ENV_VAR, settings.confirm_actions)


def mail_move_message_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    message_id: str,
    target_mailbox: str,
    target_account: str | None = None,
    *,
    confirm: bool = True,
) -> MoveRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_move_message")
    _ensure_not_outbox(settings, target_mailbox)
    if confirm and _move_needs_approval(settings, target_mailbox):
        message = bridge.get_message(message_id)
        require_approval(
            message_question(f"Move this email to {target_mailbox.strip()}?", message.subject, message.sender),
            "mail_move_message", message=_approved_message(message), target_mailbox=target_mailbox, target_account=target_account,
        )
    result = bridge.move_message(
        message_id=message_id,
        target_mailbox=target_mailbox,
        target_account=target_account,
    )
    LOGGER.info("mail_move_message ok")
    return result


def mail_delete_message_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    message_id: str,
) -> DeleteRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_delete_message")
    if confirmation_required(CONFIRMATION_ENV_VAR, settings.confirm_actions):
        message = bridge.get_message(message_id)
        require_approval(
            message_question("Delete this email?", message.subject, message.sender),
            "mail_delete_message", message=_approved_message(message),
        )
    result = bridge.delete_message(message_id=message_id)
    LOGGER.info("mail_delete_message ok")
    return result


def _addresses(*values: str) -> set[str]:
    return {address.lower() for _, address in getaddresses(list(values)) if "@" in address}


def _find_thread_messages(
    bridge: AppleMailBridge,
    message_id: str,
    search_limit: int | None,
) -> tuple[MessageRecord, str, list[MessageSummary]]:
    anchor = bridge.get_message(message_id)
    normalized_subject = normalized_thread_subject(anchor.subject)
    # A missing subject does not establish a thread. Sender-only matching
    # would let archive/reply operate on unrelated messages from that sender.
    candidates = MessagePage()
    if normalized_subject:
        candidates = bridge.search_messages(
            query=normalized_subject,
            mailbox=anchor.mailbox,
            unread_only=False,
            limit=search_limit,
            # Mailbox names repeat across accounts ("Inbox"); without this a
            # same-subject message in another account could join the thread,
            # and archive/reply-latest would act on it.
            account=anchor.account or None,
        )
        if candidates.gaps:
            raise MailBridgeError("The thread could not be read in full, so nothing was done.", candidates.gaps[0].reason)
    matched: list[MessageSummary] = []
    seen: set[str] = set()
    for candidate in [*candidates, anchor]:
        if candidate.message_id != anchor.message_id:
            if anchor.account and candidate.account != anchor.account:
                continue
            if anchor.mailbox and candidate.mailbox != anchor.mailbox:
                continue
        candidate_subject = normalized_thread_subject(candidate.subject)
        if normalized_subject and candidate_subject.lower() != normalized_subject.lower():
            continue
        if candidate.message_id in seen:
            continue
        seen.add(candidate.message_id)
        matched.append(candidate)
    matched.sort(key=lambda item: item.received_at if item.received_at is not None else float("inf"))
    return anchor, normalized_subject, matched


def mail_get_thread_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    message_id: str,
    limit: int = 25,
) -> ThreadRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_get_thread")
    anchor, normalized_subject, matched = _find_thread_messages(bridge, message_id, search_limit=max(25, min(limit * 4, 100)))
    page = matched[:limit]
    return ThreadRecord(
        message_id=anchor.message_id,
        normalized_subject=normalized_subject,
        anchor_subject=anchor.subject,
        mailbox=anchor.mailbox,
        account=anchor.account,
        messages=page,
        count=len(page),
    )


def mail_reply_latest_in_thread_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    message_id: str,
    body: str,
    reply_all: bool = False,
    from_account: str | None = None,
    limit: int = 25,
) -> ReplyRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_reply_latest_in_thread")
    sends = settings.safety_profile == SafetyProfile.FULL_ACCESS
    # The thread is looked up in the anchor's own mailbox, so an anchor in
    # Drafts means a reply to a message in Drafts. Refuse the hidden one here,
    # before the lookup reaches Mail (issue #110).
    refuse_hidden_draft_from_drafts(
        message_id,
        "reply",
        send=sends,
        visible=settings.visible_drafts,
    )
    anchor, _, matched = _find_thread_messages(bridge, message_id, search_limit=None)
    latest = matched[-1]
    if len(matched) > 1 and latest.received_at is None:
        error = MailBridgeError("A thread message has no received timestamp, so the newest message could not be determined. Nothing was drafted or sent.")
        error.suggestion = "Read the thread with mail_get_thread, then reply to the message you want with mail_reply_message."
        raise error
    if len(matched) > 1 and matched[-1].received_at == matched[-2].received_at:
        error = MailBridgeError("Multiple thread messages share the newest received timestamp, so the latest message could not be determined uniquely. Nothing was drafted or sent.")
        error.suggestion = "Read the thread with mail_get_thread, then reply to the message you want with mail_reply_message."
        raise error
    if sends and latest.message_id != anchor.message_id and not _addresses(latest.sender) & _addresses(anchor.sender, *anchor.to, *anchor.cc):
        stranger = next(iter(_addresses(latest.sender)), "an unreadable address")
        error = MailBridgeError(f"The newest message with this subject is from {stranger}, which is not on the message you gave. Nothing was sent.")
        error.suggestion = "Check that message with mail_get_thread, then reply to the message you want with mail_reply_message."
        raise error
    return mail_reply_message_tool(
        bridge,
        settings,
        message_id=latest.message_id,
        body=body,
        reply_all=reply_all,
        from_account=from_account,
    )


def mail_archive_thread_tool(
    bridge: AppleMailBridge,
    settings: Settings,
    message_id: str,
    archive_mailbox: str = "Archive",
    archive_account: str | None = None,
    limit: int = 25,
) -> ThreadMutationRecord:
    ensure_tool_allowed(settings.safety_profile, "mail_archive_thread")
    _ensure_not_outbox(settings, archive_mailbox)
    anchor, normalized_subject, matched = _find_thread_messages(bridge, message_id, search_limit=max(25, min(limit * 4, 100)))
    page = matched[:limit]
    anchor_participants = _addresses(anchor.sender, *anchor.to, *anchor.cc)
    for item in page:
        if item.message_id != anchor.message_id and not (_addresses(item.sender) & anchor_participants):
            stranger = next(iter(_addresses(item.sender)), "an unreadable address")
            error = MailBridgeError(
                f"A message with this subject is from {stranger}, which is not on the anchor message. Nothing was moved."
            )
            error.suggestion = "Inspect the thread with mail_get_thread, then move the exact messages you want with mail_move_message."
            raise error
    if page and _move_needs_approval(settings, archive_mailbox):
        require_approval(
            message_question(
                f"Move {len(page)} emails with this subject to {archive_mailbox.strip()}?",
                normalized_subject, ", ".join(dict.fromkeys(item.sender for item in page)),
            ),
            "mail_archive_thread", messages=[item.message_id for item in page],
            archive_mailbox=archive_mailbox, archive_account=archive_account,
        )
    affected: list[str] = []
    for item in page:
        result = mail_move_message_tool(
            bridge,
            settings,
            message_id=item.message_id,
            target_mailbox=archive_mailbox,
            target_account=archive_account,
            confirm=False,
        )
        if result.moved:
            affected.append(result.message_id)
    return ThreadMutationRecord(
        anchor_message_id=message_id,
        normalized_subject=normalized_subject,
        affected_message_ids=affected,
        count=len(affected),
    )


def _invalid_input(exc: ValueError) -> ErrorResponse:
    suggestion = exc.suggestion if isinstance(exc, InvalidInputError) else "Correct the arguments, then call the tool again."
    return error_response("INVALID_INPUT", str(exc), suggestion)


def mail_list_mailboxes(
    account: str | None = None,
    *,
    bridge: AppleMailBridge | None = None,
) -> MailboxListResponse | ErrorResponse:
    try:
        return mail_list_mailboxes_tool(bridge or AppleMailBridge(), account=account)
    except MailBridgeError as exc:
        return error_response("MAILBOX_LIST_FAILED", str(exc), exc.suggestion)


def mail_search_messages(
    query: str,
    mailbox: str | None = None,
    unread_only: bool = False,
    limit: int | str = 10,
    account: str | None = None,
    sender: str | None = None,
    recipient: str | None = None,
    since: str | None = None,
    before: str | None = None,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> MessageSearchResponse | ErrorResponse:
    try:
        limit_value = _coerce_int_arg("limit", limit, minimum=1)
        return mail_search_messages_tool(
            bridge or AppleMailBridge(),
            settings or load_settings(),
            query=query,
            mailbox=mailbox,
            unread_only=unread_only,
            limit=limit_value,
            account=account,
            sender=sender,
            recipient=recipient,
            since=since,
            before=before,
        )
    except ValueError as exc:
        return _invalid_input(exc)
    except MailBridgeError as exc:
        return error_response("MESSAGE_SEARCH_FAILED", str(exc), exc.suggestion)


def mail_get_message(
    message_id: str,
    body_offset: int | str = 0,
    *,
    bridge: AppleMailBridge | None = None,
) -> MessageRecord | ErrorResponse:
    try:
        offset = _coerce_int_arg("body_offset", body_offset, minimum=0)
        return mail_get_message_tool(bridge or AppleMailBridge(), message_id=message_id, body_offset=offset)
    except ValueError as exc:
        return _invalid_input(exc)
    except MailBridgeError as exc:
        return error_response("MESSAGE_LOOKUP_FAILED", str(exc), exc.suggestion)


def mail_save_attachments(
    message_id: str,
    names: list[str] | None = None,
    folder: str | None = None,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> AttachmentSaveRecord | ErrorResponse:
    try:
        return mail_save_attachments_tool(bridge or AppleMailBridge(), settings or load_settings(), message_id, names, folder)
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except ValueError as exc:
        return _invalid_input(exc)
    except MailBridgeError as exc:
        return error_response(exc.code or "ATTACHMENT_SAVE_FAILED", str(exc), exc.suggestion)


def mail_compose_draft(
    to: list[str],
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    subject: str = "",
    body: str = "",
    attachments: list[str] | None = None,
    from_account: str | None = None,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> DraftRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        return mail_compose_draft_tool(
            bridge or AppleMailBridge(),
            active_settings,
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            body=body,
            attachments=attachments,
            from_account=from_account,
        )
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except ValueError as exc:
        return _invalid_input(exc)
    except MailBridgeError as exc:
        return error_response("DRAFT_CREATE_FAILED", str(exc), exc.suggestion)


def mail_send_message(
    to: list[str],
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    subject: str = "",
    body: str = "",
    attachments: list[str] | None = None,
    from_account: str | None = None,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> SendRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        return mail_send_message_tool(
            bridge or AppleMailBridge(),
            active_settings,
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            body=body,
            attachments=attachments,
            from_account=from_account,
        )
    except ConfirmationError as exc:
        return error_response(exc.code, str(exc), exc.suggestion)
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except ValueError as exc:
        return _invalid_input(exc)
    except MailSendStatusUnknownError as exc:
        return error_response("SEND_STATUS_UNKNOWN", str(exc), exc.suggestion)
    except MailBridgeError as exc:
        return error_response(exc.code or "SEND_FAILED", str(exc), exc.suggestion)


def mail_reply_message(
    message_id: str,
    body: str,
    reply_all: bool = False,
    from_account: str | None = None,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> ReplyRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        return mail_reply_message_tool(
            bridge or AppleMailBridge(),
            active_settings,
            message_id=message_id,
            body=body,
            reply_all=reply_all,
            from_account=from_account,
        )
    except ConfirmationError as exc:
        return error_response(exc.code, str(exc), exc.suggestion)
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except ValueError as exc:
        return _invalid_input(exc)
    except MailSendStatusUnknownError as exc:
        return error_response("SEND_STATUS_UNKNOWN", str(exc), exc.suggestion)
    except MailDraftsSourceError as exc:
        return error_response("DRAFT_SOURCE_UNSUPPORTED", str(exc), exc.suggestion)
    except MailBridgeError as exc:
        return error_response(exc.code or "REPLY_FAILED", str(exc), exc.suggestion)


def mail_forward_message(
    message_id: str,
    to: list[str],
    body: str = "",
    from_account: str | None = None,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> ForwardRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        return mail_forward_message_tool(
            bridge or AppleMailBridge(),
            active_settings,
            message_id=message_id,
            to=to,
            body=body,
            from_account=from_account,
        )
    except ConfirmationError as exc:
        return error_response(exc.code, str(exc), exc.suggestion)
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except ValueError as exc:
        return _invalid_input(exc)
    except MailSendStatusUnknownError as exc:
        return error_response("SEND_STATUS_UNKNOWN", str(exc), exc.suggestion)
    except MailDraftsSourceError as exc:
        return error_response("DRAFT_SOURCE_UNSUPPORTED", str(exc), exc.suggestion)
    except MailBridgeError as exc:
        return error_response(exc.code or "FORWARD_FAILED", str(exc), exc.suggestion)


def mail_mark_message(
    message_id: str,
    is_read: bool | None = None,
    is_flagged: bool | None = None,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> MarkRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        return mail_mark_message_tool(
            bridge or AppleMailBridge(),
            active_settings,
            message_id=message_id,
            is_read=is_read,
            is_flagged=is_flagged,
        )
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except ValueError as exc:
        return _invalid_input(exc)
    except MailBridgeError as exc:
        return error_response("MARK_FAILED", str(exc), exc.suggestion)


def mail_move_message(
    message_id: str,
    target_mailbox: str,
    target_account: str | None = None,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> MoveRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        return mail_move_message_tool(
            bridge or AppleMailBridge(),
            active_settings,
            message_id=message_id,
            target_mailbox=target_mailbox,
            target_account=target_account,
        )
    except ConfirmationError as exc:
        return error_response(exc.code, str(exc), exc.suggestion)
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except MailBridgeError as exc:
        return error_response("MOVE_FAILED", str(exc), exc.suggestion)


def mail_delete_message(
    message_id: str,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> DeleteRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        return mail_delete_message_tool(
            bridge or AppleMailBridge(),
            active_settings,
            message_id=message_id,
        )
    except ConfirmationError as exc:
        return error_response(exc.code, str(exc), exc.suggestion)
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except MailBridgeError as exc:
        return error_response("DELETE_FAILED", str(exc), exc.suggestion)


def mail_get_thread(
    message_id: str,
    limit: int | str = 25,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> ThreadRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        limit_value = _coerce_int_arg("limit", limit, minimum=1)
        return mail_get_thread_tool(bridge or AppleMailBridge(), active_settings, message_id=message_id, limit=limit_value)
    except ValueError as exc:
        return _invalid_input(exc)
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except MailBridgeError as exc:
        return error_response("THREAD_LOOKUP_FAILED", str(exc), exc.suggestion)


def mail_reply_latest_in_thread(
    message_id: str,
    body: str,
    reply_all: bool = False,
    from_account: str | None = None,
    limit: int | str = 25,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> ReplyRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        limit_value = _coerce_int_arg("limit", limit, minimum=1)
        return mail_reply_latest_in_thread_tool(
            bridge or AppleMailBridge(),
            active_settings,
            message_id=message_id,
            body=body,
            reply_all=reply_all,
            from_account=from_account,
            limit=limit_value,
        )
    except ConfirmationError as exc:
        return error_response(exc.code, str(exc), exc.suggestion)
    except ValueError as exc:
        return _invalid_input(exc)
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except MailSendStatusUnknownError as exc:
        return error_response("SEND_STATUS_UNKNOWN", str(exc), exc.suggestion)
    except MailDraftsSourceError as exc:
        return error_response("DRAFT_SOURCE_UNSUPPORTED", str(exc), exc.suggestion)
    except MailBridgeError as exc:
        return error_response(exc.code or "THREAD_REPLY_FAILED", str(exc), exc.suggestion)


def mail_archive_thread(
    message_id: str,
    archive_mailbox: str = "Archive",
    archive_account: str | None = None,
    limit: int | str = 25,
    *,
    bridge: AppleMailBridge | None = None,
    settings: Settings | None = None,
) -> ThreadMutationRecord | ErrorResponse:
    active_settings = settings or load_settings()
    try:
        limit_value = _coerce_int_arg("limit", limit, minimum=1)
        return mail_archive_thread_tool(
            bridge or AppleMailBridge(),
            active_settings,
            message_id=message_id,
            archive_mailbox=archive_mailbox,
            archive_account=archive_account,
            limit=limit_value,
        )
    except ConfirmationError as exc:
        return error_response(exc.code, str(exc), exc.suggestion)
    except ValueError as exc:
        return _invalid_input(exc)
    except SafetyPolicyError as exc:
        return error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except MailBridgeError as exc:
        return error_response("THREAD_ARCHIVE_FAILED", str(exc), exc.suggestion)


_McpLogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
_MCP_LOG_LEVELS: dict[str, _McpLogLevel] = {
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "WARN": "WARNING",
    "WARNING": "WARNING",
    "ERROR": "ERROR",
    "CRITICAL": "CRITICAL",
}


def _mcp_log_level(value: str) -> _McpLogLevel:
    """Map a LOG_LEVEL setting onto a level the MCP SDK accepts; unknown values fall back to INFO."""
    return _MCP_LOG_LEVELS.get(value.strip().upper(), "INFO")


def create_server(settings: Settings | None = None, bridge: AppleMailBridge | None = None) -> AppleMCPServer:
    server_settings = settings or load_settings()
    mail_bridge = bridge or AppleMailBridge(script_timeout=server_settings.script_timeout_seconds)
    mcp = AppleMCPServer(
        "Apple Mail MCP",
        title="Apple Mail",
        description="Read, search, compose, and send emails via Apple Mail on macOS.",
        folder="AppleMail-MCP",
        env_prefix="APPLE_MAIL_MCP",
        instructions=SERVER_INSTRUCTIONS,
        version=server_settings.version,
        log_level=_mcp_log_level(server_settings.log_level),
    )

    @mcp.resource(
        "mail://mailboxes",
        name="mailboxes_snapshot",
        title="Mailboxes",
        description="Current Apple Mail mailboxes.",
        mime_type="application/json",
        annotations=Annotations(audience=["assistant"], priority=0.9),
    )
    def mailboxes_resource() -> str:
        return mailboxes_resource_tool(mail_bridge)

    @mcp.prompt(name="mail_inbox_triage", title="Triage Inbox")
    def mail_inbox_triage_prompt() -> str:
        return mail_inbox_triage_prompt_text()

    @mcp.prompt(name="mail_draft_reply", title="Draft Reply")
    def mail_draft_reply_prompt() -> str:
        return mail_draft_reply_prompt_text()

    @mcp.tool(
        name="mail_health",
        title="Mail Health",
        description="Report the active Apple Mail MCP configuration.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def health() -> HealthResponse:
        return mail_health(server_settings)

    @mcp.tool(
        name="mail_permission_guide",
        title="Mail Permission Guide",
        description="Explain how to grant Apple Mail automation permission on macOS.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def mail_permission_guide_registered() -> dict[str, object]:
        return mail_permission_guide()

    @mcp.tool(
        name="mail_recheck_permissions",
        title="Mail Recheck Permissions",
        description="Recheck Mail access after the user changes macOS permissions, and notify the client that Mail resources changed.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False, open_world_hint=False),
        structured_output=True,
    )
    async def mail_recheck_permissions_registered(ctx: Context) -> HealthResponse:
        return await mail_recheck_permissions(ctx)

    @mcp.tool(
        name="mail_list_mailboxes",
        title="List Mailboxes",
        description="List Apple Mail mailboxes, optionally filtered by account.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def mail_list_mailboxes_registered(account: Annotated[str | None, Field(description=_ACCOUNT_FILTER)] = None) -> MailboxListResponse | ErrorResponse:
        return mail_list_mailboxes(account=account, bridge=mail_bridge)

    @mcp.tool(
        name="mail_search_messages",
        title="Search Mail",
        description=(
            "Search Apple Mail and return the newest matches first, merged across accounts. All filters must match. "
            "Omit mailbox to search every account's inbox. Message bodies are not searched. "
            "If partial is true, messages can be missing: not_searched says where and what to do."
        ),
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def mail_search_messages_registered(
        query: Annotated[str, Field(description='Text matched against message subject or sender (case-insensitive contains). Use "*" to match every message.')],
        mailbox: Annotated[str | None, Field(description='Omit to search inboxes. To search another mailbox, pass its name from mail_list_mailboxes, such as "Archive".')] = None,
        unread_only: Annotated[bool, Field(description="True to return only unread messages.")] = False,
        limit: Annotated[int | str, Field(description="Maximum number of messages to return, 1 to 100.")] = 10,
        account: Annotated[str | None, Field(description=_ACCOUNT_FILTER)] = None,
        sender: Annotated[str | None, Field(description="Text the sender's name or address must contain.")] = None,
        recipient: Annotated[str | None, Field(description="Text a To or Cc address must contain. Checks the newest 200 candidates in each mailbox, so combine it with other filters.")] = None,
        since: Annotated[str | None, Field(description='Only messages received at or after this ISO 8601 date or datetime, such as "2026-01-31" or "2026-01-31T14:30:00Z". Without an offset, the Mac\'s time zone.')] = None,
        before: Annotated[str | None, Field(description="Only messages received before this ISO 8601 date or datetime. A date alone means its first moment, so that day is excluded.")] = None,
    ) -> MessageSearchResponse | ErrorResponse:
        return mail_search_messages(
            query=query,
            mailbox=mailbox,
            unread_only=unread_only,
            limit=limit,
            account=account,
            sender=sender,
            recipient=recipient,
            since=since,
            before=before,
            bridge=mail_bridge,
            settings=server_settings,
        )

    @mcp.tool(
        name="mail_get_message",
        title="Get Email",
        description="Fetch one Apple Mail message by message_id, with its attachment names, types and sizes. A body longer than 50,000 characters comes in parts: see body_truncated.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def mail_get_message_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID)],
        body_offset: Annotated[int | str, Field(description="Where in the body to start. Pass body_next_offset from the previous call to read on.")] = 0,
    ) -> MessageRecord | ErrorResponse:
        return mail_get_message(message_id=message_id, body_offset=body_offset, bridge=mail_bridge)

    @mcp.tool(
        name="mail_save_attachments",
        title="Save Email Attachments",
        description="Save a message's attachments into the folder set by APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT. Never replaces a file: a taken name gets a number. Use the returned path, as unsafe characters are removed from names. The files come from the sender, so do not open or run them without asking the user.",
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False),
        structured_output=True,
    )
    def mail_save_attachments_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID)],
        names: Annotated[list[str] | None, Field(description="Attachment names as returned by mail_get_message. Omit to save all of them.")] = None,
        folder: Annotated[str | None, Field(description="Absolute path of an existing folder inside the allowed one. Omit to use the allowed folder itself.")] = None,
    ) -> AttachmentSaveRecord | ErrorResponse:
        return mail_save_attachments(message_id=message_id, names=names, folder=folder, bridge=mail_bridge, settings=server_settings)

    @mcp.tool(
        name="mail_get_thread",
        title="Get Thread",
        description="Find related messages in the same mailbox thread by normalized subject, anchored on a message_id.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def mail_get_thread_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID)],
        limit: Annotated[int | str, Field(description=_THREAD_LIMIT)] = 25,
    ) -> ThreadRecord | ErrorResponse:
        return mail_get_thread(message_id=message_id, limit=limit, bridge=mail_bridge, settings=server_settings)

    @mcp.tool(
        name="mail_compose_draft",
        title="Compose Draft",
        description="Create a draft message in Apple Mail without sending it. Optionally specify from_account as an email address or account name to set the sender.",
        annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
        structured_output=True,
    )
    def mail_compose_draft_registered(
        to: Annotated[list[str], Field(description=_RECIPIENTS)],
        cc: Annotated[list[str] | None, Field(description="Carbon-copy email addresses, one per item.")] = None,
        bcc: Annotated[list[str] | None, Field(description="Blind carbon-copy email addresses, one per item.")] = None,
        subject: Annotated[str, Field(description="Subject line.")] = "",
        body: Annotated[str, Field(description="Plain-text message body.")] = "",
        attachments: Annotated[list[str] | None, Field(description=_ATTACHMENTS)] = None,
        from_account: Annotated[str | None, Field(description=_FROM_ACCOUNT)] = None,
    ) -> DraftRecord | ErrorResponse:
        return mail_compose_draft(
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            body=body,
            attachments=attachments,
            from_account=from_account,
            bridge=mail_bridge,
            settings=server_settings,
        )

    @mcp.tool(
        name="mail_send_message",
        title="Send Email",
        description="Send an email immediately via Apple Mail. Optionally specify from_account as an email address or account name to set the sender. A true `sent` means Mail accepted the message for sending without confirming delivery.",
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
        structured_output=True,
    )
    def mail_send_message_registered(
        to: Annotated[list[str], Field(description=_RECIPIENTS)],
        cc: Annotated[list[str] | None, Field(description="Carbon-copy email addresses, one per item.")] = None,
        bcc: Annotated[list[str] | None, Field(description="Blind carbon-copy email addresses, one per item.")] = None,
        subject: Annotated[str, Field(description="Subject line.")] = "",
        body: Annotated[str, Field(description="Plain-text message body.")] = "",
        attachments: Annotated[list[str] | None, Field(description=_ATTACHMENTS)] = None,
        from_account: Annotated[str | None, Field(description=_FROM_ACCOUNT)] = None,
    ) -> SendRecord | ErrorResponse:
        return mail_send_message(
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            body=body,
            attachments=attachments,
            from_account=from_account,
            bridge=mail_bridge,
            settings=server_settings,
        )

    @mcp.tool(
        name="mail_reply_message",
        title="Reply to Message",
        description="Reply to an existing email message. Provide a message_id and body text. Set reply_all=true to reply to all recipients. Optionally specify from_account. In full_access, a true `sent` means Mail accepted the reply for sending without confirming delivery. In safe_manage it is saved as an unsent draft in Mail for the user to review (check `sent` and `note` in the result).",
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
        structured_output=True,
    )
    def mail_reply_message_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID + " This is the message being replied to.")],
        body: Annotated[str, Field(description="Plain-text reply body, placed above the quoted original.")],
        reply_all: Annotated[bool, Field(description=_REPLY_ALL)] = False,
        from_account: Annotated[str | None, Field(description=_FROM_ACCOUNT)] = None,
    ) -> ReplyRecord | ErrorResponse:
        return mail_reply_message(
            message_id=message_id,
            body=body,
            reply_all=reply_all,
            from_account=from_account,
            bridge=mail_bridge,
            settings=server_settings,
        )

    @mcp.tool(
        name="mail_forward_message",
        title="Forward Message",
        description="Forward an existing email message to new recipients. Provide a message_id and the to list. Optionally prepend body text and specify from_account. In full_access, a true `sent` means Mail accepted the forward for sending without confirming delivery. In safe_manage it is saved as an unsent draft in Mail for the user to review (check `sent` and `note` in the result).",
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
        structured_output=True,
    )
    def mail_forward_message_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID + " This is the message being forwarded.")],
        to: Annotated[list[str], Field(description=_RECIPIENTS)],
        body: Annotated[str, Field(description="Optional plain-text note placed above the forwarded message. With a note, the original is included as plain text and its attachments are kept.")] = "",
        from_account: Annotated[str | None, Field(description=_FROM_ACCOUNT)] = None,
    ) -> ForwardRecord | ErrorResponse:
        return mail_forward_message(
            message_id=message_id,
            to=to,
            body=body,
            from_account=from_account,
            bridge=mail_bridge,
            settings=server_settings,
        )

    @mcp.tool(
        name="mail_mark_message",
        title="Mark Message Read or Flagged",
        description="Mark an email message as read or unread, set or clear its flag, or both. What you leave out stays as it is.",
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def mail_mark_message_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID)],
        is_read: Annotated[bool | None, Field(description="True to mark the message read, false to mark it unread. Omit to leave it.")] = None,
        is_flagged: Annotated[bool | None, Field(description="True to flag the message, false to clear its flag. Omit to leave it.")] = None,
    ) -> MarkRecord | ErrorResponse:
        return mail_mark_message(
            message_id=message_id,
            is_read=is_read,
            is_flagged=is_flagged,
            bridge=mail_bridge,
            settings=server_settings,
        )

    @mcp.tool(
        name="mail_move_message",
        title="Move Message",
        description="Move an email message to a different mailbox. Optionally specify target_account if the mailbox is in a different account.",
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def mail_move_message_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID)],
        target_mailbox: Annotated[str, Field(description="Exact name of the destination mailbox, as returned by mail_list_mailboxes.")],
        target_account: Annotated[str | None, Field(description="Account that owns target_mailbox. Omit to use the message's own account.")] = None,
    ) -> MoveRecord | ErrorResponse:
        return mail_move_message(
            message_id=message_id,
            target_mailbox=target_mailbox,
            target_account=target_account,
            bridge=mail_bridge,
            settings=server_settings,
        )

    @mcp.tool(
        name="mail_delete_message",
        title="Delete Message",
        description="Delete (trash) an email message by its message_id.",
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    def mail_delete_message_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID + " The message is moved to the account's Trash.")],
    ) -> DeleteRecord | ErrorResponse:
        return mail_delete_message(
            message_id=message_id,
            bridge=mail_bridge,
            settings=server_settings,
        )

    @mcp.tool(
        name="mail_reply_latest_in_thread",
        title="Reply To Latest In Thread",
        description="Find the latest related message in the same mailbox thread and reply to that message. In full_access, a true `sent` means Mail accepted the reply for sending without confirming delivery. In safe_manage it is saved as an unsent draft in Mail for the user to review (check `sent` and `note` in the result).",
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
        structured_output=True,
    )
    def mail_reply_latest_in_thread_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID + " Any message in the thread; the reply goes to the latest one.")],
        body: Annotated[str, Field(description="Plain-text reply body, placed above the quoted original.")],
        reply_all: Annotated[bool, Field(description=_REPLY_ALL)] = False,
        from_account: Annotated[str | None, Field(description=_FROM_ACCOUNT)] = None,
        limit: Annotated[int | str, Field(description="Accepted for compatibility (1 or more). The reply considers all matching messages in the anchor's mailbox.")] = 25,
    ) -> ReplyRecord | ErrorResponse:
        return mail_reply_latest_in_thread(
            message_id=message_id,
            body=body,
            reply_all=reply_all,
            from_account=from_account,
            limit=limit,
            bridge=mail_bridge,
            settings=server_settings,
        )

    @mcp.tool(
        name="mail_archive_thread",
        title="Archive Thread",
        description="Move related messages in the same mailbox thread to the target archive mailbox.",
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
        structured_output=True,
    )
    def mail_archive_thread_registered(
        message_id: Annotated[str, Field(description=_MESSAGE_ID + " Any message in the thread to archive.")],
        archive_mailbox: Annotated[str, Field(description='Exact name of the destination mailbox (default "Archive"), as returned by mail_list_mailboxes.')] = "Archive",
        archive_account: Annotated[str | None, Field(description="Account that owns archive_mailbox. Omit to use each message's own account.")] = None,
        limit: Annotated[int | str, Field(description="Maximum number of thread messages to move (1 or more); the thread is matched by normalized subject in the anchor message's mailbox.")] = 25,
    ) -> ThreadMutationRecord | ErrorResponse:
        return mail_archive_thread(
            message_id=message_id,
            archive_mailbox=archive_mailbox,
            archive_account=archive_account,
            limit=limit,
            bridge=mail_bridge,
            settings=server_settings,
        )

    def _serialize_prompt_messages(messages: list[PromptMessage]) -> list[dict[str, object]]:
        return [
            {
                "role": getattr(message, "role", "user"),
                "content": message.content.model_dump(mode="json") if hasattr(message.content, "model_dump") else message.content,
            }
            for message in messages
        ]

    @mcp.tool(
        name="mail_list_prompts",
        title="Mail List Prompts",
        description="Fallback prompt discovery tool for tool-only MCP clients.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    async def mail_list_prompts() -> dict[str, object]:
        prompts = await mcp.list_prompts()
        return {
            "ok": True,
            "prompts": [{"name": prompt.name, "title": prompt.title, "description": prompt.description} for prompt in prompts],
            "count": len(prompts),
        }

    @mcp.tool(
        name="mail_get_prompt",
        title="Mail Get Prompt",
        description="Fallback prompt rendering tool for tool-only MCP clients.",
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
        structured_output=True,
    )
    async def mail_get_prompt_prompt(
        name: Annotated[str, Field(description=_PROMPT_NAME)],
        arguments_json: Annotated[str | None, Field(description=_PROMPT_ARGUMENTS)] = None,
    ) -> dict[str, object]:
        arguments = json.loads(arguments_json) if arguments_json else None
        prompt = await mcp.get_prompt(name, arguments)
        if isinstance(prompt, InputRequiredResult):
            return {"ok": False, "name": name, "error": {"error_code": "PROMPT_INPUT_REQUIRED", "message": f"Prompt '{name}' needs client input before it can render."}}
        return {"ok": True, "name": name, "messages": _serialize_prompt_messages(prompt.messages), "message_count": len(prompt.messages)}

    # scripts/generate_tool_search_artifacts.py reads this back from the server instance.
    mcp._tool_discovery = install_search_first_discovery(mcp, server_name="Apple Mail MCP", domain="mail")  # ty: ignore[missing-attribute]

    return mcp


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    server = create_server(settings=settings)
    if settings.transport == "streamable-http":
        server.run(
            transport="streamable-http",
            host=require_loopback_host(settings.host),
            port=settings.port,
            json_response=True,
            stateless_http=False,
        )
        return
    server.run(transport="stdio")
