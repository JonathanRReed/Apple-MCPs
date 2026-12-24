from typing import Any, Literal

from pydantic import BaseModel, Field
from typing_extensions import TypedDict

from apple_mcp_common.prompt_tools import PromptInfo, RenderedMessage
from apple_notes_mcp.models import NoteResponse
from apple_reminders_mcp.models import ReminderResponse


class AppleHealthResponse(BaseModel):
    ok: Literal[True] = True
    server_name: str
    version: str
    transport: str
    domains: dict[str, dict[str, Any]]
    tool_list: str = Field(default="all", description="Which tools are listed: all, search, or app names. Tools that are not listed can still be called")
    tool_list_warning: str | None = Field(default=None, description="Set when APPLE_AGENT_MCP_TOOL_LIST was not understood and every tool is listed")


class AppleOverviewResponse(BaseModel):
    ok: Literal[True] = True
    overview: dict[str, Any]


class PermissionGuideResponse(BaseModel):
    ok: Literal[True] = True
    domain: str
    can_prompt_in_app: bool
    requires_manual_system_settings: bool
    steps: list[str]
    notes: list[str]


class SuggestionListResponse(BaseModel):
    ok: Literal[True] = True
    domain: str
    suggestions: list[str]
    count: int
    error: str | None = Field(default=None, description="Why the app could not be read. The empty list then says nothing about what is there.")


class FailedSource(TypedDict):
    source: str
    error_code: str | None
    message: str | None
    suggestion: str | None


# Either one message, or only "error" when Mail could not be searched.
class MailHighlight(TypedDict, total=False):
    message_id: str
    subject: str
    sender: str
    date_received: str
    mailbox: str
    unread: bool
    error: str


# The parts typed as plain objects are copied from other tools and resources, which own their shape.
class DailyBriefing(TypedDict):
    generated_at: str
    kind: Literal["daily_briefing"]
    summary: str
    failed_sources: list[FailedSource]
    today: dict[str, Any]
    focus: Any
    mail_highlights: list[MailHighlight]
    domain_health: dict[str, Any]


class WeeklyBriefing(TypedDict):
    generated_at: str
    kind: Literal["weekly_briefing"]
    days: int
    summary: str
    failed_sources: list[FailedSource]
    calendar_events: list[dict[str, Any]]
    reminders: list[dict[str, Any]]
    focus: Any
    mail_highlights: list[MailHighlight]


class CommunicationsTriage(TypedDict):
    generated_at: str
    kind: Literal["communications_triage"]
    summary: str
    failed_sources: list[FailedSource]
    mail: list[MailHighlight]
    messages_unread: dict[str, Any]
    recent_conversations: list[dict[str, Any]]


class ApplePromptInfo(PromptInfo):
    arguments: list[dict[str, Any]]


class ApplePromptList(TypedDict):
    ok: Literal[True]
    prompts: list[ApplePromptInfo]
    count: int


class ApplePrompt(TypedDict):
    ok: Literal[True]
    name: str
    description: str | None
    messages: list[RenderedMessage]
    message_count: int


class AppleToolError(BaseModel):
    error_code: str
    message: str
    suggestion: str | None = None


class AppleErrorResponse(BaseModel):
    ok: Literal[False] = False
    error: AppleToolError


class ContactRoutingPreference(BaseModel):
    preferred_communication_channel: Literal["auto", "messages", "mail"] = "auto"
    preferred_message_channel: Literal["auto", "phone", "email"] = "auto"
    preferred_mail_address: str | None = None
    preferred_message_target: str | None = None


class AssistantPreferences(BaseModel):
    default_mail_account: str | None = None
    default_archive_mailbox: str | None = None
    default_archive_account: str | None = None
    default_calendar_id: str | None = None
    default_calendar_name: str | None = None
    default_reminder_list_id: str | None = None
    default_reminder_list_name: str | None = None
    default_notes_folder_id: str | None = None
    default_notes_folder_name: str | None = None
    default_notes_account_name: str | None = None
    default_digest_folder_id: str | None = None
    default_digest_folder_name: str | None = None
    default_digest_account_name: str | None = None
    preferred_communication_channel: Literal["auto", "messages", "mail"] = "auto"
    preferred_message_channel: Literal["auto", "phone", "email"] = "auto"
    contact_preferences: dict[str, ContactRoutingPreference] = Field(default_factory=dict)


class PreferencesResponse(BaseModel):
    ok: Literal[True] = True
    preferences: AssistantPreferences


class PreferencesDetectResponse(BaseModel):
    ok: Literal[True] = True
    probe_status: Literal["not_probed", "probed"] = "not_probed"
    preferences: AssistantPreferences
    detected: list[str]
    count: int


class CommunicationPlanResponse(BaseModel):
    ok: Literal[True] = True
    recipient_query: str
    resolved_contact_id: str | None = None
    resolved_contact_name: str | None = None
    channels_available: list[str] = Field(default_factory=list)
    recommended_channel: Literal["messages", "mail"]
    recommended_target: str
    rationale: str


class CommunicationActionResponse(BaseModel):
    ok: Literal[True] = True
    channel: Literal["messages", "mail"]
    target: str
    action_id: str | None = None
    result: dict[str, Any]
    warnings: list[str] = Field(default_factory=list)


class ArchiveWithWarningsResponse(BaseModel):
    message_id: str
    moved: bool
    target_mailbox: str
    warnings: list[str]


class ReminderWithWarningsResponse(ReminderResponse):
    warnings: list[str]


class NoteWithWarningsResponse(NoteResponse):
    warnings: list[str]


class MailFollowupResponse(BaseModel):
    ok: Literal[True] = True
    message_id: str
    reminder: dict[str, Any] | None = None
    note: dict[str, Any] | None = None
    partial: bool = Field(default=False, description="True when only one of the two requested items was saved. The warnings say which one was not.")
    warnings: list[str] = Field(default_factory=list)


class EventCollaborationResponse(BaseModel):
    ok: Literal[True] = True
    event_id: str
    title: str
    calendar_name: str
    attendee_count: int
    accepted_count: int
    tentative_count: int
    declined_count: int
    pending_count: int
    attendees: list[dict[str, Any]] = Field(default_factory=list)


class ActionPreviewResponse(BaseModel):
    ok: Literal[True] = True
    action_type: str
    summary: str
    execution_tool: str
    execution_arguments: dict[str, Any]
    undo_supported: bool = False
    warnings: list[str] = Field(default_factory=list)


class AssistantActionRecord(BaseModel):
    action_id: str
    action_type: str
    created_at: str
    summary: str
    undo_supported: bool = False
    undo_status: Literal["available", "not_supported", "undone", "failed"] = "available"
    undo_tool: str | None = None
    undo_arguments: dict[str, Any] | None = None
    result: dict[str, Any] = Field(default_factory=dict)


class ActionHistoryResponse(BaseModel):
    ok: Literal[True] = True
    actions: list[AssistantActionRecord]
    count: int


class ActionUndoResponse(BaseModel):
    ok: Literal[True] = True
    action: AssistantActionRecord
    undo_result: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)


class DigestFolderResponse(BaseModel):
    ok: Literal[True] = True
    folder_id: str
    folder_name: str
    account_name: str | None = None
    created: bool = False
    preferences: AssistantPreferences
    warnings: list[str] = Field(default_factory=list)


class ShortcutRouteResponse(BaseModel):
    ok: Literal[True] = True
    route: Literal["shortcut"]
    shortcut_name: str
    shortcut_identifier: str | None = None
    reason: str
    result: dict[str, Any] | None = None
