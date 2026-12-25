from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import Field


class SafetyProfile(str, Enum):
    SAFE_READONLY = "safe_readonly"
    SAFE_MANAGE = "safe_manage"
    FULL_ACCESS = "full_access"


@dataclass
class MailboxRecord:
    account: str
    name: str

    def to_dict(self) -> dict[str, str]:
        return {
            "account": self.account,
            "name": self.name,
        }


@dataclass
class AttachmentRecord:
    name: str
    mime_type: str | None = None
    size_bytes: int | None = None

    def __post_init__(self) -> None:
        # Mail's position of the attachment in its message, from 1. Not in the output schema.
        self.index = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mime_type": self.mime_type,
            "size_bytes": self.size_bytes,
        }


@dataclass
class SavedAttachment:
    name: str
    path: str
    size_bytes: int


@dataclass
class FailedAttachment:
    name: str
    reason: str


@dataclass
class AttachmentSaveRecord:
    message_id: str
    folder: str
    saved: list[SavedAttachment] = field(default_factory=list)
    failed: list[FailedAttachment] = field(default_factory=list)
    count: int = 0


@dataclass
class MessageSummary:
    message_id: str
    subject: str
    sender: str
    date_received: str
    mailbox: str
    account: str
    is_read: bool
    preview: str
    date_received_iso: Annotated[str | None, Field(description="date_received as ISO 8601 with the Mac's UTC offset.")] = None

    def __post_init__(self) -> None:
        # Dataclass fields appear in the MCP output schema.
        self.received_at: float | None = None

    def set_received_at(self, epoch: float | None) -> None:
        self.received_at = epoch
        if epoch is not None:
            # A broken header can hold a date outside the years Python supports.
            with suppress(ValueError, OverflowError, OSError):
                self.date_received_iso = datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="seconds")

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "subject": self.subject,
            "sender": self.sender,
            "date_received": self.date_received,
            "mailbox": self.mailbox,
            "account": self.account,
            "is_read": self.is_read,
            "preview": self.preview,
            "date_received_iso": self.date_received_iso,
        }


@dataclass
class MessageRecord(MessageSummary):
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    body_text: str = ""
    attachments: list[AttachmentRecord] = field(default_factory=list)
    body_unavailable: Annotated[bool, Field(description="True if the body could not be read. You can try again.")] = False
    body_truncated: Annotated[bool, Field(description="True if more of the body follows body_text. Call mail_get_message again with body_offset set to body_next_offset.")] = False
    body_next_offset: int | None = None

    def to_dict(self) -> dict[str, Any]:
        result = super().to_dict()
        result.update(
            {
                "to": self.to,
                "cc": self.cc,
                "body_text": self.body_text,
                "attachments": [attachment.to_dict() for attachment in self.attachments],
                "body_unavailable": self.body_unavailable,
                "body_truncated": self.body_truncated,
                "body_next_offset": self.body_next_offset,
            }
        )
        return result


# What mail apps put in front of a reply or a forward: English, German, Spanish, Chinese and Arabic.
_REPLY_PREFIXES = re.compile(
    r"^\s*((re|fw|fwd|aw|wg|rv|回复|回覆|答复|答覆|转发|轉寄|轉發|رد|إعادة توجيه)[:\uff1a]\s*)+", re.IGNORECASE
)


def normalized_thread_subject(subject: str) -> str:
    return _REPLY_PREFIXES.sub("", subject or "").strip()


@dataclass
class DraftRecord:
    draft_id: str
    subject: str
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    visible: bool = True
    from_account: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "draft_id": self.draft_id,
            "subject": self.subject,
            "to": self.to,
            "cc": self.cc,
            "bcc": self.bcc,
            "visible": self.visible,
            "from_account": self.from_account,
        }


@dataclass
class SendRecord:
    subject: str
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    sent: bool = True
    from_account: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "subject": self.subject,
            "to": self.to,
            "cc": self.cc,
            "bcc": self.bcc,
            "sent": self.sent,
            "from_account": self.from_account,
        }


@dataclass
class HealthResponse:
    ok: bool
    server_name: str
    version: str
    safety_profile: str
    transport: str
    visible_drafts: bool
    capabilities: list[str] = field(default_factory=list)
    supports: list[str] = field(default_factory=list)
    safety_mode_warning: str | None = None


@dataclass
class MailboxListResponse:
    mailboxes: list[MailboxRecord] = field(default_factory=list)
    count: int = 0


@dataclass
class SearchGap:
    account: str
    mailbox: str | None
    reason: str


class MessagePage(list[MessageSummary]):
    """Search results, newest first, with what the search did not cover."""

    has_more: bool = False
    gaps: tuple[SearchGap, ...] = ()


@dataclass
class MessageSearchResponse:
    results: list[MessageSummary] = field(default_factory=list)
    count: int = 0
    has_more: Annotated[bool, Field(description="True if more messages matched than were returned. Raise limit, or set before to the last result's date_received_iso.")] = False
    partial: Annotated[bool, Field(description="True if part of the search did not finish, so messages can be missing. See not_searched.")] = False
    not_searched: Annotated[list[SearchGap], Field(description="Accounts and mailboxes that were not fully searched, and what to do about each.")] = field(default_factory=list)
    searched: Annotated[str, Field(description="Which mailboxes were searched and, if nothing was found in the inboxes, where else to look.")] = ""


@dataclass
class ErrorResponse:
    ok: Literal[False]
    error_code: str
    message: str
    suggestion: str | None = None


@dataclass
class ReplyRecord:
    sent: bool
    subject: str
    reply_all: bool = False
    from_account: str | None = None
    draft: bool = False
    note: str | None = None
    # For a draft: whether its window is open in Mail. None when sent.
    visible: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sent": self.sent,
            "subject": self.subject,
            "reply_all": self.reply_all,
            "from_account": self.from_account,
            "draft": self.draft,
            "note": self.note,
            "visible": self.visible,
        }


@dataclass
class ForwardRecord:
    sent: bool
    subject: str
    to: list[str] = field(default_factory=list)
    from_account: str | None = None
    draft: bool = False
    note: str | None = None
    # For a draft: whether its window is open in Mail. None when sent.
    visible: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sent": self.sent,
            "subject": self.subject,
            "to": self.to,
            "from_account": self.from_account,
            "draft": self.draft,
            "note": self.note,
            "visible": self.visible,
        }


@dataclass
class MarkRecord:
    message_id: str
    is_read: bool
    is_flagged: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "is_read": self.is_read,
            "is_flagged": self.is_flagged,
        }


@dataclass
class MoveRecord:
    message_id: str
    moved: bool
    target_mailbox: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "moved": self.moved,
            "target_mailbox": self.target_mailbox,
        }


@dataclass
class DeleteRecord:
    message_id: str
    deleted: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "deleted": self.deleted,
        }


@dataclass
class ThreadRecord:
    message_id: str
    normalized_subject: str
    anchor_subject: str
    mailbox: str
    account: str
    messages: list[MessageSummary] = field(default_factory=list)
    count: int = 0
    has_more: Annotated[bool, Field(description="True if newer messages were left out. Raise limit to get them.")] = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "normalized_subject": self.normalized_subject,
            "anchor_subject": self.anchor_subject,
            "mailbox": self.mailbox,
            "account": self.account,
            "messages": [message.to_dict() for message in self.messages],
            "count": self.count,
            "has_more": self.has_more,
        }


@dataclass
class ThreadMutationRecord:
    anchor_message_id: str
    normalized_subject: str
    affected_message_ids: list[str] = field(default_factory=list)
    count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "anchor_message_id": self.anchor_message_id,
            "normalized_subject": self.normalized_subject,
            "affected_message_ids": self.affected_message_ids,
            "count": self.count,
        }


def error_response(error_code: str, message: str, suggestion: str | None = None) -> ErrorResponse:
    return ErrorResponse(
        ok=False,
        error_code=error_code,
        message=message,
        suggestion=suggestion,
    )
