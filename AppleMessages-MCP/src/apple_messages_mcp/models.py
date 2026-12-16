from typing import Literal

from pydantic import BaseModel, Field


class ToolError(BaseModel):
    error_code: str = Field(description="Stable machine-readable error code")
    message: str = Field(description="Human-readable error message")
    suggestion: str | None = Field(default=None, description="Suggested next step")


class ErrorResponse(BaseModel):
    ok: Literal[False] = False
    error: ToolError


class MessagesCapabilities(BaseModel):
    can_read_history: bool
    can_send_messages: bool
    can_reply_in_existing_chat: bool
    requires_full_disk_access: bool = True
    requires_messages_automation: bool = True


class HealthResponse(BaseModel):
    ok: Literal[True] = True
    server_name: str
    version: str
    safety_mode: str
    safety_mode_warning: str | None = Field(default=None, description="Set when the configured safety value was invalid or blank and the server fell back to a safer mode")
    capabilities: MessagesCapabilities
    history_access: bool
    automation_access: bool
    automation_access_status: Literal["not_probed", "unknown", "authorized", "denied", "failed"] = "unknown"
    automation_access_error_code: str | None = None
    history_access_error: str | None = None
    history_access_suggestion: str | None = None
    automation_access_error: str | None = None
    automation_access_suggestion: str | None = None
    transport: str


ContactNamesStatus = Literal["ok", "permission_denied", "unavailable"]


class ParticipantRecord(BaseModel):
    handle_id: str
    address: str
    service: str | None = None
    uncanonicalized_address: str | None = None
    display_name: str | None = None
    contact_id: str | None = None


class AttachmentRecord(BaseModel):
    attachment_id: str
    message_id: str
    path: str | None = None
    transfer_name: str | None = None
    mime_type: str | None = None


class MessageRecord(BaseModel):
    message_id: str
    guid: str | None = None
    chat_id: str | None = None
    sender: ParticipantRecord | None = None
    text: str | None = None
    subject: str | None = None
    service_name: str | None = None
    sent_at: str | None = None
    is_from_me: bool
    has_attachments: bool = False


class ConversationSummary(BaseModel):
    chat_id: str
    guid: str | None = None
    display_name: str | None = None
    service_name: str | None = None
    participants: list[ParticipantRecord]
    unread_count: int = 0
    last_activity_at: str | None = None
    last_message_preview: str | None = None


class ConversationRecord(ConversationSummary):
    messages: list[MessageRecord]


class ConversationListResponse(BaseModel):
    ok: Literal[True] = True
    conversations: list[ConversationSummary]
    count: int
    contact_names_status: ContactNamesStatus | None = None


class ConversationResponse(BaseModel):
    ok: Literal[True] = True
    conversation: ConversationRecord
    contact_names_status: ContactNamesStatus | None = None


class MessageResponse(BaseModel):
    ok: Literal[True] = True
    message: MessageRecord
    contact_names_status: ContactNamesStatus | None = None


class MessageSearchResponse(BaseModel):
    ok: Literal[True] = True
    messages: list[MessageRecord]
    count: int
    contact_names_status: ContactNamesStatus | None = None


class AttachmentListResponse(BaseModel):
    ok: Literal[True] = True
    attachments: list[AttachmentRecord]
    count: int


class SendResponse(BaseModel):
    ok: Literal[True] = True
    sent: bool
    recipient: str | None = None
    chat_id: str | None = None
    file_path: str | None = None
    text: str | None = None
    service_name: str | None = None


class MarkReadResponse(BaseModel):
    ok: Literal[True] = True
    chat_id: str
    conversation_name: str = Field(description="Name passed to the Shortcut")
    unread_before: int
    unread_after: int
    marked_read: bool = Field(description="True when chat.db shows no unread incoming messages for the conversation")
    shortcut_ran: bool = Field(description="False when the conversation was already read and nothing ran")
    note: str | None = None
