from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, is_dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cache
from html import escape as html_escape
from pathlib import Path
from types import FunctionType
from typing import Annotated, Any, Literal
from uuid import uuid4

from anyio.to_thread import run_sync
from mcp import types
from mcp.server.elicitation import AcceptedElicitation, ElicitationResult
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.resolve import Elicit, Resolve
from mcp.types import Annotations, ToolAnnotations
from pydantic import BaseModel, Field

from apple_agent_mcp.bootstrap import ensure_domain_paths

# Modules below import the domain packages, which a plain venv loads from sibling folders.
ensure_domain_paths()

from apple_agent_mcp.config import load_settings
from apple_agent_mcp.conformance import enable_conformance_mode
from apple_agent_mcp.contact_names import ContactNameResolver, annotate_conversations, annotate_messages
from apple_agent_mcp.health_export import Metric, read_export
from apple_agent_mcp.home import Section, read_home
from apple_agent_mcp.media import media_request
from apple_agent_mcp.models import (
    ActionHistoryResponse,
    ActionPreviewResponse,
    ActionUndoResponse,
    AppleErrorResponse,
    AppleHealthResponse,
    AppleOverviewResponse,
    ApplePrompt,
    ApplePromptList,
    AppleToolError,
    ArchiveWithWarningsResponse,
    AssistantActionRecord,
    AssistantPreferences,
    CommunicationActionResponse,
    CommunicationPlanResponse,
    CommunicationsTriage,
    ContactRoutingPreference,
    DailyBriefing,
    DigestFolderResponse,
    EventCollaborationResponse,
    FailedSource,
    MailFollowupResponse,
    MailHighlight,
    NoteWithWarningsResponse,
    PermissionGuideResponse,
    PreferencesDetectResponse,
    PreferencesResponse,
    ReminderWithWarningsResponse,
    ShortcutRouteResponse,
    SuggestionListResponse,
    WeeklyBriefing,
)
from apple_agent_mcp.state import (
    StateStoreError,
    load_action_history,
    load_preferences,
    locked_state_file,
    sanitize_action_record,
    sanitize_action_result,
    save_action_history,
    save_preferences,
)
from apple_agent_mcp.tool_list import AppleToolsServer
from apple_calendar_mcp.models import ErrorResponse as CalendarErrorResponse
from apple_calendar_mcp.models import EventResponse
from apple_calendar_mcp.models import ToolError as CalendarToolError
from apple_calendar_mcp.tools import (
    calendar_calendars_resource,
    calendar_create_event,
    calendar_delete_event,
    calendar_events_today_resource,
    calendar_find_free_time,
    calendar_get_event,
    calendar_health,
    calendar_list_calendars,
    calendar_list_events,
    calendar_plan_today_prompt,
    calendar_prepare_agenda_prompt,
    calendar_update_event,
)
from apple_calendar_mcp.tools import (
    calendar_permission_guide as standalone_calendar_permission_guide,
)
from apple_calendar_mcp.tools import mcp as calendar_server
from apple_contacts_mcp.contacts_bridge import ContactsBridgeError, describe_candidates, refuse_partial_name
from apple_contacts_mcp.models import ContactMethod, ContactResponse, CreateContactResponse, DeleteContactResponse, DuplicateContactListResponse
from apple_contacts_mcp.models import ErrorResponse as ContactsErrorResponse
from apple_contacts_mcp.tools import (
    contacts_contact_resource,
    contacts_directory_resource,
    contacts_find_duplicates,
    contacts_get_contact,
    contacts_health,
    contacts_list_contacts,
    contacts_lookup_handles,
    contacts_prepare_message_recipient_prompt,
    contacts_resolve_message_recipient,
    contacts_search_contacts,
    contacts_suggest_merge_candidates,
)
from apple_contacts_mcp.tools import (
    contacts_create_contact as _contacts_create_contact,
)
from apple_contacts_mcp.tools import (
    contacts_delete_contact as _contacts_delete_contact,
)
from apple_contacts_mcp.tools import (
    contacts_permission_guide as standalone_contacts_permission_guide,
)
from apple_contacts_mcp.tools import (
    contacts_update_contact as _contacts_update_contact,
)
from apple_contacts_mcp.tools import mcp as contacts_server
from apple_files_mcp.models import ErrorResponse as FilesErrorResponse
from apple_files_mcp.models import FileActionResponse, FileTagsResponse
from apple_files_mcp.tools import (
    files_add_tags,
    files_allowed_roots_resource,
    files_create_folder,
    files_delete_path,
    files_get_file_info,
    files_get_icloud_status,
    files_get_tags,
    files_health,
    files_list_allowed_roots,
    files_list_directory,
    files_list_recent_locations,
    files_move_path,
    files_open_path,
    files_organize_workspace_prompt,
    files_prepare_attachment_prompt,
    files_read_text_file,
    files_recent_files,
    files_recent_resource,
    files_remove_tags,
    files_replace_text,
    files_reveal_in_finder,
    files_search_files,
    files_set_tags,
    recent_files_and_locations,
)
from apple_files_mcp.tools import mcp as files_server
from apple_mail_mcp import config as mail_config
from apple_mail_mcp import permissions as mail_permissions
from apple_mail_mcp.mail_bridge import AppleMailBridge
from apple_mail_mcp.models import (
    AttachmentSaveRecord as MailAttachmentSaveRecord,
)
from apple_mail_mcp.models import (
    DeleteRecord as MailDeleteRecord,
)
from apple_mail_mcp.models import (
    DraftRecord as MailDraftRecord,
)
from apple_mail_mcp.models import (
    ErrorResponse as MailErrorResponse,
)
from apple_mail_mcp.models import (
    ForwardRecord as MailForwardRecord,
)
from apple_mail_mcp.models import (
    HealthResponse as MailHealthResponse,
)
from apple_mail_mcp.models import (
    MailboxListResponse as MailboxListResponse,
)
from apple_mail_mcp.models import (
    MarkRecord as MailMarkRecord,
)
from apple_mail_mcp.models import (
    MessageRecord as MailMessageRecord,
)
from apple_mail_mcp.models import (
    MessageSearchResponse as MailMessageSearchResponse,
)
from apple_mail_mcp.models import (
    MoveRecord as MailMoveRecord,
)
from apple_mail_mcp.models import (
    ReplyRecord as MailReplyRecord,
)
from apple_mail_mcp.models import (
    SendRecord as MailSendRecord,
)
from apple_mail_mcp.models import (
    ThreadMutationRecord as MailThreadMutationRecord,
)
from apple_mail_mcp.models import (
    ThreadRecord as MailThreadRecord,
)
from apple_mail_mcp.tools import (
    _ensure_not_outbox,
    _move_needs_approval,
    mail_draft_reply_prompt_text,
    mail_inbox_triage_prompt_text,
    mailboxes_resource_tool,
)
from apple_mail_mcp.tools import create_server as create_mail_server
from apple_mail_mcp.tools import (
    mail_archive_thread as _mail_archive_thread,
)
from apple_mail_mcp.tools import (
    mail_compose_draft as _mail_compose_draft,
)
from apple_mail_mcp.tools import (
    mail_delete_message as _mail_delete_message,
)
from apple_mail_mcp.tools import (
    mail_forward_message as _mail_forward_message,
)
from apple_mail_mcp.tools import (
    mail_get_message as _mail_get_message,
)
from apple_mail_mcp.tools import (
    mail_get_thread as _mail_get_thread,
)
from apple_mail_mcp.tools import (
    mail_health as _mail_health,
)
from apple_mail_mcp.tools import (
    mail_list_mailboxes as _mail_list_mailboxes,
)
from apple_mail_mcp.tools import (
    mail_mark_message as _mail_mark_message,
)
from apple_mail_mcp.tools import (
    mail_move_message as _mail_move_message,
)
from apple_mail_mcp.tools import (
    mail_reply_latest_in_thread as _mail_reply_latest_in_thread,
)
from apple_mail_mcp.tools import (
    mail_reply_message as _mail_reply_message,
)
from apple_mail_mcp.tools import (
    mail_save_attachments as _mail_save_attachments,
)
from apple_mail_mcp.tools import (
    mail_search_messages as _mail_search_messages,
)
from apple_mail_mcp.tools import (
    mail_send_message as _mail_send_message,
)
from apple_maps_mcp.models import DirectionsResponse, PlaceSearchResponse
from apple_maps_mcp.models import ErrorResponse as MapsErrorResponse
from apple_maps_mcp.tools import (
    maps_build_maps_link,
    maps_get_directions,
    maps_health,
    maps_open_directions_in_maps,
    maps_plan_route_prompt,
    maps_search_places,
    maps_status_resource,
)
from apple_maps_mcp.tools import (
    maps_permission_guide as standalone_maps_permission_guide,
)
from apple_maps_mcp.tools import mcp as maps_server
from apple_mcp_common.confirmation import ConfirmationError
from apple_mcp_common.discovery import ToolSearchMetadata, install_search_first_discovery
from apple_mcp_common.lazy_tools import LazyTool
from apple_mcp_common.phone_matching import same_email, same_phone
from apple_mcp_common.prompt_tools import render_messages
from apple_mcp_common.runtime import client_answers_forms, mcp_log_level, notify_resource_updated, notify_resources_changed, python_log_level, require_loopback_host
from apple_mcp_common.safety import untrusted_content_note
from apple_mcp_common.server import AppleMCPServer
from apple_messages_mcp import permissions as messages_permissions
from apple_messages_mcp.models import (
    ConversationListResponse,
    ConversationResponse,
    MessageResponse,
    MessageSearchResponse,
    SendResponse,
)
from apple_messages_mcp.models import ErrorResponse as MessagesErrorResponse
from apple_messages_mcp.models import ToolError as MessagesToolError
from apple_messages_mcp.tools import mcp as messages_server
from apple_messages_mcp.tools import (
    messages_conversation_resource,
    messages_draft_reply_prompt,
    messages_health,
    messages_list_attachments,
    messages_mark_conversation_read,
    messages_recent_resource,
    messages_reply_in_conversation,
    messages_send_message,
    messages_summarize_thread_prompt,
    messages_triage_unread_prompt,
)
from apple_messages_mcp.tools import (
    messages_get_conversation as _messages_get_conversation,
)
from apple_messages_mcp.tools import (
    messages_get_message as _messages_get_message,
)
from apple_messages_mcp.tools import (
    messages_list_conversations as _messages_list_conversations,
)
from apple_messages_mcp.tools import (
    messages_search_messages as _messages_search_messages,
)
from apple_messages_mcp.tools import (
    messages_send_attachment as _messages_send_attachment,
)
from apple_notes_mcp import config as notes_config
from apple_notes_mcp import permissions as notes_permissions
from apple_notes_mcp.models import ErrorResponse as NotesErrorResponse
from apple_notes_mcp.models import NoteResponse as NotesNoteResponse
from apple_notes_mcp.models import ToolError as NotesToolError
from apple_notes_mcp.tools import mcp as notes_server
from apple_notes_mcp.tools import (
    notes_append_to_note as _notes_append_to_note,
)
from apple_notes_mcp.tools import (
    notes_cleanup_prompt,
    notes_create_folder,
    notes_create_from_conversation_prompt,
    notes_create_note,
    notes_delete_folder,
    notes_delete_note,
    notes_find_reference_prompt,
    notes_folders_resource,
    notes_get_note,
    notes_health,
    notes_list_accounts,
    notes_list_attachments,
    notes_list_folders,
    notes_list_notes,
    notes_move_note,
    notes_note_resource,
    notes_organize_topic_prompt,
    notes_recent_resource,
    notes_rename_folder,
    notes_search_notes,
    notes_update_note,
)
from apple_reminders_mcp import config as reminders_config
from apple_reminders_mcp import permissions as reminders_permissions
from apple_reminders_mcp.models import DeleteReminderListResponse, ReminderListMutationResponse
from apple_reminders_mcp.models import ErrorResponse as RemindersErrorResponse
from apple_reminders_mcp.models import ReminderResponse as RemindersReminderResponse
from apple_reminders_mcp.models import ToolError as RemindersToolError
from apple_reminders_mcp.tools import mcp as reminders_server
from apple_reminders_mcp.tools import (
    reminders_complete_reminder,
    reminders_create_reminder,
    reminders_delete_reminder,
    reminders_get_reminder,
    reminders_health,
    reminders_inbox_triage_prompt,
    reminders_list_lists,
    reminders_list_reminders,
    reminders_lists_resource,
    reminders_plan_today_prompt,
    reminders_today_resource,
    reminders_uncomplete_reminder,
    reminders_update_reminder,
)
from apple_reminders_mcp.tools import (
    reminders_create_list as _reminders_create_list,
)
from apple_reminders_mcp.tools import (
    reminders_delete_list as _reminders_delete_list,
)
from apple_reminders_mcp.tools import (
    reminders_permission_guide as standalone_reminders_permission_guide,
)
from apple_shortcuts_mcp.models import ErrorResponse as ShortcutsErrorResponse
from apple_shortcuts_mcp.tools import mcp as shortcuts_server
from apple_shortcuts_mcp.tools import (
    shortcuts_all_resource,
    shortcuts_choose_and_run_prompt,
    shortcuts_folder_resource,
    shortcuts_follow_up_prompt,
    shortcuts_health,
    shortcuts_list_folders,
    shortcuts_list_shortcuts,
    shortcuts_run_shortcut,
    shortcuts_run_with_input_prompt,
    shortcuts_view_shortcut,
)
from apple_system_mcp.models import ErrorResponse as SystemErrorResponse
from apple_system_mcp.models import FocusStatusResponse, GuiActionResponse, GuiMenuItemsResponse, OpenAppResponse, SettingMutationResponse, SystemContextResponse
from apple_system_mcp.tools import mcp as system_server
from apple_system_mcp.tools import (
    system_applications_resource,
    system_capture_context_prompt,
    system_context_resource,
    system_get_accessibility_settings,
    system_get_appearance_settings,
    system_get_battery,
    system_get_clipboard,
    system_get_context_snapshot,
    system_get_device_info,
    system_get_dock_settings,
    system_get_finder_settings,
    system_get_focus_status,
    system_get_frontmost_app,
    system_get_settings_snapshot,
    system_gui_choose_popup_value,
    system_gui_click_button,
    system_gui_click_menu_path,
    system_gui_list_menu_bar_items,
    system_gui_press_keys,
    system_gui_type_text,
    system_health,
    system_list_running_apps,
    system_list_settings_domains,
    system_open_application,
    system_read_preference_domain,
    system_set_appearance_mode,
    system_set_clipboard,
    system_set_dock_autohide,
    system_set_dock_show_recents,
    system_set_finder_path_bar,
    system_set_finder_status_bar,
    system_set_increase_contrast,
    system_set_reduce_motion,
    system_set_reduce_transparency,
    system_set_show_all_extensions,
    system_set_show_hidden_files,
    system_settings_resource,
    system_show_notification,
    system_status,
    system_status_resource,
)
from apple_system_mcp.tools import (
    system_permission_guide as standalone_system_permission_guide,
)

_RECIPIENT_DESCRIPTION = "Who to contact: a contact name (resolved through Contacts and checked for duplicates), a phone number, or an email address."
_PREFERRED_CHANNEL_DESCRIPTION = "Optional channel override: messages, mail, or auto. Omit to use the contact's saved routing, then the assistant default."
_COMMUNICATION_TEXT_DESCRIPTION = "Message text, or the email body when the communication routes through Mail."
_SUBJECT_DESCRIPTION = "Email subject; used only when the communication routes through Mail."
_ATTACHMENTS_DESCRIPTION = "Absolute local file paths to attach. Messages accepts one regular file per send from APPLE_MESSAGES_MCP_ALLOWED_ROOTS and disables attachments when unset; Mail accepts several from APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT."
_FROM_ACCOUNT_DESCRIPTION = "Mail account to send from when routed through Mail. Omit to use the saved default Mail account. To write from the account this person already mails, use the account on their messages in mail_search_messages."
_MAIL_MESSAGE_ID_DESCRIPTION = "Mail message_id returned by mail_search_messages, mail_get_message, or mail_get_thread."
_ARCHIVE_MAILBOX_DESCRIPTION = "Mailbox to archive into. Omit to use the saved default archive mailbox, or the archive mailbox of the message's own account when no default is saved."
_ARCHIVE_ACCOUNT_DESCRIPTION = "Mail account that holds the archive mailbox. Omit to use the saved default archive account, or the message's own account when no default is saved."
_REMINDER_TITLE_DESCRIPTION = "Reminder title."
_DUE_DATE_DESCRIPTION = "Optional due date as an ISO 8601 date or datetime, for example 2026-04-07 or 2026-04-07T17:00:00-05:00."
_REMINDER_NOTES_DESCRIPTION = "Optional notes stored on the reminder."
_REMINDER_LIST_ID_DESCRIPTION = "Reminder list, by name or by list_id from reminders_list_lists. Omit to use the saved default reminder list."
_PRIORITY_DESCRIPTION = "Apple Reminders priority: 0 none, 1-4 high, 5 medium, 6-9 low."
_NOTE_TITLE_DESCRIPTION = "Note title. Titles containing 'digest' default to the saved digest folder."
_NOTE_BODY_TEXT_DESCRIPTION = "Plain-text note body. Ignored when body_html is given."
_NOTE_BODY_HTML_DESCRIPTION = "HTML note body. Takes precedence over body_text."
_NOTES_FOLDER_ID_DESCRIPTION = "Notes folder_id from notes_list_folders. Omit to use the saved default notes folder."
_NOTE_TAGS_DESCRIPTION = "Optional tags to add to the note, without the leading #."
_FOLLOW_UP_DUE_DATE_DESCRIPTION = "Optional reminder due date as an ISO 8601 date or datetime."
_FOLLOW_UP_REMINDER_TITLE_DESCRIPTION = "Reminder title. Defaults to 'Follow up: <subject or sender>'."
_FOLLOW_UP_NOTE_TITLE_DESCRIPTION = "Note title. Defaults to 'Mail: <subject or sender>'."
_CREATE_REMINDER_DESCRIPTION = "Create a follow-up reminder in the default reminder list."
_CREATE_NOTE_DESCRIPTION = "Create an archival note with the email content in the default notes folder."
_SUGGEST_QUERY_DESCRIPTION = "Optional text to filter suggestions by. Omit to list the first available values."
_SUGGEST_LIMIT_DESCRIPTION = "Maximum number of suggestions to return (1 or more)."
_APPLICATION_DESCRIPTION = (
    "Application name as shown in Finder, for example Safari. Provide application or bundle_id; "
    "the app's bundle id must be listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS."
)
_BUNDLE_ID_DESCRIPTION = (
    "Application bundle identifier, for example com.apple.Safari. Takes the place of application. "
    "Provide application or bundle_id; it must be listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS."
)
_GUI_APPLICATION_DESCRIPTION = (
    "Running application to target by name, for example TextEdit. Every action requires application or bundle_id, "
    "APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, per-action confirmation, and the app's bundle id in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS."
)
_GUI_BUNDLE_ID_DESCRIPTION = (
    "Running application to target by bundle identifier, for example com.apple.TextEdit. Takes precedence over application. "
    "Every action requires application or bundle_id, APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, per-action confirmation, and listing in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS."
)
_FILE_PATH_DESCRIPTION = "Absolute path, or a path starting with ~, inside the Apple Files allowed roots (see files_list_allowed_roots)."
_PREFERENCE_VALUE_DESCRIPTION = "Omit to keep the current value."
_MAIL_QUERY_DESCRIPTION = "Apple Mail search text for the highlights section; '*' matches recent messages."
_MAIL_LIMIT_DESCRIPTION = "Maximum number of Mail highlights to include (1 or more). Unread mail comes first, from every account that has any."

SERVER_INSTRUCTIONS = (
    "Use this server for Apple apps. "
    + untrusted_content_note("Anything read here, from mail to files and the clipboard,")
    + " Use apple_health for diagnostics and apple_get_health_data for Health exports. "
    "When no tool here can do something, look for one of the user's shortcuts that can. "
    "Report exported_at for Health and captured_at for apple_get_home because snapshots can be stale. "
    "Only use apple_control_music when the user asks to change playback. "
    "Look people up in Contacts before using Messages or Mail, and ask if several match. "
    "Ask once if text or email is unclear. "
    "If the date, time, length or title of an event is unclear, ask before creating or changing it. "
    "Use Files for local documents and attachments. "
    "Send dated tasks to Reminders, blocks of time to Calendar and reference material to Notes. "
    "Search results and briefings hold only mail subjects. Open a mail before saying what it wants. "
    "When an error says an outcome is unknown, check state before trying again. "
    "If a setting blocks an action, tell the user which one and stop. Never look for a way around it."
)

mcp = AppleToolsServer(
    "Apple Tools MCP",
    title="Apple Tools",
    description="Use Apple apps on macOS, including Mail, Calendar, Photos, Music, Health exports and Home snapshots.",
    folder="Apple-Tools-MCP",
    env_prefix="APPLE_AGENT_MCP",
    instructions=SERVER_INSTRUCTIONS,
    version=load_settings().version,
    schemas=Path(__file__).with_name("tool_schemas.json"),
)


class MessageInputRequest(BaseModel):
    recipient: str
    text: str


class EventInputRequest(BaseModel):
    title: str
    start_iso: str
    end_iso: str
    calendar_id: str
    notes: str | None = None
    location: str | None = None
    all_day: bool = False


_NOT_ASKED = AcceptedElicitation[Any].model_construct(data=None)


def _to_jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if is_dataclass(value):
        return asdict(value)
    if hasattr(value, "__dict__"):
        return {
            str(key): _to_jsonable(item)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
    if isinstance(value, list):
        return [_to_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _to_jsonable(item) for key, item in value.items()}
    return value


def _load_json_resource(resource_text: str) -> dict[str, Any]:
    try:
        payload = json.loads(resource_text)
    except json.JSONDecodeError:
        return {"ok": False, "message": "Resource returned invalid JSON."}
    return payload if isinstance(payload, dict) else {"ok": False, "message": "Resource returned a non-object payload."}


def _error_payload(exc: Exception) -> dict[str, Any]:
    return {"ok": False, "error_code": exc.__class__.__name__, "message": str(exc)}


def _safe_resource_call(loader: Callable[[], str]) -> dict[str, Any]:
    try:
        return _load_json_resource(loader())
    except Exception as exc:
        return _error_payload(exc)


# Enough to read the slow apps (Mail, Notes and Files) beside the quick ones.
_READERS = 4


def _read_together(sources: dict[str, Callable[[], Any]]) -> dict[str, Any]:
    """Read independent sources at the same time. A source that raises gives an error payload.

    Each name starts with an app. Sources of one app are read one after another, because an app
    that several scripts control at once gets slow or fails. List the slowest apps first.
    """
    apps: dict[str, list[str]] = {}
    for name in sources:
        apps.setdefault(name.split("_", 1)[0], []).append(name)

    def read(name: str) -> Any:
        try:
            return sources[name]()
        except Exception as exc:
            return _error_payload(exc)

    with ThreadPoolExecutor(max_workers=_READERS) as pool:
        parts = pool.map(lambda names: {name: read(name) for name in names}, apps.values())
        return {name: result for part in parts for name, result in part.items()}


def _coerce_int_arg(name: str, value: int | str, *, minimum: int | None = None) -> int:
    try:
        normalized = int(str(value).strip()) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if minimum is not None and normalized < minimum:
        comparator = "greater than zero" if minimum == 1 else f"at least {minimum}"
        raise ValueError(f"{name} must be {comparator}")
    return normalized


def _apple_error_response(error_code: str, message: str, suggestion: str | None = None) -> AppleErrorResponse:
    return AppleErrorResponse(error=AppleToolError(error_code=error_code, message=message, suggestion=suggestion))


def _state_path() -> Path:
    return Path(load_settings().state_file).expanduser()


def _get_preferences() -> AssistantPreferences:
    return load_preferences(_state_path())


def _save_preferences(preferences: AssistantPreferences) -> AssistantPreferences:
    return save_preferences(_state_path(), preferences)


def _history_path() -> Path:
    return _state_path().with_name("actions.json")


def _get_action_history() -> list[AssistantActionRecord]:
    actions = load_action_history(_history_path())
    for action in actions:
        if action.action_type == "archive_message" and action.undo_status != "undone":
            action.undo_supported = False
            action.undo_status = "not_supported"
            action.undo_tool = None
            action.undo_arguments = None
    return actions


def _save_action_history(actions: list[AssistantActionRecord]) -> list[AssistantActionRecord]:
    return save_action_history(_history_path(), actions[:100])


def _has_control_characters(value: str) -> bool:
    return any(ord(char) < 32 or ord(char) == 127 or char in {"\u2028", "\u2029"} for char in value)


def _action_visible_under_current_permissions(action: AssistantActionRecord) -> bool:
    result = action.result if isinstance(action.result, dict) else {}
    if action.action_type == "create_reminder":
        raw_reminder = result.get("reminder")
        reminder_meta: dict[str, Any] = raw_reminder if isinstance(raw_reminder, dict) else {}
        list_name = result.get("list_name") or reminder_meta.get("list_name")
        settings = reminders_config.load_settings()
        if settings.allowed_lists and (not isinstance(list_name, str) or list_name not in settings.allowed_lists):
            return False
        try:
            reminders_permissions.ensure_action_allowed("reminders_list_reminders", list_name if isinstance(list_name, str) else None)
        except reminders_permissions.SafetyError:
            return False
        return True
    if action.action_type == "create_note":
        raw_note = result.get("note")
        note_meta: dict[str, Any] = raw_note if isinstance(raw_note, dict) else {}
        account_name = result.get("account_name") or note_meta.get("account_name")
        folder_name = result.get("folder_name") or note_meta.get("folder_name")
        settings = notes_config.load_settings()
        if settings.allowed_accounts and (not isinstance(account_name, str) or account_name not in settings.allowed_accounts):
            return False
        if settings.allowed_folders and (not isinstance(folder_name, str) or folder_name not in settings.allowed_folders):
            return False
        try:
            notes_permissions.ensure_action_allowed(
                "notes_list_notes",
                account_name=account_name if isinstance(account_name, str) else None,
                folder_name=folder_name if isinstance(folder_name, str) else None,
            )
        except notes_permissions.SafetyError:
            return False
        return True
    if action.action_type == "archive_message" or (action.action_type == "send_communication" and result.get("channel") == "mail"):
        try:
            mail_permissions.ensure_tool_allowed(mail_config.load_settings().safety_profile, "mail_get_message")
        except mail_permissions.SafetyPolicyError:
            return False
        return True
    if action.action_type == "send_communication" and result.get("channel") == "messages":
        try:
            messages_permissions.ensure_action_allowed("messages_list_conversations")
        except messages_permissions.SafetyError:
            return False
        return True
    return True


def _record_action(
    action_type: str,
    summary: str,
    *,
    undo_supported: bool,
    undo_tool: str | None = None,
    undo_arguments: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
) -> AssistantActionRecord:
    action = AssistantActionRecord(
        action_id=str(uuid4()),
        action_type=action_type,
        created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        summary=summary,
        undo_supported=undo_supported,
        undo_status="available" if undo_supported else "not_supported",
        undo_tool=undo_tool,
        undo_arguments=undo_arguments,
        result=sanitize_action_result(result),
    )
    with locked_state_file(_history_path()):
        actions = _get_action_history()
        actions.insert(0, action)
        _save_action_history(actions)
    return action


def _history_warning(outcome: str, exc: StateStoreError) -> str:
    return (
        f"{outcome} Action history was not updated, so apple_list_recent_actions and apple_undo_action "
        f"won't reflect this ({exc.error_code}): {exc.message} Repair that file so later actions are recorded."
    )


def _record_finished_action(outcome: str, action_type: str, summary: str, **details: Any) -> tuple[str | None, list[str]]:
    """Record an action that already happened, returning its id and any warnings.

    A history failure can't be an error here: the caller would read it as a failed
    action and repeat it, which sends a real message twice.
    """
    try:
        return _record_action(action_type, summary, **details).action_id, []
    except StateStoreError as exc:
        return None, [_history_warning(outcome, exc)]


def _update_action_record(updated_action: AssistantActionRecord) -> AssistantActionRecord:
    sanitized_action = sanitize_action_record(updated_action)
    with locked_state_file(_history_path()):
        actions = _get_action_history()
        for index, action in enumerate(actions):
            if action.action_id == sanitized_action.action_id:
                actions[index] = sanitized_action
                _save_action_history(actions)
                return sanitized_action
    raise StateStoreError(
        "ACTION_NOT_FOUND",
        f"Assistant action '{sanitized_action.action_id}' was not found in history.",
        "Call apple_list_recent_actions to inspect the available action ids.",
    )


def _pick_archive_mailbox(account: str | None = None) -> tuple[str | None, str | None]:
    response = mail_list_mailboxes(account=account)
    if isinstance(response, MailErrorResponse):
        return None, None
    exact_names = ("archive", "all archive", "archives")
    fallback: tuple[str | None, str | None] = (None, None)
    for mailbox in response.mailboxes:
        if account is not None and mailbox.account != account:
            continue
        normalized = mailbox.name.strip().lower()
        if normalized in exact_names:
            return mailbox.name, mailbox.account
        if fallback == (None, None) and "archive" in normalized:
            fallback = (mailbox.name, mailbox.account)
    return fallback


def _pick_default_calendar() -> tuple[str | None, str | None]:
    response = calendar_list_calendars()
    if isinstance(response, CalendarErrorResponse):
        return None, None
    preferred = []
    fallback = []
    for calendar in response.calendars:
        if calendar.writable is False:
            continue
        normalized = calendar.name.strip().lower()
        target = fallback
        if "holiday" not in normalized and "birthday" not in normalized:
            target = preferred
        target.append(calendar)
    pool = preferred or fallback
    if not pool:
        return None, None
    chosen = pool[0]
    return chosen.calendar_id, chosen.name


def _pick_default_reminder_list() -> tuple[str | None, str | None]:
    response = reminders_list_lists()
    if isinstance(response, RemindersErrorResponse):
        return None, None
    preferred_names = ("general", "reminders")
    for reminder_list in response.lists:
        if reminder_list.title.strip().lower() in preferred_names:
            return reminder_list.list_id, reminder_list.title
    if not response.lists:
        return None, None
    return response.lists[0].list_id, response.lists[0].title


def _pick_default_notes_folder() -> tuple[str | None, str | None, str | None]:
    response = notes_list_folders(limit=100, offset=0)
    if isinstance(response, NotesErrorResponse):
        return None, None, None
    preferred_names = ("notes", "general")
    for folder in response.folders:
        if folder.name.strip().lower() in preferred_names:
            return folder.folder_id, folder.name, folder.account_name
    if not response.folders:
        return None, None, None
    chosen = response.folders[0]
    return chosen.folder_id, chosen.name, chosen.account_name


_FOLDER_PAGE_SIZE = 100
_FOLDER_PAGE_LIMIT = 20


def _all_notes_folders() -> tuple[list[Any], NotesErrorResponse | None]:
    """Every Notes folder, read a page at a time, and the error that cut the listing short, if any."""
    folders: list[Any] = []
    for page in range(_FOLDER_PAGE_LIMIT):
        response = notes_list_folders(limit=_FOLDER_PAGE_SIZE, offset=page * _FOLDER_PAGE_SIZE)
        if isinstance(response, NotesErrorResponse):
            return folders, response
        folders.extend(response.folders)
        if len(response.folders) < _FOLDER_PAGE_SIZE:
            break
    return folders, None


def _find_digest_folder(
    folder_name: str | None = None, account_name: str | None = None,
) -> tuple[tuple[str | None, str | None, str | None], NotesErrorResponse | None]:
    """Find the digest folder, and say whether the search could see every folder.

    The folder asked for by name wins, else one named Digests or Digest. With
    ``account_name`` only that account's folders are considered, so a folder in
    another account is never adopted for it. Accounts are compared without
    regard to case, as Notes does: "icloud" names the iCloud account.
    """
    listed, error = _all_notes_folders()
    wanted_account = account_name.strip().casefold() if account_name else None
    folders = [folder for folder in listed if wanted_account in (None, (folder.account_name or "").strip().casefold())]
    requested = (folder_name or "").strip().lower()
    for names in ((requested,) if requested else (), ("digests", "digest")):
        for folder in folders:
            if folder.name.strip().lower() in names:
                return (folder.folder_id, folder.name, folder.account_name), None
    return (None, None, None), error


def _pick_digest_folder(folder_name: str | None = None, account_name: str | None = None) -> tuple[str | None, str | None, str | None]:
    return _find_digest_folder(folder_name, account_name)[0]


def _default_notes_account_name(preferences: AssistantPreferences) -> str | None:
    if preferences.default_digest_account_name:
        return preferences.default_digest_account_name
    if preferences.default_notes_account_name:
        return preferences.default_notes_account_name
    response = notes_list_accounts()
    if isinstance(response, NotesErrorResponse) or not response.accounts:
        return None
    for account in response.accounts:
        if getattr(account, "upgraded", True):
            return account.name
    return response.accounts[0].name


def _detect_preferences(base: AssistantPreferences | None = None, *, domains: tuple[str, ...] = ("mail", "calendar", "reminders", "notes")) -> tuple[AssistantPreferences, list[str]]:
    current = base or _get_preferences()
    detected: list[str] = []
    updates: dict[str, Any] = {}

    if "mail" in domains:
        archive_mailbox, archive_account = _pick_archive_mailbox(account=current.default_archive_account)
        if archive_mailbox and current.default_archive_mailbox is None:
            updates["default_archive_mailbox"] = archive_mailbox
            detected.append(f"archive mailbox -> {archive_account} / {archive_mailbox}" if archive_account else f"archive mailbox -> {archive_mailbox}")
        if archive_account and current.default_archive_account is None:
            updates["default_archive_account"] = archive_account
        if archive_account and current.default_mail_account is None:
            updates["default_mail_account"] = archive_account
            detected.append(f"default mail account -> {archive_account}")

    if "calendar" in domains:
        calendar_id, calendar_name = _pick_default_calendar()
        if calendar_id and current.default_calendar_id is None:
            updates["default_calendar_id"] = calendar_id
            updates["default_calendar_name"] = calendar_name
            detected.append(f"default calendar -> {calendar_name}")

    if "reminders" in domains:
        reminder_list_id, reminder_list_name = _pick_default_reminder_list()
        if reminder_list_id and current.default_reminder_list_id is None:
            updates["default_reminder_list_id"] = reminder_list_id
            updates["default_reminder_list_name"] = reminder_list_name
            detected.append(f"default reminders list -> {reminder_list_name}")

    if "notes" in domains:
        notes_folder_id, notes_folder_name, notes_account_name = _pick_default_notes_folder()
        if notes_folder_id and current.default_notes_folder_id is None:
            updates["default_notes_folder_id"] = notes_folder_id
            updates["default_notes_folder_name"] = notes_folder_name
            updates["default_notes_account_name"] = notes_account_name
            label = f"{notes_account_name} / {notes_folder_name}" if notes_account_name else str(notes_folder_name)
            detected.append(f"default notes folder -> {label}")

        digest_folder_id, digest_folder_name, digest_account_name = _pick_digest_folder()
        if digest_folder_id and current.default_digest_folder_id is None:
            updates["default_digest_folder_id"] = digest_folder_id
            updates["default_digest_folder_name"] = digest_folder_name
            updates["default_digest_account_name"] = digest_account_name
            label = f"{digest_account_name} / {digest_folder_name}" if digest_account_name else str(digest_folder_name)
            detected.append(f"default digest folder -> {label}")

    return current.model_copy(update=updates), detected


def _pick_message_target_from_contact(contact: Any, preferences: AssistantPreferences) -> tuple[str | None, str | None]:
    contact_preference = preferences.contact_preferences.get(getattr(contact, "contact_id", ""))
    preferred_message_channel = contact_preference.preferred_message_channel if contact_preference is not None else preferences.preferred_message_channel
    preferred_message_target = contact_preference.preferred_message_target if contact_preference is not None else None
    if preferred_message_target:
        # Contacts may have reformatted the number since it was saved here.
        for phone in getattr(contact, "phones", []):
            if same_phone(phone.value, preferred_message_target):
                return "phone", phone.value
        for email in getattr(contact, "emails", []):
            if same_email(email.value, preferred_message_target):
                return "email", email.value
    if preferred_message_channel == "email" and getattr(contact, "emails", []):
        return "email", contact.emails[0].value
    if preferred_message_channel == "phone" and getattr(contact, "phones", []):
        return "phone", contact.phones[0].value
    if getattr(contact, "phones", []):
        return "phone", contact.phones[0].value
    if getattr(contact, "emails", []):
        return "email", contact.emails[0].value
    return None, None


def _resolve_archive_target(
    preferences: AssistantPreferences,
    message_account: str | None,
    archive_mailbox: str | None = None,
    archive_account: str | None = None,
) -> tuple[tuple[str, str | None], AppleErrorResponse | None]:
    # A saved mailbox belongs to its saved account, not to an account override.
    use_default_mailbox = archive_account is None or archive_account == preferences.default_archive_account
    target_mailbox = archive_mailbox or (preferences.default_archive_mailbox if use_default_mailbox else None)
    target_account = archive_account or preferences.default_archive_account
    if not target_mailbox:
        # Not saved as a default: it is right for this message's account only.
        target_mailbox, target_account = _pick_archive_mailbox(account=target_account or message_account)
    if not target_mailbox:
        return (
            ("", target_account),
            _apple_error_response(
                "ARCHIVE_MAILBOX_NOT_FOUND",
                "Could not determine an Archive mailbox.",
                "Set default_archive_mailbox or pass archive_mailbox explicitly.",
            ),
        )
    return (target_mailbox, target_account), None


def _plan_archive(
    message_id: str, archive_mailbox: str | None, archive_account: str | None,
) -> tuple[MailMessageRecord, str, str | None] | AppleErrorResponse:
    """The message and destination of an archive, or the error the move would give, for the preview and the archive alike."""
    preferences = _get_preferences()
    message = mail_get_message(message_id)
    if isinstance(message, MailErrorResponse):
        return _apple_error_response(message.error_code, message.message, message.suggestion)
    resolved, error = _resolve_archive_target(preferences, message.account, archive_mailbox=archive_mailbox, archive_account=archive_account)
    if error is not None:
        return error
    target_mailbox, target_account = resolved
    settings = mail_config.load_settings()
    try:
        mail_permissions.ensure_tool_allowed(settings.safety_profile, "mail_move_message")
        _ensure_not_outbox(settings, target_mailbox)
        _move_needs_approval(settings, target_mailbox)  # raises when this client cannot show the form
    except mail_permissions.SafetyPolicyError as exc:
        return _apple_error_response("SAFETY_POLICY_BLOCK", str(exc), exc.suggestion)
    except ConfirmationError as exc:
        return _apple_error_response(exc.code, str(exc), exc.suggestion)
    return message, target_mailbox, target_account


def _resolve_reminder_target(
    preferences: AssistantPreferences,
    list_id: str | None = None,
    *,
    persist: bool = True,
) -> tuple[tuple[str, AssistantPreferences], AppleErrorResponse | None]:
    effective_list_id = list_id or preferences.default_reminder_list_id
    updated_preferences = preferences
    if not effective_list_id:
        detected_preferences, detected = _detect_preferences(preferences, domains=("reminders",))
        updated_preferences = detected_preferences if detected else preferences
        if persist and detected:
            updated_preferences = _save_preferences(updated_preferences)
        effective_list_id = updated_preferences.default_reminder_list_id
    if not effective_list_id:
        return (
            ("", updated_preferences),
            _apple_error_response(
                "DEFAULT_REMINDER_LIST_MISSING",
                "No default reminder list is configured.",
                "Call apple_detect_defaults, set default_reminder_list_id, or pass list_id explicitly.",
            ),
        )
    return (effective_list_id, updated_preferences), None


def _resolve_notes_target(
    preferences: AssistantPreferences,
    folder_id: str | None = None,
    prefer_digest_folder: bool = False,
    *,
    persist: bool = True,
) -> tuple[tuple[str, AssistantPreferences], AppleErrorResponse | None]:
    preferred_folder_id = preferences.default_digest_folder_id if prefer_digest_folder else preferences.default_notes_folder_id
    effective_folder_id = folder_id or preferred_folder_id
    updated_preferences = preferences
    if not effective_folder_id:
        detected_preferences, detected = _detect_preferences(preferences, domains=("notes",))
        updated_preferences = detected_preferences if detected else preferences
        if persist and detected:
            updated_preferences = _save_preferences(updated_preferences)
        effective_folder_id = updated_preferences.default_digest_folder_id if prefer_digest_folder else updated_preferences.default_notes_folder_id
    if not effective_folder_id:
        return (
            ("", updated_preferences),
            _apple_error_response(
                "DEFAULT_NOTES_FOLDER_MISSING" if not prefer_digest_folder else "DEFAULT_DIGEST_FOLDER_MISSING",
                "No default notes folder is configured." if not prefer_digest_folder else "No default digest folder is configured.",
                "Call apple_detect_defaults, set the appropriate folder preference, or pass folder_id explicitly.",
            ),
        )
    return (effective_folder_id, updated_preferences), None


def _maps_unavailable_error() -> AppleErrorResponse | None:
    health = maps_health()
    if isinstance(health, MapsErrorResponse):
        return _apple_error_response(health.error.error_code, health.error.message, health.error.suggestion)
    if not getattr(health, "ok", False):
        return _apple_error_response("MAPS_UNAVAILABLE", "Apple Maps MCP is not available.", "Check the Maps MCP server and retry.")
    if not getattr(health, "helper_available", False):
        return _apple_error_response(
            "MAPS_HELPER_UNAVAILABLE",
            "Apple Maps helper is unavailable, so native place search and routing cannot run.",
            "Call maps_health, fix the helper compilation issue, and retry without using non-Apple fallback data.",
        )
    return None


def _matching_duplicate_groups(query: str, contact_ids: set[str] | None = None, merge_candidates_only: bool = False) -> DuplicateContactListResponse | ContactsErrorResponse:
    response = contacts_suggest_merge_candidates(query=query) if merge_candidates_only else contacts_find_duplicates()
    if isinstance(response, ContactsErrorResponse):
        return response
    normalized_query = query.strip().lower()
    groups = []
    for group in response.groups:
        group_contact_ids = {contact.contact_id for contact in group.contacts}
        if contact_ids is not None and group_contact_ids.isdisjoint(contact_ids):
            continue
        if any(normalized_query in contact.name.lower() for contact in group.contacts) or any(
            normalized_query in evidence.value.lower() for evidence in group.evidence
        ):
            groups.append(group)
    return DuplicateContactListResponse(groups=groups, count=len(groups))


def _blocking_duplicate_groups(query: str, contacts: list[Any]) -> list[Any]:
    """Duplicate groups that leave more than one plausible person for the query.

    Contacts that only share a name word, like two people called John, block
    when the query fits more than one of them. merge_recommended is not enough
    here: it is false for John Smith and John Smith Jr.
    """
    response = _matching_duplicate_groups(query, {contact.contact_id for contact in contacts})
    if isinstance(response, ContactsErrorResponse):
        return []

    def words(name: str) -> set[str]:
        return set(re.findall(r"\w+", name.casefold()))

    return [
        group
        for group in response.groups
        if any(evidence.kind != "nickname" for evidence in group.evidence)
        or sum(words(query) <= words(contact.name) for contact in group.contacts) > 1
    ]


def _resolve_contact_for_communication(recipient: str) -> tuple[Any | None, AppleErrorResponse | None]:
    if _looks_like_message_address(recipient):
        return None, None
    search_result = contacts_search_contacts(query=recipient, limit=10)
    if isinstance(search_result, ContactsErrorResponse):
        return None, _apple_error_response(
            search_result.error.error_code,
            search_result.error.message,
            search_result.error.suggestion,
        )
    if search_result.count == 0:
        return None, _apple_error_response(
            "CONTACT_NOT_FOUND",
            f"No contact matched '{recipient}'.",
            "Search contacts first or provide a direct email address or phone number.",
        )
    if _blocking_duplicate_groups(recipient, search_result.contacts):
        return None, _apple_error_response(
            "AMBIGUOUS_CONTACT",
            f"Likely duplicate contacts matched '{recipient}'.",
            "Call apple_find_duplicate_contacts or apple_prepare_unique_contact before sending.",
        )
    exact_matches = [contact for contact in search_result.contacts if contact.name.strip().lower() == recipient.strip().lower()]
    if len(exact_matches) == 1:
        detail = contacts_get_contact(exact_matches[0].contact_id, include_note=False)
        if isinstance(detail, ContactsErrorResponse):
            return None, _apple_error_response(detail.error.error_code, detail.error.message, detail.error.suggestion)
        return detail.contact, None
    if search_result.count > 1:
        return None, _apple_error_response(
            "AMBIGUOUS_CONTACT",
            describe_candidates(recipient, search_result.contacts),
            "Call contacts_search_contacts first, then use a specific contact.",
        )
    try:
        refuse_partial_name(recipient, search_result.contacts[0])
    except ContactsBridgeError as exc:
        return None, _apple_error_response(exc.error_code, exc.message, exc.suggestion)
    detail = contacts_get_contact(search_result.contacts[0].contact_id, include_note=False)
    if isinstance(detail, ContactsErrorResponse):
        return None, _apple_error_response(detail.error.error_code, detail.error.message, detail.error.suggestion)
    return detail.contact, None


def _build_note_html_from_mail(message: MailMessageRecord) -> str:
    lines = [
        f"<div><b>Subject:</b> {html_escape(message.subject)}</div>",
        f"<div><b>From:</b> {html_escape(message.sender)}</div>",
        f"<div><b>Received:</b> {html_escape(message.date_received)}</div>",
    ]
    if message.to:
        lines.append(f"<div><b>To:</b> {html_escape(', '.join(message.to))}</div>")
    if message.cc:
        lines.append(f"<div><b>Cc:</b> {html_escape(', '.join(message.cc))}</div>")
    lines.append("<div><br></div>")
    for line in (message.body_text or "").splitlines() or [""]:
        lines.append(f"<div>{html_escape(line)}</div>" if line else "<div><br></div>")
    return "".join(lines)


async def _notify_apple_resource_updates(ctx: Context | None, *uris: str, list_changed: bool = False) -> None:
    if ctx is None:
        return
    for uri in uris:
        await notify_resource_updated(ctx, uri)
    if list_changed:
        await notify_resources_changed(ctx)


def _health_sources() -> dict[str, Callable[[], Any]]:
    return {
        "mail_health": lambda: _to_jsonable(mail_health()),
        "calendar_health": lambda: _to_jsonable(calendar_health()),
        "reminders_health": lambda: _to_jsonable(reminders_health()),
        "messages_health": lambda: _to_jsonable(messages_health()),
        "contacts_health": lambda: _to_jsonable(contacts_health()),
        "notes_health": lambda: _to_jsonable(notes_health()),
        "shortcuts_health": lambda: _to_jsonable(shortcuts_health()),
        "files_health": lambda: _to_jsonable(files_health()),
        "system_health": lambda: _to_jsonable(system_health()),
        "maps_health": lambda: _to_jsonable(maps_health()),
    }


def _domain_health() -> dict[str, dict[str, Any]]:
    return {name.removesuffix("_health"): health for name, health in _read_together(_health_sources()).items()}


def _mailboxes_resource() -> str:
    return mailboxes_resource_tool(AppleMailBridge())


def _filter_text(values: list[str], query: str | None = None, limit: int = 25) -> list[str]:
    if query:
        needle = query.strip().lower()
        values = [value for value in values if needle in value.lower()]
    deduped: list[str] = []
    for value in values:
        if value not in deduped:
            deduped.append(value)
    return deduped[:limit]


def _guide_from_standalone(guide: dict[str, Any], *extra_notes: str) -> PermissionGuideResponse:
    return PermissionGuideResponse(
        domain=guide["domain"],
        can_prompt_in_app=guide["can_prompt_in_app"],
        requires_manual_system_settings=guide["requires_manual_system_settings"],
        steps=guide["steps"],
        notes=[*guide.get("notes", []), *extra_notes],
    )


def _permission_guide(domain: str) -> PermissionGuideResponse:
    normalized = domain.strip().lower()
    guides = {
        "calendar": _guide_from_standalone(standalone_calendar_permission_guide()),
        "reminders": _guide_from_standalone(standalone_reminders_permission_guide()),
        "messages": PermissionGuideResponse(
            domain="messages",
            can_prompt_in_app=True,
            requires_manual_system_settings=True,
            steps=[
                "Call a Messages send tool to trigger the macOS Automation prompt for Messages.app.",
                "Approve Automation access when prompted.",
                "Grant Full Disk Access manually in System Settings > Privacy & Security > Full Disk Access for history access to chat.db.",
            ],
            notes=["Messages send access and history access are separate permissions.", "Full Disk Access cannot be requested programmatically."],
        ),
        "contacts": _guide_from_standalone(standalone_contacts_permission_guide(), "Contacts lookups can resolve a recipient before sending through Apple Messages."),
        "mail": PermissionGuideResponse(
            domain="mail",
            can_prompt_in_app=True,
            requires_manual_system_settings=False,
            steps=[
                "Call a Mail tool that uses Apple Mail automation.",
                "Approve the macOS Automation prompt for Mail if it appears.",
                "If access was denied before, re-enable it in System Settings > Privacy & Security > Automation.",
            ],
            notes=["Mail access is typically driven by Apple Events automation prompts."],
        ),
        "notes": PermissionGuideResponse(
            domain="notes",
            can_prompt_in_app=True,
            requires_manual_system_settings=False,
            steps=[
                "Call a Notes tool that uses Notes.app automation.",
                "Approve the macOS Automation prompt for Notes if it appears.",
                "If access was denied before, re-enable it in System Settings > Privacy & Security > Automation.",
            ],
            notes=["Notes needs Automation permission."],
        ),
        "shortcuts": PermissionGuideResponse(
            domain="shortcuts",
            can_prompt_in_app=False,
            requires_manual_system_settings=False,
            steps=[
                "Ensure the `shortcuts` CLI is available.",
                "Run a Shortcuts list or run tool.",
            ],
            notes=["Shortcuts typically does not require a separate privacy prompt for basic CLI operations."],
        ),
        "files": PermissionGuideResponse(
            domain="files",
            can_prompt_in_app=False,
            requires_manual_system_settings=False,
            steps=[
                "Use files_list_allowed_roots to inspect the current file access scope.",
                "Restart the MCP with APPLE_FILES_MCP_ALLOWED_ROOTS if you need different root folders, including the local iCloud Drive root when needed.",
                "APPLE_FILES_MCP_SAFETY_MODE defaults to safe_manage. Ask the user before changing it.",
            ],
            notes=["Files access is controlled by environment-scoped roots rather than a macOS privacy prompt."],
        ),
        "system": PermissionGuideResponse.model_validate({"notes": [], **standalone_system_permission_guide(), "domain": "system"}),
        "maps": PermissionGuideResponse.model_validate({"notes": [], **standalone_maps_permission_guide(), "domain": "maps"}),
        "all": PermissionGuideResponse(
            domain="all",
            can_prompt_in_app=True,
            requires_manual_system_settings=True,
            steps=[
                "Use the domain-specific guide for the app you want to authorize.",
                "Grant automation prompts when they appear.",
                "Grant Contacts access if you want to resolve recipients by contact name before messaging.",
                "Grant Full Disk Access manually for Apple Messages history access.",
                "Grant Accessibility manually if you want Apple System GUI fallback tools to operate the frontmost app.",
                "Keep Apple Files roots scoped to the folders the assistant should use.",
            ],
            notes=[
                "Some Apple permissions can be prompted in-app.",
                "Full Disk Access must be granted manually in System Settings.",
                "Accessibility for GUI fallback is also a manual System Settings step.",
            ],
        ),
    }
    return guides.get(normalized, guides["all"])


def mail_health() -> MailHealthResponse:
    return _mail_health()


def mail_list_mailboxes(account: str | None = None) -> MailboxListResponse | MailErrorResponse:
    return _mail_list_mailboxes(account=account)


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
) -> MailMessageSearchResponse | MailErrorResponse:
    return _mail_search_messages(
        query=query,
        mailbox=mailbox,
        unread_only=unread_only,
        limit=limit,
        account=account,
        sender=sender,
        recipient=recipient,
        since=since,
        before=before,
    )


def mail_get_message(message_id: str, body_offset: int | str = 0) -> MailMessageRecord | MailErrorResponse:
    return _mail_get_message(message_id=message_id, body_offset=body_offset)


def mail_save_attachments(message_id: str, names: list[str] | None = None, folder: str | None = None) -> MailAttachmentSaveRecord | MailErrorResponse:
    return _mail_save_attachments(message_id=message_id, names=names, folder=folder)


def mail_get_thread(message_id: str, limit: int | str = 25) -> MailThreadRecord | MailErrorResponse:
    return _mail_get_thread(message_id=message_id, limit=limit)


def mail_compose_draft(
    to: list[str],
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    subject: str = "",
    body: str = "",
    attachments: list[str] | None = None,
    from_account: str | None = None,
) -> MailDraftRecord | MailErrorResponse:
    return _mail_compose_draft(
        to=to,
        cc=cc,
        bcc=bcc,
        subject=subject,
        body=body,
        attachments=attachments,
        from_account=from_account,
    )


def mail_send_message(
    to: list[str],
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    subject: str = "",
    body: str = "",
    attachments: list[str] | None = None,
    from_account: str | None = None,
) -> MailSendRecord | MailErrorResponse:
    return _mail_send_message(
        to=to,
        cc=cc,
        bcc=bcc,
        subject=subject,
        body=body,
        attachments=attachments,
        from_account=from_account,
    )


def mail_reply_message(
    message_id: str,
    body: str,
    reply_all: bool = False,
    from_account: str | None = None,
) -> MailReplyRecord | MailErrorResponse:
    return _mail_reply_message(
        message_id=message_id,
        body=body,
        reply_all=reply_all,
        from_account=from_account,
    )


def mail_forward_message(
    message_id: str,
    to: list[str],
    body: str = "",
    from_account: str | None = None,
) -> MailForwardRecord | MailErrorResponse:
    return _mail_forward_message(
        message_id, to=to, body=body, from_account=from_account
    )


def mail_mark_message(
    message_id: str,
    is_read: bool | None = None,
    is_flagged: bool | None = None,
) -> MailMarkRecord | MailErrorResponse:
    return _mail_mark_message(message_id, is_read=is_read, is_flagged=is_flagged)


def mail_move_message(
    message_id: str,
    target_mailbox: str,
    target_account: str | None = None,
) -> MailMoveRecord | MailErrorResponse:
    return _mail_move_message(message_id, target_mailbox=target_mailbox, target_account=target_account)


def mail_delete_message(message_id: str) -> MailDeleteRecord | MailErrorResponse:
    return _mail_delete_message(message_id)


def mail_reply_latest_in_thread(
    message_id: str,
    body: str,
    reply_all: bool = False,
    from_account: str | None = None,
    limit: int | str = 25,
) -> MailReplyRecord | MailErrorResponse:
    return _mail_reply_latest_in_thread(
        message_id=message_id,
        body=body,
        reply_all=reply_all,
        from_account=from_account,
        limit=limit,
    )


def mail_archive_thread(
    message_id: str,
    archive_mailbox: str = "Archive",
    archive_account: str | None = None,
    limit: int | str = 25,
) -> MailThreadMutationRecord | MailErrorResponse:
    return _mail_archive_thread(
        message_id=message_id,
        archive_mailbox=archive_mailbox,
        archive_account=archive_account,
        limit=limit,
    )


def contacts_create_contact(
    first_name: str,
    last_name: str = "",
    organization: str = "",
    phones: list[ContactMethod] | None = None,
    emails: list[ContactMethod] | None = None,
    note: str = "",
) -> CreateContactResponse | ContactsErrorResponse:
    return _contacts_create_contact(
        first_name=first_name,
        last_name=last_name,
        organization=organization,
        phones=phones,
        emails=emails,
        note=note,
    )


def contacts_update_contact(
    contact_id: str,
    first_name: str = "",
    last_name: str = "",
    organization: str = "",
    phones: list[ContactMethod] | None = None,
    emails: list[ContactMethod] | None = None,
    note: str = "",
) -> ContactResponse | ContactsErrorResponse:
    return _contacts_update_contact(
        contact_id=contact_id,
        first_name=first_name,
        last_name=last_name,
        organization=organization,
        phones=phones,
        emails=emails,
        note=note,
    )


def contacts_delete_contact(contact_id: str) -> DeleteContactResponse | ContactsErrorResponse:
    return _contacts_delete_contact(contact_id)


def notes_append_to_note(
    note_id: str,
    body: Annotated[str, Field(description="Plain text to append to the end of the note.")],
) -> NotesNoteResponse | NotesErrorResponse:
    return _notes_append_to_note(note_id, body_text=body)


def messages_send_attachment(
    recipient: str,
    file_path: str,
    text: str | None = None,
    service_name: str | None = None,
) -> SendResponse | MessagesErrorResponse:
    return _messages_send_attachment(recipient, file_path=file_path, text=text, service_name=service_name)


def reminders_create_list(title: str) -> ReminderListMutationResponse | RemindersErrorResponse:
    return _reminders_create_list(title=title)


def reminders_delete_list(list_id: str) -> DeleteReminderListResponse | RemindersErrorResponse:
    return _reminders_delete_list(list_id=list_id)


@mcp.tool(
    title="Apple Get Preferences",
    description="Read the persisted Apple-Tools assistant defaults and routing preferences.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_get_preferences() -> PreferencesResponse | AppleErrorResponse:
    try:
        return PreferencesResponse(preferences=_get_preferences())
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Detect Defaults",
    description="Read saved defaults without probing apps. Set probe_apps=true to discover and persist missing Mail, Calendar, Reminders, and Notes targets; this may open apps and request macOS permissions.",
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_detect_defaults(probe_apps: Annotated[bool, Field(description="Set true to probe Mail, Calendar, Reminders, and Notes for missing defaults and save what is found; this may open apps and trigger macOS permission prompts. False only reads saved defaults.")] = False) -> PreferencesDetectResponse | AppleErrorResponse:
    try:
        if not probe_apps:
            return PreferencesDetectResponse(preferences=_get_preferences(), detected=[], count=0)
        detected_preferences, detected = _detect_preferences()
        stored = _save_preferences(detected_preferences)
        return PreferencesDetectResponse(preferences=stored, detected=detected, count=len(detected), probe_status="probed")
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Update Preferences",
    description="Persist assistant defaults such as default lists, folders, calendars, archive mailboxes, and preferred communication routing.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_update_preferences(
    default_mail_account: Annotated[str | None, Field(description="Default Mail account name used to send and search. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_archive_mailbox: Annotated[str | None, Field(description="Default mailbox that apple_archive_message moves messages into. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_archive_account: Annotated[str | None, Field(description="Mail account that holds default_archive_mailbox. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_calendar_id: Annotated[str | None, Field(description="Default calendar_id from calendar_list_calendars. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_calendar_name: Annotated[str | None, Field(description="Display name of the default calendar. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_reminder_list_id: Annotated[str | None, Field(description="Default list_id from reminders_list_lists. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_reminder_list_name: Annotated[str | None, Field(description="Display name of the default reminder list. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_notes_folder_id: Annotated[str | None, Field(description="Default folder_id from notes_list_folders. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_notes_folder_name: Annotated[str | None, Field(description="Display name of the default notes folder. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_notes_account_name: Annotated[str | None, Field(description="Notes account that holds the default notes folder, for example iCloud. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_digest_folder_id: Annotated[str | None, Field(description="Notes folder_id used for daily and weekly digests. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_digest_folder_name: Annotated[str | None, Field(description="Display name of the digest folder. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    default_digest_account_name: Annotated[str | None, Field(description="Notes account that holds the digest folder. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    preferred_communication_channel: Annotated[str | None, Field(description="Default channel for apple_send_communication: auto, messages, or mail. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    preferred_message_channel: Annotated[str | None, Field(description="Preferred Messages address type: auto, phone, or email. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
) -> PreferencesResponse | AppleErrorResponse:
    try:
        current = _get_preferences()
        updates = {
            key: value
            for key, value in {
                "default_mail_account": default_mail_account,
                "default_archive_mailbox": default_archive_mailbox,
                "default_archive_account": default_archive_account,
                "default_calendar_id": default_calendar_id,
                "default_calendar_name": default_calendar_name,
                "default_reminder_list_id": default_reminder_list_id,
                "default_reminder_list_name": default_reminder_list_name,
                "default_notes_folder_id": default_notes_folder_id,
                "default_notes_folder_name": default_notes_folder_name,
                "default_notes_account_name": default_notes_account_name,
                "default_digest_folder_id": default_digest_folder_id,
                "default_digest_folder_name": default_digest_folder_name,
                "default_digest_account_name": default_digest_account_name,
                "preferred_communication_channel": preferred_communication_channel,
                "preferred_message_channel": preferred_message_channel,
            }.items()
            if value is not None
        }
        updated = current.model_copy(update=updates)
        stored = _save_preferences(AssistantPreferences.model_validate(updated.model_dump()))
        return PreferencesResponse(preferences=stored)
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)
    except Exception as exc:
        return _apple_error_response("INVALID_INPUT", str(exc), "Check the preference values and retry.")


@mcp.tool(
    title="Apple Detect Digest Folder",
    description="Detect the preferred Notes folder for daily and weekly digests, and persist it if found.",
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_detect_digest_folder() -> DigestFolderResponse | AppleErrorResponse:
    try:
        current = _get_preferences()
        folder_id, folder_name, account_name = _pick_digest_folder()
        if not folder_id:
            return _apple_error_response(
                "DIGEST_FOLDER_NOT_FOUND",
                "No Notes folder named 'Digests' exists yet.",
                "Call apple_ensure_digest_folder to create it, or set the digest folder preference explicitly.",
            )
        stored = _save_preferences(
            AssistantPreferences.model_validate(
                current.model_copy(
                    update={
                        "default_digest_folder_id": folder_id,
                        "default_digest_folder_name": folder_name,
                        "default_digest_account_name": account_name,
                    }
                ).model_dump()
            )
        )
        return DigestFolderResponse(
            folder_id=folder_id,
            folder_name=folder_name or "Digests",
            account_name=account_name,
            created=False,
            preferences=stored,
        )
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Set Digest Folder",
    description="Persist the dedicated Notes folder that Apple-Tools should use for daily and weekly digests.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_set_digest_folder(folder_id: Annotated[str, Field(description="Notes folder_id from notes_list_folders to use for digests.")], folder_name: Annotated[str | None, Field(description="Display name of the folder. Defaults to folder_id in the response.")] = None, account_name: Annotated[str | None, Field(description="Notes account that holds the folder, for example iCloud.")] = None) -> DigestFolderResponse | AppleErrorResponse:
    try:
        current = _get_preferences()
        stored = _save_preferences(
            AssistantPreferences.model_validate(
                current.model_copy(
                    update={
                        "default_digest_folder_id": folder_id,
                        "default_digest_folder_name": folder_name,
                        "default_digest_account_name": account_name,
                    }
                ).model_dump()
            )
        )
        return DigestFolderResponse(
            folder_id=folder_id,
            folder_name=folder_name or folder_id,
            account_name=account_name,
            created=False,
            preferences=stored,
        )
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Ensure Digest Folder",
    description="Ensure a dedicated Notes folder exists for daily and weekly digests, creating it when necessary and persisting the preference.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_ensure_digest_folder(folder_name: Annotated[str, Field(description="Name of the digest folder to find or create.")] = "Digests", account_name: Annotated[str | None, Field(description="Notes account to create the folder in. Omit to use the existing digest folder's account or the default notes account.")] = None) -> DigestFolderResponse | AppleErrorResponse:
    try:
        current = _get_preferences()
        # Look for the requested name first, so calling this again with a custom
        # name finds the folder it made instead of making another.
        (existing_id, existing_name, existing_account), listing_error = _find_digest_folder(folder_name, account_name)
        if listing_error is not None:
            # The folder may exist among the ones Notes didn't list. Creating
            # it now could make a duplicate, so report the listing failure.
            return _apple_error_response(listing_error.error.error_code, listing_error.error.message, listing_error.error.suggestion)
        resolved_account = account_name or existing_account or _default_notes_account_name(current)
        if existing_id:
            stored = _save_preferences(
                AssistantPreferences.model_validate(
                    current.model_copy(
                        update={
                            "default_digest_folder_id": existing_id,
                            "default_digest_folder_name": existing_name,
                            "default_digest_account_name": existing_account,
                        }
                    ).model_dump()
                )
            )
            return DigestFolderResponse(
                folder_id=existing_id,
                folder_name=existing_name or folder_name,
                account_name=existing_account,
                created=False,
                preferences=stored,
            )
        if not resolved_account:
            return _apple_error_response(
                "DIGEST_ACCOUNT_NOT_FOUND",
                "Could not determine which Notes account should hold the digest folder.",
                "Set default_notes_account_name or pass account_name explicitly.",
            )
        created = notes_create_folder(folder_name=folder_name, account_name=resolved_account)
        if isinstance(created, NotesErrorResponse):
            return _apple_error_response(created.error.error_code, created.error.message, created.error.suggestion)
        warnings: list[str] = []
        try:
            stored = _save_preferences(
                AssistantPreferences.model_validate(
                    current.model_copy(
                        update={
                            "default_digest_folder_id": created.folder.folder_id,
                            "default_digest_folder_name": created.folder.name,
                            "default_digest_account_name": created.folder.account_name,
                        }
                    ).model_dump()
                )
            )
        except StateStoreError as exc:
            # The folder exists now. Reporting an error here would have the
            # caller retry and create it a second time.
            stored = current
            warnings.append(
                f"The folder was created; do not create it again. It was not saved as the default digest folder "
                f"({exc.error_code}): {exc.message} Repair the preferences file, then call this tool again with the same folder_name."
            )
        return DigestFolderResponse(
            folder_id=created.folder.folder_id,
            folder_name=created.folder.name,
            account_name=created.folder.account_name,
            created=True,
            preferences=stored,
            warnings=warnings,
        )
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Update Contact Preferences",
    description="Persist preferred communication routing for a specific contact so Apple-Tools can choose the right channel and target for that person.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_update_contact_preferences(
    contact_id: Annotated[str, Field(description="Contacts contact_id from contacts_search_contacts or contacts_get_contact.")],
    preferred_communication_channel: Annotated[str | None, Field(description="Channel to use for this person: auto, messages, or mail. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    preferred_message_channel: Annotated[str | None, Field(description="Messages address type for this person: auto, phone, or email. " + _PREFERENCE_VALUE_DESCRIPTION)] = None,
    preferred_mail_address: Annotated[str | None, Field(description="Email address to use for this person. Pass an empty string to clear it.")] = None,
    preferred_message_target: Annotated[str | None, Field(description="Phone number or email address to message for this person. Pass an empty string to clear it.")] = None,
    clear_existing: Annotated[bool, Field(description="Set true to discard this contact's saved routing before applying the new values.")] = False,
) -> PreferencesResponse | AppleErrorResponse:
    try:
        current = _get_preferences()
        contact_preferences = dict(current.contact_preferences)
        existing = ContactRoutingPreference() if clear_existing else contact_preferences.get(contact_id, ContactRoutingPreference())
        updates = {
            key: value
            for key, value in {
                "preferred_communication_channel": preferred_communication_channel,
                "preferred_message_channel": preferred_message_channel,
                "preferred_mail_address": preferred_mail_address if preferred_mail_address != "" else None,
                "preferred_message_target": preferred_message_target if preferred_message_target != "" else None,
            }.items()
            if value is not None
        }
        contact_preferences[contact_id] = existing.model_copy(update=updates)
        stored = _save_preferences(
            AssistantPreferences.model_validate(current.model_copy(update={"contact_preferences": contact_preferences}).model_dump())
        )
        return PreferencesResponse(preferences=stored)
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)
    except Exception as exc:
        return _apple_error_response("INVALID_INPUT", str(exc), "Check the contact preference values and retry.")


def _communication_plan_for(
    recipient: str,
    preferred_channel: str | None = None,
) -> CommunicationPlanResponse | AppleErrorResponse:
    preferences = _get_preferences()
    contact, contact_error = _resolve_contact_for_communication(recipient)
    if contact_error is not None:
        return contact_error

    channels_available: list[str] = []
    recommended_channel = preferred_channel or preferences.preferred_communication_channel
    recommended_target: str | None = None
    rationale = ""
    resolved_contact_id: str | None = None
    resolved_contact_name: str | None = None

    if contact is None:
        if "@" in recipient:
            channels_available = ["mail"]
            recommended_channel = "mail" if recommended_channel == "auto" else recommended_channel
            recommended_target = recipient
            rationale = "Direct email address provided."
        else:
            channels_available = ["messages"]
            recommended_channel = "messages" if recommended_channel == "auto" else recommended_channel
            recommended_target = recipient
            rationale = "Direct messaging address provided."
    else:
        resolved_contact_id = contact.contact_id
        resolved_contact_name = contact.name
        contact_preference = preferences.contact_preferences.get(contact.contact_id)
        if preferred_channel is None and contact_preference is not None:
            recommended_channel = contact_preference.preferred_communication_channel
        if contact.phones or contact.emails:
            channels_available.append("messages")
        if contact.emails:
            channels_available.append("mail")
        if not channels_available:
            return _apple_error_response(
                "NO_CONTACT_METHOD",
                f"Contact '{contact.name}' does not have a usable phone number or email address.",
                "Update the contact or choose another recipient.",
            )
        if recommended_channel == "auto":
            recommended_channel = "messages" if "messages" in channels_available else "mail"
        if recommended_channel == "messages":
            _, recommended_target = _pick_message_target_from_contact(contact, preferences)
            if recommended_target is None:
                return _apple_error_response(
                    "NO_MESSAGE_TARGET",
                    f"Contact '{contact.name}' does not have a message-capable address.",
                    "Choose mail instead or update the contact.",
                )
            rationale = "Messages is preferred based on contact methods and assistant preferences."
        elif recommended_channel == "mail":
            if not contact.emails:
                return _apple_error_response(
                    "NO_EMAIL_ADDRESS",
                    f"Contact '{contact.name}' does not have an email address.",
                    "Choose Messages instead or update the contact.",
                )
            preferred_mail_address = contact_preference.preferred_mail_address if contact_preference is not None else None
            if preferred_mail_address and any(email.value == preferred_mail_address for email in contact.emails):
                recommended_target = preferred_mail_address
            else:
                recommended_target = contact.emails[0].value
            rationale = "Mail is preferred based on assistant preferences or explicit routing."
        else:
            return _apple_error_response(
                "INVALID_INPUT",
                f"Unsupported channel '{recommended_channel}'.",
                "Use 'auto', 'messages', or 'mail'.",
            )

    if recommended_channel not in channels_available:
        return _apple_error_response(
            "CHANNEL_UNAVAILABLE",
            f"Channel '{recommended_channel}' is not available for '{recipient}'.",
            "Choose one of the available channels or update the contact.",
        )
    if recommended_channel not in {"messages", "mail"} or recommended_target is None:
        return _apple_error_response(
            "NO_ROUTE_AVAILABLE",
            f"Could not determine how to contact '{recipient}'.",
            "Provide an explicit channel or update assistant preferences.",
        )

    return CommunicationPlanResponse(
        recipient_query=recipient,
        resolved_contact_id=resolved_contact_id,
        resolved_contact_name=resolved_contact_name,
        channels_available=channels_available,
        recommended_channel=recommended_channel,
        recommended_target=recommended_target,
        rationale=rationale,
    )


@mcp.tool(
    title="Apple Prepare Communication",
    description="Resolve a recipient through Contacts, evaluate available channels, and return the recommended mail or messages target before sending.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_prepare_communication(
    recipient: Annotated[str, Field(description=_RECIPIENT_DESCRIPTION)],
    preferred_channel: Annotated[str | None, Field(description=_PREFERRED_CHANNEL_DESCRIPTION)] = None,
) -> CommunicationPlanResponse | AppleErrorResponse:
    try:
        return _communication_plan_for(recipient, preferred_channel=preferred_channel)
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Preview Communication",
    description="Preview how Apple-Tools will route a communication before sending it through Messages or Mail.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_preview_communication(
    recipient: Annotated[str, Field(description=_RECIPIENT_DESCRIPTION)],
    message: Annotated[str, Field(description=_COMMUNICATION_TEXT_DESCRIPTION)],
    preferred_channel: Annotated[str | None, Field(description=_PREFERRED_CHANNEL_DESCRIPTION)] = None,
    subject: Annotated[str, Field(description=_SUBJECT_DESCRIPTION)] = "",
    attachments: Annotated[list[str] | None, Field(description=_ATTACHMENTS_DESCRIPTION)] = None,
    from_account: Annotated[str | None, Field(description=_FROM_ACCOUNT_DESCRIPTION)] = None,
) -> ActionPreviewResponse | AppleErrorResponse:
    try:
        plan = _communication_plan_for(recipient, preferred_channel=preferred_channel)
        if isinstance(plan, AppleErrorResponse):
            return plan
        preferences = _get_preferences()
        warnings: list[str] = []
        if plan.recommended_channel == "messages" and attachments and len(attachments) != 1:
            return _apple_error_response(
                "INVALID_INPUT",
                "Messages supports exactly one attachment per send operation in this assistant workflow.",
                "Send one attachment at a time, or route through Mail for multiple attachments.",
            )
        if plan.recommended_channel == "mail" and not subject.strip():
            warnings.append("Mail preview has an empty subject.")
        summary = (
            f"Send a {plan.recommended_channel} communication to {plan.recommended_target}"
            if plan.recommended_channel == "messages"
            else f"Send an email to {plan.recommended_target} from {from_account or preferences.default_mail_account or 'the default Mail account'}"
        )
        return ActionPreviewResponse(
            action_type="send_communication",
            summary=summary,
            execution_tool="apple_send_communication",
            execution_arguments={
                "recipient": recipient,
                "message": message,
                "preferred_channel": preferred_channel,
                "subject": subject,
                "attachments": attachments,
                "from_account": from_account,
            },
            undo_supported=False,
            warnings=warnings,
        )
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Preview Archive Message",
    description="Preview how Apple-Tools will archive a Mail message before moving it.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_preview_archive_message(
    message_id: Annotated[str, Field(description=_MAIL_MESSAGE_ID_DESCRIPTION)],
    archive_mailbox: Annotated[str | None, Field(description=_ARCHIVE_MAILBOX_DESCRIPTION)] = None,
    archive_account: Annotated[str | None, Field(description=_ARCHIVE_ACCOUNT_DESCRIPTION)] = None,
) -> ActionPreviewResponse | AppleErrorResponse:
    try:
        plan = _plan_archive(message_id, archive_mailbox, archive_account)
        if isinstance(plan, AppleErrorResponse):
            return plan
        message, target_mailbox, target_account = plan
        account_label = f"{target_account} / " if target_account else ""
        return ActionPreviewResponse(
            action_type="archive_message",
            summary=f"Move '{message.subject or message.message_id}' from {message.mailbox} to {account_label}{target_mailbox}.",
            execution_tool="apple_archive_message",
            execution_arguments={
                "message_id": message_id,
                "archive_mailbox": archive_mailbox,
                "archive_account": archive_account,
            },
            undo_supported=False,
        )
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Preview Create Reminder With Defaults",
    description="Preview how Apple-Tools will create a reminder with the configured default reminder list.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_preview_create_reminder_with_defaults(
    title: Annotated[str, Field(description=_REMINDER_TITLE_DESCRIPTION)],
    due_date: Annotated[str | None, Field(description=_DUE_DATE_DESCRIPTION)] = None,
    notes: Annotated[str | None, Field(description=_REMINDER_NOTES_DESCRIPTION)] = None,
    list_id: Annotated[str | None, Field(description=_REMINDER_LIST_ID_DESCRIPTION)] = None,
    priority: Annotated[int | str, Field(description=_PRIORITY_DESCRIPTION)] = 0,
) -> ActionPreviewResponse | AppleErrorResponse:
    try:
        preferences = _get_preferences()
        resolved, error = _resolve_reminder_target(preferences, list_id=list_id, persist=False)
        if error is not None:
            return error
        effective_list_id, updated_preferences = resolved
        target_label = effective_list_id
        if effective_list_id == updated_preferences.default_reminder_list_id:
            target_label = updated_preferences.default_reminder_list_name or effective_list_id
        warnings = [] if due_date else ["Reminder preview has no due date."]
        return ActionPreviewResponse(
            action_type="create_reminder",
            summary=f"Create reminder '{title}' in {target_label}.",
            execution_tool="apple_create_reminder_with_defaults",
            execution_arguments={
                "title": title,
                "due_date": due_date,
                "notes": notes,
                "list_id": list_id,
                "priority": priority,
            },
            undo_supported=True,
            warnings=warnings,
        )
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Preview Create Note With Defaults",
    description="Preview how Apple-Tools will create a note with the configured default notes folder.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_preview_create_note_with_defaults(
    title: Annotated[str, Field(description=_NOTE_TITLE_DESCRIPTION)],
    body_text: Annotated[str | None, Field(description=_NOTE_BODY_TEXT_DESCRIPTION)] = None,
    body_html: Annotated[str | None, Field(description=_NOTE_BODY_HTML_DESCRIPTION)] = None,
    folder_id: Annotated[str | None, Field(description=_NOTES_FOLDER_ID_DESCRIPTION)] = None,
    tags: Annotated[list[str] | None, Field(description=_NOTE_TAGS_DESCRIPTION)] = None,
) -> ActionPreviewResponse | AppleErrorResponse:
    try:
        preferences = _get_preferences()
        resolved, error = _resolve_notes_target(preferences, folder_id=folder_id, persist=False)
        if error is not None:
            return error
        effective_folder_id, updated_preferences = resolved
        destination = effective_folder_id
        if effective_folder_id == updated_preferences.default_notes_folder_id:
            folder_label = updated_preferences.default_notes_folder_name or effective_folder_id
            account_label = updated_preferences.default_notes_account_name
            destination = f"{account_label} / {folder_label}" if account_label else folder_label
        warnings = [] if (body_text or body_html) else ["Note preview has an empty body."]
        return ActionPreviewResponse(
            action_type="create_note",
            summary=f"Create note '{title}' in {destination}.",
            execution_tool="apple_create_note_with_defaults",
            execution_arguments={
                "title": title,
                "body_text": body_text,
                "body_html": body_html,
                "folder_id": folder_id,
                "tags": tags,
            },
            undo_supported=True,
            warnings=warnings,
        )
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Preview Follow-Up From Mail",
    description="Preview how Apple-Tools will turn an email into a reminder and note before creating either item.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_preview_follow_up_from_mail(
    message_id: Annotated[str, Field(description=_MAIL_MESSAGE_ID_DESCRIPTION)],
    due_date: Annotated[str | None, Field(description=_FOLLOW_UP_DUE_DATE_DESCRIPTION)] = None,
    reminder_title: Annotated[str | None, Field(description=_FOLLOW_UP_REMINDER_TITLE_DESCRIPTION)] = None,
    note_title: Annotated[str | None, Field(description=_FOLLOW_UP_NOTE_TITLE_DESCRIPTION)] = None,
    create_reminder: Annotated[bool, Field(description=_CREATE_REMINDER_DESCRIPTION)] = True,
    create_note: Annotated[bool, Field(description=_CREATE_NOTE_DESCRIPTION)] = True,
) -> ActionPreviewResponse | AppleErrorResponse:
    try:
        message = mail_get_message(message_id)
        if isinstance(message, MailErrorResponse):
            return _apple_error_response(message.error_code, message.message, message.suggestion)
        warnings: list[str] = []
        summary_parts: list[str] = [f"Capture follow-up from '{message.subject or message.message_id}'."]
        preferences = _get_preferences()
        if create_reminder:
            reminder_resolved, reminder_error = _resolve_reminder_target(preferences, persist=False)
            if reminder_error is not None:
                return reminder_error
            _, updated_preferences = reminder_resolved
            reminder_target = updated_preferences.default_reminder_list_name or updated_preferences.default_reminder_list_id
            summary_parts.append(
                f"Create reminder '{reminder_title or f'Follow up: {message.subject or message.sender}'}' in {reminder_target}."
            )
            if not due_date:
                warnings.append("Follow-up reminder preview has no due date.")
        if create_note:
            note_resolved, note_error = _resolve_notes_target(preferences, persist=False)
            if note_error is not None:
                return note_error
            _, updated_preferences = note_resolved
            note_target = updated_preferences.default_notes_folder_name or updated_preferences.default_notes_folder_id
            summary_parts.append(
                f"Create note '{note_title or f'Mail: {message.subject or message.sender}'}' in {note_target}."
            )
        return ActionPreviewResponse(
            action_type="capture_follow_up_from_mail",
            summary=" ".join(summary_parts),
            execution_tool="apple_capture_follow_up_from_mail",
            execution_arguments={
                "message_id": message_id,
                "due_date": due_date,
                "reminder_title": reminder_title,
                "note_title": note_title,
                "create_reminder": create_reminder,
                "create_note": create_note,
            },
            undo_supported=False,
            warnings=warnings,
        )
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Send Communication",
    description="Send a communication through Messages or Mail using Contacts resolution and assistant defaults.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def apple_send_communication(
    recipient: Annotated[str, Field(description=_RECIPIENT_DESCRIPTION)],
    message: Annotated[str, Field(description=_COMMUNICATION_TEXT_DESCRIPTION)],
    preferred_channel: Annotated[str | None, Field(description=_PREFERRED_CHANNEL_DESCRIPTION)] = None,
    subject: Annotated[str, Field(description=_SUBJECT_DESCRIPTION)] = "",
    attachments: Annotated[list[str] | None, Field(description=_ATTACHMENTS_DESCRIPTION)] = None,
    from_account: Annotated[str | None, Field(description=_FROM_ACCOUNT_DESCRIPTION)] = None,
) -> CommunicationActionResponse | AppleErrorResponse:
    try:
        plan = _communication_plan_for(recipient, preferred_channel=preferred_channel)
        if isinstance(plan, AppleErrorResponse):
            return plan
        if _has_control_characters(plan.recommended_target):
            return _apple_error_response(
                "INVALID_INPUT",
                "Recipient address contains disallowed control characters.",
                "Provide a single valid email address or phone number.",
            )
        preferences = _get_preferences()
        if plan.recommended_channel == "messages":
            if attachments:
                if len(attachments) != 1:
                    return _apple_error_response(
                        "INVALID_INPUT",
                        "Messages supports exactly one attachment per send operation in this assistant workflow.",
                        "Send one attachment at a time, or route through Mail for multiple attachments.",
                    )
                result = messages_send_attachment(plan.recommended_target, attachments[0], text=message)
            else:
                result = messages_send_message(recipient=plan.recommended_target, text=message)
            if isinstance(result, MessagesErrorResponse):
                return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
            result_payload = _to_jsonable(result)
            history_result = {
                "channel": "messages",
                "target": plan.recommended_target,
                "sent": bool(result_payload.get("sent", True)) if isinstance(result_payload, dict) else True,
                "has_attachment": bool(attachments),
            }
            if isinstance(result_payload, dict) and isinstance(result_payload.get("service"), str):
                history_result["service"] = result_payload["service"]
            action_id, warnings = _record_finished_action(
                "The message was sent; do not send it again.",
                "send_communication",
                f"Sent a Messages communication to {plan.recommended_target}.",
                undo_supported=False,
                result=history_result,
            )
            return CommunicationActionResponse(channel="messages", target=plan.recommended_target, action_id=action_id, result=result_payload, warnings=warnings)

        effective_from_account = from_account or preferences.default_mail_account
        result = mail_send_message(
            to=[plan.recommended_target],
            subject=subject,
            body=message,
            attachments=attachments,
            from_account=effective_from_account,
        )
        if isinstance(result, MailErrorResponse):
            return _apple_error_response(result.error_code, result.message, result.suggestion)
        result_payload = _to_jsonable(result)
        history_result = {
            "channel": "mail",
            "target": plan.recommended_target,
            "sent": bool(result_payload.get("sent", True)) if isinstance(result_payload, dict) else True,
            "has_attachments": bool(attachments),
        }
        if isinstance(result_payload, dict) and isinstance(result_payload.get("from_account"), str):
            history_result["from_account"] = result_payload["from_account"]
        action_id, warnings = _record_finished_action(
            "The email was sent; do not send it again.",
            "send_communication",
            f"Sent an email to {plan.recommended_target}.",
            undo_supported=False,
            result=history_result,
        )
        return CommunicationActionResponse(channel="mail", target=plan.recommended_target, action_id=action_id, result=result_payload, warnings=warnings)
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Archive Message",
    description="Move a message to the preferred archive mailbox, or auto-detect an archive mailbox if no preference exists yet.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def apple_archive_message(
    message_id: Annotated[str, Field(description=_MAIL_MESSAGE_ID_DESCRIPTION)],
    archive_mailbox: Annotated[str | None, Field(description=_ARCHIVE_MAILBOX_DESCRIPTION)] = None,
    archive_account: Annotated[str | None, Field(description=_ARCHIVE_ACCOUNT_DESCRIPTION)] = None,
) -> ArchiveWithWarningsResponse | MailMoveRecord | AppleErrorResponse:
    try:
        plan = _plan_archive(message_id, archive_mailbox, archive_account)
        if isinstance(plan, AppleErrorResponse):
            return plan
        message, target_mailbox, target_account = plan
        result = mail_move_message(message_id=message_id, target_mailbox=target_mailbox, target_account=target_account)
        if isinstance(result, MailErrorResponse):
            return _apple_error_response(result.error_code, result.message, result.suggestion)
        _, warnings = _record_finished_action(
            "The message was moved; do not move it again.",
            "archive_message",
            f"Moved '{message.subject or message.message_id}' from {message.mailbox} to {target_mailbox}.",
            undo_supported=False,
            result=_to_jsonable(result),
        )
        if warnings:
            return ArchiveWithWarningsResponse(message_id=result.message_id, moved=result.moved, target_mailbox=result.target_mailbox, warnings=warnings)
        return result
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple List Recent Actions",
    description="List recent assistant actions recorded by Apple-Tools for audit and undo workflows.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_list_recent_actions(limit: Annotated[int | str, Field(description="Maximum number of recent actions to return, newest first (1 or more).")] = 10) -> ActionHistoryResponse | AppleErrorResponse:
    try:
        bounded_limit = _coerce_int_arg("limit", limit, minimum=1)
        actions = [
            sanitize_action_record(action)
            for action in _get_action_history()
            if _action_visible_under_current_permissions(action)
        ][:bounded_limit]
        return ActionHistoryResponse(actions=actions, count=len(actions))
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _apple_error_response("INVALID_INPUT", str(exc), "Provide a positive integer limit.")


def _changed_since_created(action: AssistantActionRecord) -> AppleErrorResponse | None:
    """Refuse to undo a reminder or note that was edited after this server created it.

    Undo deletes the item, so it would delete those edits too. When the item
    can't be read, the delete itself reports why.
    """
    changed_at: float | None = None
    item, reader = ("reminder", "reminders_get_reminder") if action.undo_tool == "reminders_delete_reminder" else ("note", "notes_get_note")
    if action.undo_tool == "reminders_delete_reminder":
        reminder = reminders_get_reminder(**(action.undo_arguments or {}))
        if not isinstance(reminder, RemindersErrorResponse) and reminder.reminder.modification_date:
            changed_at = datetime.fromisoformat(reminder.reminder.modification_date).timestamp()
    elif action.undo_tool == "notes_delete_note":
        note = notes_get_note(**(action.undo_arguments or {}))
        if not isinstance(note, NotesErrorResponse) and note.note.modified_epoch:
            changed_at = note.note.modified_epoch
    # The app's own save lands within a moment of the record, so allow a few seconds.
    if changed_at is None or changed_at <= datetime.fromisoformat(action.created_at).timestamp() + 5:
        return None
    return _apple_error_response(
        "ITEM_CHANGED",
        f"The {item} was edited after it was created, and undoing would delete those edits too. Nothing was deleted.",
        f"Read it with {reader} and tell the user what it holds now. If they still want it gone, use {action.undo_tool}.",
    )


@mcp.tool(
    title="Apple Undo Action",
    description="Undo a recent Apple-Tools action when the underlying standalone MCPs support a reliable reversal.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_undo_action(action_id: Annotated[str, Field(description="action_id from apple_list_recent_actions. Only actions with undo_status available can be undone.")]) -> ActionUndoResponse | AppleErrorResponse:
    try:
        actions = _get_action_history()
        action = next((item for item in actions if item.action_id == action_id), None)
        if action is None:
            return _apple_error_response(
                "ACTION_NOT_FOUND",
                f"Assistant action '{action_id}' was not found.",
                "Call apple_list_recent_actions to inspect the available action ids.",
            )
        if action.action_type == "archive_message" and action.undo_status != "undone":
            mailbox = action.result.get("target_mailbox") or "the archive mailbox"
            return _apple_error_response(
                "UNDO_NOT_SUPPORTED",
                f"Archive cannot be undone automatically. The message was moved to {mailbox}.",
                "Mail gave the message a new id when it moved. Find it with mail_search_messages in that mailbox, then move it back with mail_move_message.",
            )
        if not action.undo_supported or not action.undo_tool or action.undo_arguments is None:
            return _apple_error_response(
                "UNDO_NOT_SUPPORTED",
                f"Action '{action_id}' cannot be undone reliably.",
                "Use apple_list_recent_actions to find an undoable action.",
            )
        if action.undo_status == "undone":
            return _apple_error_response(
                "ACTION_ALREADY_UNDONE",
                f"Action '{action_id}' was already undone.",
                "Pick a different action id.",
            )

        changed = _changed_since_created(action)
        if changed is not None:
            return changed
        if action.undo_tool == "reminders_delete_reminder":
            undo_result = reminders_delete_reminder(**action.undo_arguments)
            if isinstance(undo_result, RemindersErrorResponse):
                updated = action.model_copy(update={"undo_status": "failed"})
                _update_action_record(updated)
                return _apple_error_response(undo_result.error.error_code, undo_result.error.message, undo_result.error.suggestion)
        elif action.undo_tool == "notes_delete_note":
            undo_result = notes_delete_note(**action.undo_arguments)
            if isinstance(undo_result, NotesErrorResponse):
                updated = action.model_copy(update={"undo_status": "failed"})
                _update_action_record(updated)
                return _apple_error_response(undo_result.error.error_code, undo_result.error.message, undo_result.error.suggestion)
        else:
            return _apple_error_response(
                "UNDO_NOT_SUPPORTED",
                f"Undo tool '{action.undo_tool}' is not supported.",
                "Use apple_list_recent_actions to inspect the action history.",
            )

        if getattr(undo_result, "deleted", True) is False:
            updated = action.model_copy(update={"undo_status": "failed"})
            _update_action_record(updated)
            return _apple_error_response(
                "UNDO_FAILED",
                f"Action '{action_id}' was not undone: {action.undo_tool} reported that nothing changed.",
                "Check whether the item still exists, then undo it in the app.",
            )

        updated = action.model_copy(update={"undo_status": "undone"})
        warnings: list[str] = []
        try:
            _update_action_record(updated)
        except StateStoreError as exc:
            warnings.append(_history_warning("The action was undone; do not undo it again.", exc))
        return ActionUndoResponse(action=updated, undo_result=_to_jsonable(undo_result), warnings=warnings)
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Create Reminder With Defaults",
    description="Create a reminder using the configured default reminder list when list_id is omitted.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_create_reminder_with_defaults(
    title: Annotated[str, Field(description=_REMINDER_TITLE_DESCRIPTION)],
    due_date: Annotated[str | None, Field(description=_DUE_DATE_DESCRIPTION)] = None,
    notes: Annotated[str | None, Field(description=_REMINDER_NOTES_DESCRIPTION)] = None,
    list_id: Annotated[str | None, Field(description=_REMINDER_LIST_ID_DESCRIPTION)] = None,
    priority: Annotated[int | str, Field(description=_PRIORITY_DESCRIPTION)] = 0,
) -> ReminderWithWarningsResponse | RemindersReminderResponse | RemindersErrorResponse | AppleErrorResponse:
    try:
        preferences = _get_preferences()
        resolved, error = _resolve_reminder_target(preferences, list_id=list_id)
        if error is not None:
            return error
        effective_list_id, _ = resolved
        result = reminders_create_reminder(title=title, list_id=effective_list_id, due_date=due_date, notes=notes, priority=priority)
        if not isinstance(result, RemindersErrorResponse):
            result_payload = _to_jsonable(result)
            reminder_payload = result_payload.get("reminder", {}) if isinstance(result_payload, dict) else {}
            reminder_id = reminder_payload.get("reminder_id")
            history_result: dict[str, Any] = {"created": True}
            for key in ("reminder_id", "list_id", "list_name"):
                value = reminder_payload.get(key)
                if value is not None:
                    history_result[key] = value
            _, warnings = _record_finished_action(
                "The reminder was created; do not create it again.",
                "create_reminder",
                f"Created reminder '{reminder_payload.get('title', title)}'.",
                undo_supported=bool(reminder_id),
                undo_tool="reminders_delete_reminder" if reminder_id else None,
                undo_arguments={"reminder_id": reminder_id} if reminder_id else None,
                result=history_result,
            )
            if warnings:
                return ReminderWithWarningsResponse(reminder=result.reminder, warnings=warnings)
        return result
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Create Note With Defaults",
    description="Create a note using the configured default notes folder when folder_id is omitted.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_create_note_with_defaults(
    title: Annotated[str, Field(description=_NOTE_TITLE_DESCRIPTION)],
    body_text: Annotated[str | None, Field(description=_NOTE_BODY_TEXT_DESCRIPTION)] = None,
    body_html: Annotated[str | None, Field(description=_NOTE_BODY_HTML_DESCRIPTION)] = None,
    folder_id: Annotated[str | None, Field(description=_NOTES_FOLDER_ID_DESCRIPTION)] = None,
    tags: Annotated[list[str] | None, Field(description=_NOTE_TAGS_DESCRIPTION)] = None,
) -> NoteWithWarningsResponse | NotesNoteResponse | NotesErrorResponse | AppleErrorResponse:
    try:
        preferences = _get_preferences()
        prefer_digest_folder = "digest" in title.strip().lower()
        resolved, error = _resolve_notes_target(preferences, folder_id=folder_id, prefer_digest_folder=prefer_digest_folder)
        if error is not None:
            return error
        effective_folder_id, _ = resolved
        if body_html is None and body_text is not None:
            lines = body_text.splitlines() or [body_text]
            body_html = "".join(f"<div>{html_escape(line)}</div>" if line else "<div><br></div>" for line in lines)
        result = notes_create_note(title=title, folder_id=effective_folder_id, body_html=body_html, tags=tags)
        if not isinstance(result, NotesErrorResponse):
            result_payload = _to_jsonable(result)
            note_payload = result_payload.get("note", {}) if isinstance(result_payload, dict) else {}
            note_id = note_payload.get("note_id")
            history_result: dict[str, Any] = {"created": True}
            for key in ("note_id", "folder_id", "folder_name", "account_id", "account_name"):
                value = note_payload.get(key)
                if value is not None:
                    history_result[key] = value
            _, warnings = _record_finished_action(
                "The note was created; do not create it again.",
                "create_note",
                f"Created note '{note_payload.get('title', title)}'.",
                undo_supported=bool(note_id),
                undo_tool="notes_delete_note" if note_id else None,
                undo_arguments={"note_id": note_id} if note_id else None,
                result=history_result,
            )
            if warnings:
                return NoteWithWarningsResponse(note=result.note, warnings=warnings)
        return result
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Capture Follow-Up From Mail",
    description="Turn an email into a reminder and an archival note using assistant defaults for the destination list and notes folder.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_capture_follow_up_from_mail(
    message_id: Annotated[str, Field(description=_MAIL_MESSAGE_ID_DESCRIPTION)],
    due_date: Annotated[str | None, Field(description=_FOLLOW_UP_DUE_DATE_DESCRIPTION)] = None,
    reminder_title: Annotated[str | None, Field(description=_FOLLOW_UP_REMINDER_TITLE_DESCRIPTION)] = None,
    note_title: Annotated[str | None, Field(description=_FOLLOW_UP_NOTE_TITLE_DESCRIPTION)] = None,
    create_reminder: Annotated[bool, Field(description=_CREATE_REMINDER_DESCRIPTION)] = True,
    create_note: Annotated[bool, Field(description=_CREATE_NOTE_DESCRIPTION)] = True,
) -> MailFollowupResponse | AppleErrorResponse:
    if not create_reminder and not create_note:
        return _apple_error_response("INVALID_INPUT", "Nothing was saved because no item was requested.", "Set create_reminder or create_note to true.")
    try:
        message = _mail_get_message(message_id)  # The note keeps the whole body, not one page of it.
        if isinstance(message, MailErrorResponse):
            return _apple_error_response(message.error_code, message.message, message.suggestion)

        reminder_payload: dict[str, Any] | None = None
        note_payload: dict[str, Any] | None = None
        warnings: list[str] = []
        failures: dict[str, AppleToolError | RemindersToolError | NotesToolError] = {}

        if create_reminder:
            resolved_reminder_title = reminder_title or f"Follow up: {message.subject or message.sender}"
            reminder_result = apple_create_reminder_with_defaults(
                title=resolved_reminder_title,
                due_date=due_date,
                notes=f"From: {message.sender}\nSubject: {message.subject}\nReceived: {message.date_received}",
            )
            if isinstance(reminder_result, (AppleErrorResponse, RemindersErrorResponse)):
                failures["reminder"] = reminder_result.error
            else:
                reminder_payload = _to_jsonable(reminder_result)
                if isinstance(reminder_result, ReminderWithWarningsResponse):
                    warnings.extend(reminder_result.warnings)

        if create_note:
            resolved_note_title = note_title or f"Mail: {message.subject or message.sender}"
            note_result = apple_create_note_with_defaults(
                title=resolved_note_title,
                body_html=_build_note_html_from_mail(message),
            )
            if isinstance(note_result, (AppleErrorResponse, NotesErrorResponse)):
                failures["note"] = note_result.error
            else:
                note_payload = _to_jsonable(note_result)
                if isinstance(note_result, NoteWithWarningsResponse):
                    warnings.extend(note_result.warnings)

        problems = [f"Saving the {item} failed: {error.message}" for item, error in failures.items()]
        steps = list(dict.fromkeys(error.suggestion for error in failures.values() if error.suggestion))
        if reminder_payload is None and note_payload is None:
            return _apple_error_response("FOLLOW_UP_NOT_SAVED", " ".join(problems), " ".join(steps) or "Fix the problem above, then try again.")
        if failures:
            saved, failed = ("note", "reminder") if reminder_payload is None else ("reminder", "note")
            # A save that failed or timed out part way can still have left the item behind.
            retry = f"The {saved} was saved. If the {failed} does not exist yet, call this tool again with create_{saved}=false to save only the {failed}."
            warnings.append(" ".join([*problems, *steps, retry]))

        return MailFollowupResponse(
            message_id=message_id,
            reminder=reminder_payload,
            note=note_payload,
            partial=bool(failures),
            warnings=warnings,
        )
    except StateStoreError as exc:
        return _apple_error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Apple Event Collaboration Summary",
    description="Summarize attendee state for a shared calendar event so agents can verify collaboration and participation.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_event_collaboration_summary(event_id: Annotated[str, Field(description="Calendar event_id from calendar_list_events or calendar_get_event.")]) -> EventCollaborationResponse | AppleErrorResponse:
    event = calendar_get_event(event_id)
    if isinstance(event, CalendarErrorResponse):
        return _apple_error_response(event.error.error_code, event.error.message, event.error.suggestion)
    attendees = [_to_jsonable(attendee) for attendee in (event.event.attendees or [])]
    accepted_count = sum(1 for attendee in attendees if attendee.get("status") == "accepted")
    tentative_count = sum(1 for attendee in attendees if attendee.get("status") == "tentative")
    declined_count = sum(1 for attendee in attendees if attendee.get("status") == "declined")
    pending_count = sum(1 for attendee in attendees if attendee.get("status") == "pending")
    return EventCollaborationResponse(
        event_id=event.event.event_id,
        title=event.event.title,
        calendar_name=event.event.calendar_name,
        attendee_count=len(attendees),
        accepted_count=accepted_count,
        tentative_count=tentative_count,
        declined_count=declined_count,
        pending_count=pending_count,
        attendees=attendees,
    )


@mcp.tool(
    title="Apple Maps Search Places Strict",
    description="Search places through the native Apple Maps MCP and fail closed if the Maps helper is unavailable.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True),
    structured_output=True,
)
def apple_maps_search_places_strict(query: Annotated[str, Field(description="Place name, address, or category to search for, for example coffee near Union Square.")], limit: Annotated[int, Field(description="Maximum number of places to return (1 or more).")] = 5) -> PlaceSearchResponse | AppleErrorResponse:
    error = _maps_unavailable_error()
    if error is not None:
        return error
    result = maps_search_places(query=query, limit=limit)
    if isinstance(result, MapsErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


@mcp.tool(
    title="Apple Maps Get Directions Strict",
    description="Get directions through the native Apple Maps MCP and fail closed if the Maps helper is unavailable.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True),
    structured_output=True,
)
def apple_maps_get_directions_strict(origin: Annotated[str, Field(description="Starting place name or address.")], destination: Annotated[str, Field(description="Destination place name or address.")], transport: Annotated[str, Field(description="Travel mode: driving, walking, or transit.")] = "driving") -> DirectionsResponse | AppleErrorResponse:
    error = _maps_unavailable_error()
    if error is not None:
        return error
    result = maps_get_directions(origin=origin, destination=destination, transport=transport)
    if isinstance(result, MapsErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


@mcp.tool(
    title="Apple Find Duplicate Contacts",
    description="Find likely duplicate contacts through Apple Contacts so assistants can disambiguate people before acting.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_find_duplicate_contacts(query: Annotated[str | None, Field(description="Optional name, phone, or email to limit the check to matching contacts. Omit to scan all contacts.")] = None, merge_candidates_only: Annotated[bool, Field(description="Set true to return only groups that look safe to merge.")] = False, limit: Annotated[int | None, Field(description="Maximum number of groups to return, strongest matches first; omit for all.")] = None) -> DuplicateContactListResponse | AppleErrorResponse:
    limit_value = None if limit is None else _coerce_int_arg("limit", limit, minimum=1)
    response = _matching_duplicate_groups(query or "", None, merge_candidates_only=merge_candidates_only) if query else (
        contacts_suggest_merge_candidates() if merge_candidates_only else contacts_find_duplicates()
    )
    if isinstance(response, ContactsErrorResponse):
        return _apple_error_response(response.error.error_code, response.error.message, response.error.suggestion)
    groups = response.groups[:limit_value]
    return DuplicateContactListResponse(groups=groups, count=len(groups), has_more=len(response.groups) > len(groups))


@mcp.tool(
    title="Apple Prepare Unique Contact",
    description="Resolve a contact for a person-targeted workflow, but stop and return duplicate groups if likely duplicate records need cleanup first.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_prepare_unique_contact(query: Annotated[str, Field(description="Contact name, phone number, or email address to resolve to exactly one contact.")]) -> ContactResponse | DuplicateContactListResponse | AppleErrorResponse:
    search_result = contacts_search_contacts(query=query, limit=10)
    if isinstance(search_result, ContactsErrorResponse):
        return _apple_error_response(search_result.error.error_code, search_result.error.message, search_result.error.suggestion)
    if search_result.count == 0:
        return _apple_error_response("CONTACT_NOT_FOUND", f"No contact matched '{query}'.", "Search contacts first or refine the contact name.")
    duplicates = _blocking_duplicate_groups(query, search_result.contacts)
    if duplicates:
        return DuplicateContactListResponse(groups=duplicates, count=len(duplicates))
    if search_result.count > 1:
        return _apple_error_response("AMBIGUOUS_CONTACT", describe_candidates(query, search_result.contacts), "Refine the contact name or contact_id.")
    detail = contacts_get_contact(search_result.contacts[0].contact_id, include_note=False)
    if isinstance(detail, ContactsErrorResponse):
        return _apple_error_response(detail.error.error_code, detail.error.message, detail.error.suggestion)
    return detail


@mcp.tool(
    title="Apple List Shortcuts For Capability",
    description="List likely shortcuts for a requested capability so Apple-Tools can use Shortcuts as an intentional bridge when native coverage is missing. Compares names only: if the list is empty, read every name with shortcuts_list_shortcuts.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_list_shortcuts_for_capability(query: Annotated[str, Field(description="Capability or shortcut name to match, for example resize image.")], limit: Annotated[int | str, Field(description="Maximum number of shortcut names to return (1 or more).")] = 10) -> SuggestionListResponse | AppleErrorResponse:
    normalized_limit = _coerce_int_arg("limit", limit, minimum=1)
    shortcuts = shortcuts_list_shortcuts()
    if isinstance(shortcuts, ShortcutsErrorResponse):
        return _apple_error_response(shortcuts.error.error_code, shortcuts.error.message, shortcuts.error.suggestion)
    values = [item.name for item in shortcuts.shortcuts]
    words = {word for word in re.findall(r"\w+", query.lower()) if len(word) > 2}
    shared = {name: len(words & set(re.findall(r"\w+", name.lower()))) for name in values}
    likely = sorted((name for name in shared if shared[name]), key=lambda name: -shared[name])
    suggestions = _filter_text([*_filter_text(values, query=query), *likely], limit=normalized_limit)
    return SuggestionListResponse(domain="shortcuts", suggestions=suggestions, count=len(suggestions))


@mcp.tool(
    title="Apple Route Or Run Shortcut",
    description="Use Apple Shortcuts as the explicit bridge when native Apple MCP coverage is insufficient or when the user names a shortcut directly.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def apple_route_or_run_shortcut(
    request: Annotated[str, Field(description="What the user wants done. Used to pick a single matching shortcut when shortcut_name_or_identifier is omitted.")],
    shortcut_name_or_identifier: Annotated[str | None, Field(description="Exact shortcut name or identifier to run. Omit to route from request; ambiguous requests fail without running anything.")] = None,
    input_text: Annotated[str | None, Field(description="Optional text passed to the shortcut as input.")] = None,
    input_paths: Annotated[list[str] | None, Field(description="Optional absolute file paths passed to the shortcut as input. Each must be inside the allowed folders.")] = None,
    dry_run: Annotated[bool, Field(description="Set true to report which shortcut would run without running it.")] = False,
) -> ShortcutRouteResponse | AppleErrorResponse:
    shortcut_response = shortcuts_list_shortcuts()
    if isinstance(shortcut_response, ShortcutsErrorResponse):
        return _apple_error_response(shortcut_response.error.error_code, shortcut_response.error.message, shortcut_response.error.suggestion)

    if shortcut_name_or_identifier:
        matches = [item for item in shortcut_response.shortcuts if item.identifier == shortcut_name_or_identifier] or [
            item for item in shortcut_response.shortcuts if item.name == shortcut_name_or_identifier
        ]
        if not matches:
            return _apple_error_response("SHORTCUT_NOT_FOUND", f"Shortcut '{shortcut_name_or_identifier}' was not found.", "Call apple_list_shortcuts_for_capability first.")
        reason = "User explicitly named the shortcut."
    else:
        suggestions = _filter_text([item.name for item in shortcut_response.shortcuts], query=request, limit=5)
        if len(suggestions) != 1:
            return _apple_error_response(
                "SHORTCUT_ROUTE_UNCLEAR",
                "Could not choose a single shortcut confidently for this request.",
                "Call apple_list_shortcuts_for_capability to inspect likely shortcuts first.",
            )
        matches = [item for item in shortcut_response.shortcuts if item.name == suggestions[0]]
        reason = "Shortcut routing matched a single likely shortcut."
    if len(matches) > 1:
        return _apple_error_response(
            "SHORTCUT_AMBIGUOUS",
            f"{len(matches)} shortcuts are called '{matches[0].name}': {', '.join(item.identifier or 'no identifier' for item in matches)}.",
            "Ask the user which one they mean, then pass its identifier as shortcut_name_or_identifier.",
        )
    chosen = matches[0]

    if dry_run:
        return ShortcutRouteResponse(
            route="shortcut",
            shortcut_name=chosen.name,
            shortcut_identifier=chosen.identifier,
            reason=reason,
            result=None,
        )

    run_result = shortcuts_run_shortcut(
        shortcut_name_or_identifier=chosen.identifier or chosen.name,
        input_paths=input_paths,
        input_text=input_text,
    )
    if isinstance(run_result, ShortcutsErrorResponse):
        return _apple_error_response(run_result.error.error_code, run_result.error.message, run_result.error.suggestion)
    return ShortcutRouteResponse(
        route="shortcut",
        shortcut_name=chosen.name,
        shortcut_identifier=chosen.identifier,
        reason=reason,
        result=_to_jsonable(run_result),
    )


@mcp.tool(
    title="Apple Open Application",
    description=(
        "Open an allow-listed application through the unified Apple control plane using its name or bundle identifier. "
        "Requires APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, per-action user confirmation, and a target listed in "
        "APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS. Terminals, script editors, automation apps, launchers, password managers, "
        "and authorization dialogs are always refused, even if allow-listed."
    ),
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
async def apple_open_application(
    application: Annotated[str | None, Field(description=_APPLICATION_DESCRIPTION)] = None,
    bundle_id: Annotated[str | None, Field(description=_BUNDLE_ID_DESCRIPTION)] = None,
    ctx: Context | None = None,
) -> OpenAppResponse | AppleErrorResponse:
    result = await system_open_application(application=application, bundle_id=bundle_id, ctx=ctx)
    if isinstance(result, SystemErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


@mcp.tool(
    title="Apple Get Focus Status",
    description="Return truthful Focus support metadata through the unified Apple control plane.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_get_focus_status() -> FocusStatusResponse | AppleErrorResponse:
    result = system_get_focus_status()
    if isinstance(result, SystemErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


@mcp.tool(
    title="Apple Get System Context",
    description="Return a richer Apple system context snapshot, including Focus, frontmost app, and battery state.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_get_system_context() -> SystemContextResponse | AppleErrorResponse:
    result = system_get_context_snapshot()
    if isinstance(result, SystemErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


@mcp.tool(
    title="Apple Open File Path",
    description="Open a file or folder through Apple Files and return iCloud-aware path metadata.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def apple_open_file_path(path: Annotated[str, Field(description=_FILE_PATH_DESCRIPTION)]) -> FileActionResponse | AppleErrorResponse:
    result = files_open_path(path)
    if isinstance(result, FilesErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


@mcp.tool(
    title="Apple Reveal In Finder",
    description="Reveal a file or folder in Finder through Apple Files.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def apple_reveal_in_finder(path: Annotated[str, Field(description=_FILE_PATH_DESCRIPTION)]) -> FileActionResponse | AppleErrorResponse:
    result = files_reveal_in_finder(path)
    if isinstance(result, FilesErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


@mcp.tool(
    title="Apple Tag File",
    description="Read, replace, add, or remove Finder tags on a file or folder through Apple Files.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_tag_file(path: Annotated[str, Field(description=_FILE_PATH_DESCRIPTION)], action: Annotated[str, Field(description="get reads tags; set replaces all tags; add adds tags; remove removes the listed tags.")] = "get", tags: Annotated[list[str] | None, Field(description="Finder tag names. Required for set, add, and remove.")] = None) -> FileTagsResponse | AppleErrorResponse:
    normalized = action.strip().lower()
    if normalized == "get":
        result = files_get_tags(path)
    else:
        if not tags:
            return _apple_error_response("MISSING_INPUT", "tags are required for file tag mutations.", "Provide one or more tags.")
        if normalized == "set":
            result = files_set_tags(path, tags)
        elif normalized == "add":
            result = files_add_tags(path, tags)
        elif normalized == "remove":
            result = files_remove_tags(path, tags)
        else:
            return _apple_error_response("INVALID_INPUT", f"Unsupported file tag action '{action}'.", "Use get, set, add, or remove.")
    if isinstance(result, FilesErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


@mcp.tool(
    title="Apple Update System Setting",
    description="Apply an assistant-relevant macOS setting through the unified Apple control plane.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def apple_update_system_setting(
    setting: Annotated[str, Field(description="One of appearance_mode, show_all_extensions, show_hidden_files, finder_path_bar, finder_status_bar, dock_autohide, dock_show_recents, reduce_motion, increase_contrast, reduce_transparency.")],
    enabled: Annotated[bool | None, Field(description="New on/off value. Required for every setting except appearance_mode.")] = None,
    mode: Annotated[str | None, Field(description="light or dark. Required for appearance_mode.")] = None,
) -> SettingMutationResponse | AppleErrorResponse:
    normalized = setting.strip().lower()
    bool_dispatch = {
        "show_all_extensions": system_set_show_all_extensions,
        "show_hidden_files": system_set_show_hidden_files,
        "finder_path_bar": system_set_finder_path_bar,
        "finder_status_bar": system_set_finder_status_bar,
        "dock_autohide": system_set_dock_autohide,
        "dock_show_recents": system_set_dock_show_recents,
        "reduce_motion": system_set_reduce_motion,
        "increase_contrast": system_set_increase_contrast,
        "reduce_transparency": system_set_reduce_transparency,
    }
    if normalized == "appearance_mode":
        if mode is None:
            return _apple_error_response("MISSING_INPUT", "mode is required for appearance_mode.", "Provide mode='light' or mode='dark'.")
        result = system_set_appearance_mode(mode)
    else:
        if normalized not in bool_dispatch:
            return _apple_error_response(
                "INVALID_INPUT",
                f"Unknown system setting '{setting}'.",
                "Use one of: appearance_mode, show_all_extensions, show_hidden_files, finder_path_bar, finder_status_bar, dock_autohide, dock_show_recents, reduce_motion, increase_contrast, reduce_transparency.",
            )
        if enabled is None:
            return _apple_error_response("MISSING_INPUT", f"enabled is required for {normalized}.", "Provide enabled=true or enabled=false.")
        result = bool_dispatch[normalized](enabled)
    if isinstance(result, SystemErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


@mcp.tool(
    title="Apple Control Frontmost App",
    description=(
        "Use the unified Apple control plane for bounded GUI fallback actions when a native app-domain tool cannot complete the task. "
        "Every action (list_menu_bar_items, click_menu_path, press_keys, type_text, click_button, choose_popup_value) requires "
        "APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, per-action user confirmation, and application or bundle_id naming a running app "
        "whose bundle id is listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS (comma-separated bundle ids; off while empty), and that app "
        "must come to the front before any action runs. "
        "Terminals, script editors, automation apps, launchers, password managers, and authorization dialogs are always refused, even if allow-listed."
    ),
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def apple_control_frontmost_app(
    action: Annotated[str, Field(description="One of list_menu_bar_items, click_menu_path, press_keys, type_text, click_button, choose_popup_value.")],
    application: Annotated[str | None, Field(description=_GUI_APPLICATION_DESCRIPTION)] = None,
    bundle_id: Annotated[str | None, Field(description=_GUI_BUNDLE_ID_DESCRIPTION)] = None,
    menu_path: Annotated[list[str] | None, Field(description="Menu titles from the menu bar down, for example [\"File\", \"New Window\"]. Required for click_menu_path.")] = None,
    key: Annotated[str | None, Field(description="Printable key or special key name to press. Required for press_keys.")] = None,
    modifiers: Annotated[list[str] | None, Field(description="Modifier keys held during press_keys: command, control, option, shift.")] = None,
    text: Annotated[str | None, Field(description="Text to type. Required for type_text.")] = None,
    label: Annotated[str | None, Field(description="Visible label of the button or pop-up. click_button needs label or description.")] = None,
    description: Annotated[str | None, Field(description="Accessibility description of the button or pop-up, used when it has no visible label.")] = None,
    index: Annotated[int, Field(description="Which match to use when several buttons share the label, starting at 1.")] = 1,
    value: Annotated[str | None, Field(description="Pop-up menu value to select. Required for choose_popup_value.")] = None,
) -> GuiMenuItemsResponse | GuiActionResponse | AppleErrorResponse:
    normalized = action.strip().lower()
    if normalized == "list_menu_bar_items":
        result = system_gui_list_menu_bar_items(application=application, bundle_id=bundle_id)
    elif normalized == "click_menu_path":
        if not menu_path:
            return _apple_error_response("MISSING_INPUT", "menu_path is required for click_menu_path.", "Provide a menu path like ['File', 'New Window'].")
        result = system_gui_click_menu_path(menu_path=menu_path, application=application, bundle_id=bundle_id)
    elif normalized == "press_keys":
        if not key:
            return _apple_error_response("MISSING_INPUT", "key is required for press_keys.", "Provide a printable key or supported special key name.")
        result = system_gui_press_keys(key=key, modifiers=modifiers, application=application, bundle_id=bundle_id)
    elif normalized == "type_text":
        if text is None:
            return _apple_error_response("MISSING_INPUT", "text is required for type_text.", "Provide text to type.")
        result = system_gui_type_text(text=text, application=application, bundle_id=bundle_id)
    elif normalized == "click_button":
        if label is None and description is None:
            return _apple_error_response("MISSING_INPUT", "label or description is required for click_button.", "Provide a button label or accessibility description.")
        result = system_gui_click_button(label=label, description=description, index=index, application=application, bundle_id=bundle_id)
    elif normalized == "choose_popup_value":
        if value is None:
            return _apple_error_response("MISSING_INPUT", "value is required for choose_popup_value.", "Provide the pop-up value to select.")
        result = system_gui_choose_popup_value(label=label, description=description, value=value, application=application, bundle_id=bundle_id)
    else:
        return _apple_error_response(
            "INVALID_INPUT",
            f"Unsupported GUI control action '{action}'.",
            "Use one of: list_menu_bar_items, click_menu_path, press_keys, type_text, click_button, choose_popup_value.",
        )
    if isinstance(result, SystemErrorResponse):
        return _apple_error_response(result.error.error_code, result.error.message, result.error.suggestion)
    return result


def _unread_source(domain: str, failed: Any) -> SuggestionListResponse:
    return SuggestionListResponse(domain=domain, suggestions=[], count=0, error=_failure(failed).message)


def apple_suggest_mailboxes(query: Annotated[str | None, Field(description=_SUGGEST_QUERY_DESCRIPTION)] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 25) -> SuggestionListResponse:
    response = mail_list_mailboxes()
    if isinstance(response, MailErrorResponse):
        return _unread_source("mail", response)
    values = [f"{item.account} / {item.name}" for item in response.mailboxes]
    suggestions = _filter_text(values, query=query, limit=_coerce_int_arg("limit", limit, minimum=1))
    return SuggestionListResponse(domain="mail", suggestions=suggestions, count=len(suggestions))


def apple_suggest_calendars(query: Annotated[str | None, Field(description=_SUGGEST_QUERY_DESCRIPTION)] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 25) -> SuggestionListResponse:
    response = calendar_list_calendars()
    if isinstance(response, CalendarErrorResponse):
        return _unread_source("calendar", response)
    values = [f"{item.calendar_id} / {item.name}" for item in response.calendars]
    suggestions = _filter_text(values, query=query, limit=_coerce_int_arg("limit", limit, minimum=1))
    return SuggestionListResponse(domain="calendar", suggestions=suggestions, count=len(suggestions))


def apple_suggest_reminder_lists(query: Annotated[str | None, Field(description=_SUGGEST_QUERY_DESCRIPTION)] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 25) -> SuggestionListResponse:
    response = reminders_list_lists()
    if isinstance(response, RemindersErrorResponse):
        return _unread_source("reminders", response)
    values = [f"{item.list_id} / {item.title}" for item in response.lists]
    suggestions = _filter_text(values, query=query, limit=_coerce_int_arg("limit", limit, minimum=1))
    return SuggestionListResponse(domain="reminders", suggestions=suggestions, count=len(suggestions))


def apple_suggest_shortcuts(query: Annotated[str | None, Field(description=_SUGGEST_QUERY_DESCRIPTION)] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 25) -> SuggestionListResponse:
    response = shortcuts_list_shortcuts()
    if isinstance(response, ShortcutsErrorResponse):
        return _unread_source("shortcuts", response)
    values = [item.name for item in response.shortcuts]
    suggestions = _filter_text(values, query=query, limit=_coerce_int_arg("limit", limit, minimum=1))
    return SuggestionListResponse(domain="shortcuts", suggestions=suggestions, count=len(suggestions))


def apple_suggest_note_folders(query: Annotated[str | None, Field(description=_SUGGEST_QUERY_DESCRIPTION)] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 25) -> SuggestionListResponse:
    response = notes_list_folders(limit=100, offset=0)
    if isinstance(response, NotesErrorResponse):
        return _unread_source("notes", response)
    values = [f"{item.folder_id} / {item.account_name} / {item.name}" for item in response.folders]
    suggestions = _filter_text(values, query=query, limit=_coerce_int_arg("limit", limit, minimum=1))
    return SuggestionListResponse(domain="notes", suggestions=suggestions, count=len(suggestions))


def apple_suggest_message_conversations(query: Annotated[str | None, Field(description=_SUGGEST_QUERY_DESCRIPTION)] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 25) -> SuggestionListResponse:
    response = messages_list_conversations(limit=100, offset=0)
    if isinstance(response, MessagesErrorResponse):
        return _unread_source("messages", response)
    values = []
    for item in response.conversations:
        label = item.display_name or ", ".join(participant.address for participant in item.participants) or item.chat_id
        values.append(f"{item.chat_id} / {label}")
    suggestions = _filter_text(values, query=query, limit=_coerce_int_arg("limit", limit, minimum=1))
    return SuggestionListResponse(domain="messages", suggestions=suggestions, count=len(suggestions))


def apple_suggest_contacts(query: Annotated[str | None, Field(description=_SUGGEST_QUERY_DESCRIPTION)] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 25) -> SuggestionListResponse:
    response = contacts_search_contacts(query=query or "", limit=100) if query else contacts_list_contacts(limit=100, offset=0)
    if isinstance(response, ContactsErrorResponse):
        return _unread_source("contacts", response)
    values = []
    for item in response.contacts:
        primary = item.phones[0].value if item.phones else (item.emails[0].value if item.emails else "")
        values.append(f"{item.contact_id} / {item.name} / {primary}")
    suggestions = _filter_text(values, limit=_coerce_int_arg("limit", limit, minimum=1))
    return SuggestionListResponse(domain="contacts", suggestions=suggestions, count=len(suggestions))


def apple_suggest_files(query: Annotated[str | None, Field(description=_SUGGEST_QUERY_DESCRIPTION)] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 25) -> SuggestionListResponse:
    normalized_limit = _coerce_int_arg("limit", limit, minimum=1)
    response = files_search_files(query=query or "", limit=normalized_limit) if query else files_recent_files(limit=normalized_limit)
    if isinstance(response, FilesErrorResponse):
        return _unread_source("files", response)
    values = [item.path for item in response.entries]
    suggestions = _filter_text(values, limit=normalized_limit)
    return SuggestionListResponse(domain="files", suggestions=suggestions, count=len(suggestions))


def apple_suggest_running_apps(query: Annotated[str | None, Field(description=_SUGGEST_QUERY_DESCRIPTION)] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 25) -> SuggestionListResponse:
    normalized_limit = _coerce_int_arg("limit", limit, minimum=1)
    response = system_list_running_apps()
    if isinstance(response, SystemErrorResponse):
        return _unread_source("system", response)
    values = [f"{item.name} / {item.bundle_id or ''}".strip(" /") for item in response.apps]
    suggestions = _filter_text(values, query=query, limit=normalized_limit)
    return SuggestionListResponse(domain="system", suggestions=suggestions, count=len(suggestions))


def apple_suggest_places(query: Annotated[str | None, Field(description="Place text to search Apple Maps for. Without a query no suggestions are returned.")] = None, limit: Annotated[int | str, Field(description=_SUGGEST_LIMIT_DESCRIPTION)] = 10) -> SuggestionListResponse:
    normalized_limit = _coerce_int_arg("limit", limit, minimum=1)
    if not query:
        return SuggestionListResponse(domain="maps", suggestions=[], count=0)
    response = apple_maps_search_places_strict(query=query, limit=normalized_limit)
    if isinstance(response, AppleErrorResponse):
        return _unread_source("maps", response)
    values = [f"{item.name} / {item.address or ''}".strip() for item in response.places]
    suggestions = _filter_text(values, limit=normalized_limit)
    return SuggestionListResponse(domain="maps", suggestions=suggestions, count=len(suggestions))


for _name, _fn in (
    ("Apple Suggest Mailboxes", apple_suggest_mailboxes),
    ("Apple Suggest Calendars", apple_suggest_calendars),
    ("Apple Suggest Reminder Lists", apple_suggest_reminder_lists),
    ("Apple Suggest Shortcuts", apple_suggest_shortcuts),
    ("Apple Suggest Contacts", apple_suggest_contacts),
    ("Apple Suggest Note Folders", apple_suggest_note_folders),
    ("Apple Suggest Message Conversations", apple_suggest_message_conversations),
    ("Apple Suggest Files", apple_suggest_files),
    ("Apple Suggest Running Apps", apple_suggest_running_apps),
    ("Apple Suggest Places", apple_suggest_places),
):
    mcp.tool(
        title=_name,
        description=f"{_name} using the current Apple data surfaces. This is a completion fallback for clients without MCP completion support.",
        # Place suggestions query the Apple Maps service; the rest read local data.
        annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=_fn is apple_suggest_places),
        structured_output=True,
    )(_fn)


@mcp.tool(
    title="Apple Permission Guide",
    description="Explain how to grant the Apple permissions needed by a given Apple domain on macOS.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_permission_guide(domain: Annotated[str, Field(description="Domain to explain: calendar, reminders, messages, contacts, mail, notes, shortcuts, files, system, maps, or all.")] = "all") -> PermissionGuideResponse:
    return _permission_guide(domain)


@mcp.tool(
    title="Apple Recheck Permissions",
    description="Recheck Apple domain health after the user changes macOS permissions, and notify the client that Apple resources changed.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
async def apple_recheck_permissions(ctx: Context) -> AppleHealthResponse:
    await ctx.report_progress(10, 100, "Rechecking Apple permissions")
    response = apple_health()
    await ctx.report_progress(80, 100, "Refreshing Apple resources")
    await _notify_apple_resource_updates(ctx, "apple://overview", "apple://today", list_changed=True)
    await ctx.report_progress(100, 100, "Done")
    return response


def _ask_message_input(recipient: str | None, text: str | None, ctx: Context) -> Elicit[MessageInputRequest] | None:
    if (not recipient or not text) and client_answers_forms(ctx):
        return Elicit("I need the missing Messages details before I can send this.", MessageInputRequest)
    return None


def _event_calendar_id(calendar_id: str | None) -> str | None:
    if calendar_id is not None:
        return calendar_id
    try:
        return _get_preferences().default_calendar_id
    except StateStoreError:
        return None


def _ask_event_input(
    title: str | None,
    start_iso: str | None,
    end_iso: str | None,
    target_calendar_id: Annotated[str | None, Resolve(_event_calendar_id)],
    ctx: Context,
) -> Elicit[EventInputRequest] | None:
    if (not title or not start_iso or not end_iso or not target_calendar_id) and client_answers_forms(ctx):
        return Elicit("I need the missing Calendar event details before I can create the event.", EventInputRequest)
    return None


@mcp.tool(
    title="Apple Send Message Interactive",
    description="Send an Apple Messages message, asking for missing recipient or text when needed.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
async def apple_send_message_interactive(
    recipient: Annotated[str | None, Field(description="Contact name, phone number, or email address. If missing, clients that support elicitation are asked for it.")] = None,
    text: Annotated[str | None, Field(description="Message text. If missing, clients that support elicitation are asked for it.")] = None,
    ctx: Context | None = None,
    result: Annotated[ElicitationResult[MessageInputRequest], Resolve(_ask_message_input)] = _NOT_ASKED,
) -> SendResponse | MessagesErrorResponse:
    if not isinstance(result, AcceptedElicitation):
        return MessagesErrorResponse(
            error=MessagesToolError(
                error_code="USER_CANCELLED",
                message="The user did not provide the missing Messages details.",
                suggestion="Retry with recipient and text.",
            )
        )
    if result.data is not None:
        recipient = result.data.recipient
        text = result.data.text
    if not recipient or not text:
        return MessagesErrorResponse(
            error=MessagesToolError(
                error_code="MISSING_INPUT",
                message="recipient and text are required.",
                suggestion="Provide recipient and text, or use a client that supports MCP elicitation.",
            )
        )
    if not _looks_like_message_address(recipient):
        resolved = contacts_resolve_message_recipient(query=recipient, channel="any")
        if isinstance(resolved, ContactsErrorResponse):
            return MessagesErrorResponse(
                error=MessagesToolError(
                    error_code=resolved.error.error_code,
                    message=resolved.error.message,
                    suggestion=resolved.error.suggestion,
                )
            )
        recipient = resolved.recipient_value
    return await run_sync(lambda: messages_send_message(recipient=recipient, text=text))


@mcp.tool(
    title="Apple Create Event Interactive",
    description="Create a Calendar event, asking for missing event details when needed.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
async def apple_create_event_interactive(
    title: Annotated[str | None, Field(description="Event title. If missing, clients that support elicitation are asked for it.")] = None,
    start_iso: Annotated[str | None, Field(description="Event start as an ISO 8601 datetime with timezone, for example 2026-04-07T15:00:00-05:00.")] = None,
    end_iso: Annotated[str | None, Field(description="Event end as an ISO 8601 datetime with timezone; must be after start_iso.")] = None,
    calendar_id: Annotated[str | None, Field(description="calendar_id from calendar_list_calendars. Omit to use the saved default calendar.")] = None,
    notes: Annotated[str | None, Field(description="Optional event notes.")] = None,
    location: Annotated[str | None, Field(description="Optional event location.")] = None,
    all_day: Annotated[bool, Field(description="Set true for an all-day event.")] = False,
    ctx: Context | None = None,
    target_calendar_id: Annotated[str | None, Resolve(_event_calendar_id)] = None,
    result: Annotated[ElicitationResult[EventInputRequest], Resolve(_ask_event_input)] = _NOT_ASKED,
) -> EventResponse | CalendarErrorResponse:
    if not isinstance(result, AcceptedElicitation):
        return CalendarErrorResponse(
            error=CalendarToolError(
                error_code="USER_CANCELLED",
                message="The user did not provide the missing Calendar details.",
                suggestion="Retry with title, start_iso, end_iso, and calendar_id.",
            )
        )
    calendar_id = _event_calendar_id(calendar_id) if ctx is None else target_calendar_id
    if result.data is not None:
        title = result.data.title
        start_iso = result.data.start_iso
        end_iso = result.data.end_iso
        calendar_id = result.data.calendar_id
        notes = notes if notes is not None else result.data.notes
        location = location if location is not None else result.data.location
        all_day = all_day or result.data.all_day
    if not title or not start_iso or not end_iso or not calendar_id:
        return CalendarErrorResponse(
            error=CalendarToolError(
                error_code="MISSING_INPUT",
                message="title, start_iso, end_iso, and calendar_id are required.",
                suggestion="Provide the missing event fields, or use a client that supports MCP elicitation.",
            )
        )
    return calendar_create_event(
        title=title,
        start_iso=start_iso,
        end_iso=end_iso,
        calendar_id=calendar_id,
        notes=notes,
        location=location,
        all_day=all_day,
    )


@mcp.resource(
    "apple://overview",
    name="apple_overview",
    title="Apple Overview",
    description="Aggregated domain health and saved preferences; app data and Shortcuts library enumeration are deferred.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=1.0),
)
def apple_overview_resource() -> str:
    try:
        preferences_payload = _to_jsonable(_get_preferences())
    except StateStoreError as exc:
        preferences_payload = {
            "ok": False,
            "error_code": exc.error_code,
            "message": exc.message,
            "suggestion": exc.suggestion,
        }
    return json.dumps(
        {
            "health": _domain_health(),
            "preferences": preferences_payload,
            "resources": {
                "files": {"ok": False, "status": "not_probed", "message": "Read the Files domain resource explicitly when needed."},
                "files_recent_locations": {"ok": False, "status": "not_probed", "message": "Read the Files domain resource explicitly when needed."},
                "files_icloud_status": {"ok": False, "status": "not_probed", "message": "Read the Files domain resource explicitly when needed."},
                "system": {"ok": False, "status": "not_probed", "message": "Read the System domain resource explicitly when needed."},
                "system_context": {"ok": False, "status": "not_probed", "message": "Read the System domain resource explicitly when needed."},
                "system_settings": {"ok": False, "status": "not_probed", "message": "Read the System domain resource explicitly when needed."},
                "calendar": {"ok": False, "status": "not_probed", "message": "Read the Calendar domain resource explicitly when needed."},
                "reminders": {"ok": False, "status": "not_probed", "message": "Read the Reminders domain resource explicitly when needed."},
                "messages": {"ok": False, "status": "not_probed", "message": "Read the Messages domain resource explicitly when needed."},
                "contacts": {"ok": False, "status": "not_probed", "message": "Read the Contacts domain resource explicitly when needed."},
                "notes": {"ok": False, "status": "not_probed", "message": "Read the Notes domain resource explicitly when needed."},
                "shortcuts": {"ok": False, "status": "not_probed", "message": "Read the Shortcuts domain resource explicitly when needed."},
                "mail": {"ok": False, "status": "not_probed", "message": "Read the Mail domain resource explicitly when needed."},
                "maps": _safe_resource_call(maps_status_resource),
            },
        },
        separators=(",", ":"),
        sort_keys=True,
        default=str,
    )


def _today_sources() -> dict[str, Callable[[], Any]]:
    scan = cache(recent_files_and_locations)
    return {
        "files_recent": lambda: _safe_resource_call(lambda: scan()[0]),
        "files_recent_locations": lambda: _safe_resource_call(lambda: scan()[1]),
        "notes_recent": lambda: _safe_resource_call(notes_recent_resource),
        "calendar_today": lambda: _safe_resource_call(calendar_events_today_resource),
        "reminders_today": lambda: _safe_resource_call(reminders_today_resource),
        "messages_unread": lambda: _safe_resource_call(messages_unread_resource),
        "system_status": lambda: _safe_resource_call(system_status_resource),
        "system_context": lambda: _safe_resource_call(system_context_resource),
        "system_settings": lambda: _safe_resource_call(system_settings_resource),
    }


@mcp.resource(
    "apple://today",
    name="apple_today",
    title="Apple Today",
    description="Combined Apple Calendar, Reminders, and Messages today-oriented snapshot.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.95),
)
def apple_today_resource() -> str:
    return json.dumps(
        _read_together(_today_sources()),
        separators=(",", ":"),
        sort_keys=True,
        default=str,
    )


@mcp.prompt(
    name="apple_plan_day",
    title="Plan Apple Day",
    description="Plan the day using Calendar, Reminders, Messages, Mail, and Notes context.",
)
def apple_plan_day_prompt() -> str:
    return (
        "Use Apple Calendar, Apple Reminders, and recent Apple Messages to plan the day. "
        "Start with the Apple Today resource, then use the domain tools to fill gaps and produce a practical plan."
    )


@mcp.prompt(
    name="apple_triage_communications",
    title="Triage Apple Communications",
    description="Triage communications across Mail and Messages with Contacts-aware routing.",
)
def apple_triage_communications_prompt() -> str:
    return (
        "Use Apple Mail and Apple Messages together to identify important inbound communications, summarize what needs action, "
        "and propose the highest-priority replies or follow-ups."
    )


@mcp.prompt(
    name="apple_prepare_next_meeting",
    title="Prepare Next Meeting",
    description="Prepare for the next meeting using Calendar, Notes, Mail, and Messages context.",
)
def apple_prepare_next_meeting_prompt() -> str:
    return (
        "Use Apple Calendar for the next meeting, Apple Notes for related notes, Apple Messages or Mail for recent context, "
        "Apple Files for local documents, and Apple Maps when travel time matters. Return a concise prep brief with agenda, open threads, travel context, and action items."
    )


@mcp.prompt(
    name="apple_route_request",
    title="Route Apple Request",
    description="Route user requests across Apple app domains with the unified MCP decision rules.",
)
def apple_route_request_prompt() -> str:
    return (
        "Look people up in Contacts before using Messages or Mail, and ask if several match. "
        "Ask once if text or email is unclear. "
        "If the date, time, length or title of an event is unclear, ask before creating or changing it. "
        "For Reminders, timezone offsets on due_date are optional. "
        "Use Files for local documents and attachments, System for Mac status, clipboard or settings, and Maps for places, routes or travel time. "
        "When no tool here fits, look for one of the user's shortcuts. "
        "Send dated tasks to Reminders, blocks of time to Calendar and reference material to Notes."
    )


@mcp.tool(
    title="Apple Home snapshot",
    description="Read HomeKit rooms, accessories, light and sensor readings or scene names from a saved snapshot. Report captured_at. Data can be stale. No device control.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def apple_get_home(
    section: Annotated[Section, Field(description="Choose rooms, accessories or scenes.")] = "rooms",
    limit: Annotated[int, Field(ge=1, le=100, description="Maximum number of results.")] = 25,
    room: Annotated[str | None, Field(min_length=1, max_length=256, description="Exact room name for accessories only, case insensitive.")] = None,
) -> dict[str, Any] | AppleErrorResponse:
    return await run_sync(read_home, section, limit, room)


@mcp.tool(
    title="Apple Photos",
    description="Search Photos by text or date, list albums, or read album metadata. No image data or GPS. Requires APPLE_PHOTOS_ENABLED=1. May launch Photos.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True),
    structured_output=True,
)
async def apple_search_photos(
    action: Annotated[Literal["albums", "album", "search"], Field(description="List albums, browse one album, or search Photos.")] = "albums",
    limit: Annotated[int, Field(ge=1, le=50, description="Maximum number of results.")] = 10,
    query: Annotated[str, Field(max_length=256, description="Search text or the exact album ID for album. Omit for albums.")] = "",
) -> dict[str, Any] | AppleErrorResponse:
    return await run_sync(media_request, "Photos", action, query, limit)


@mcp.tool(
    title="Apple Music library",
    description="Read now playing, search library tracks, list playlists or browse one playlist. Requires APPLE_MUSIC_MODE=read or playback. May launch Music.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True),
    structured_output=True,
)
async def apple_get_music(
    action: Annotated[Literal["status", "playlists", "playlist", "search"], Field(description="Choose player status, playlists, one playlist or library search.")] = "status",
    limit: Annotated[int, Field(ge=1, le=50, description="Maximum number of results.")] = 10,
    query: Annotated[str, Field(max_length=256, description="Search text or the numeric playlist ID as a string. Omit for status or playlists.")] = "",
) -> dict[str, Any] | AppleErrorResponse:
    return await run_sync(media_request, "Music", action, query, limit)


@mcp.tool(
    title="Apple Music playback",
    description="Control the current Music queue. Requires APPLE_MUSIC_MODE=playback. May launch Music and start audio.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
async def apple_control_music(
    action: Annotated[Literal["pause", "play", "next", "previous"], Field(description="Pause, resume, skip or go back one track.")],
) -> dict[str, Any] | AppleErrorResponse:
    return await run_sync(media_request, "Music", action)


@mcp.tool(
    title="Apple Health and Fitness export",
    description="Read Apple Watch workouts, Activity rings, steps, heart rate, sleep, distance, or active energy from an opt-in iPhone Health export. Newest first. Samples can overlap across devices. No live sync.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def apple_get_health_data(
    metric: Annotated[Metric, Field(description="One category of exported Health or Fitness data.")],
    limit: Annotated[int, Field(ge=1, le=100, description="Maximum number of results, newest first.")] = 10,
    start_date: Annotated[date | None, Field(description="First local start date in the export, inclusive (YYYY-MM-DD).")] = None,
    end_date: Annotated[date | None, Field(description="Last local start date in the export, inclusive (YYYY-MM-DD).")] = None,
) -> dict[str, Any] | AppleErrorResponse:
    return await run_sync(read_export, metric, limit, start_date, end_date)


@mcp.tool(
    title="Apple server diagnostics",
    description="Report server status and permissions across Apple MCP domains.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_health() -> AppleHealthResponse:
    settings = load_settings()
    return AppleHealthResponse(
        server_name=settings.server_name,
        version=settings.version,
        transport=settings.transport,
        domains=_domain_health(),
        tool_list=mcp.tool_list,
        tool_list_warning=mcp.tool_list_warning,
    )


@mcp.tool(
    title="Apple Overview",
    description="Return domain health and saved preferences; defer permission-sensitive data reads and Shortcuts library enumeration.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_overview() -> AppleOverviewResponse:
    payload = json.loads(apple_overview_resource())
    return AppleOverviewResponse(overview=payload)


_CONTACT_NAMES = ContactNameResolver(lambda handles: contacts_lookup_handles(handles))


def messages_list_conversations(
    limit: int | str = 25, offset: int | str = 0, unread_only: bool = False
) -> ConversationListResponse | MessagesErrorResponse:
    response = _messages_list_conversations(limit=limit, offset=offset, unread_only=unread_only)
    if isinstance(response, ConversationListResponse):
        response.contact_names_status = annotate_conversations(response.conversations, _CONTACT_NAMES)
    return response


def messages_unread_resource() -> str:
    response = messages_list_conversations(limit=50, unread_only=True)
    if isinstance(response, MessagesErrorResponse):
        return json.dumps({"ok": False, **response.error.model_dump(mode="json")})
    return json.dumps(response.model_dump(mode="json"))


def messages_get_conversation(chat_id: str, limit: int | str = 50, offset: int | str = 0) -> ConversationResponse | MessagesErrorResponse:
    response = _messages_get_conversation(
        chat_id=chat_id,
        limit=limit,
        offset=offset,
    )
    if isinstance(response, ConversationResponse):
        response.contact_names_status = annotate_conversations([response.conversation], _CONTACT_NAMES)
    return response


def messages_search_messages(
    query: str = "",
    chat_id: str | None = None,
    sender: str | None = None,
    start_iso: str | None = None,
    end_iso: str | None = None,
    limit: int | str = 50,
    offset: int | str = 0,
) -> MessageSearchResponse | MessagesErrorResponse:
    response = _messages_search_messages(
        query=query, chat_id=chat_id, sender=sender, start_iso=start_iso, end_iso=end_iso, limit=limit, offset=offset
    )
    if isinstance(response, MessageSearchResponse):
        response.contact_names_status = annotate_messages(response.messages, _CONTACT_NAMES)
    return response


def messages_get_message(message_id: str) -> MessageResponse | MessagesErrorResponse:
    response = _messages_get_message(message_id=message_id)
    if isinstance(response, MessageResponse):
        response.contact_names_status = annotate_messages([response.message], _CONTACT_NAMES)
    return response


@mcp.completion()
async def apple_completion(
    ref: types.PromptReference | types.ResourceTemplateReference,
    argument: types.CompletionArgument,
    context: types.CompletionContext | None,
) -> types.Completion | None:
    del context
    if isinstance(ref, types.ResourceTemplateReference):
        uri = str(ref.uri)
        if uri == "contacts://contact/{contact_id}" and argument.name == "contact_id":
            response = contacts_list_contacts(limit=50, offset=0)
            values = [] if isinstance(response, ContactsErrorResponse) else [item.contact_id for item in response.contacts]
            return types.Completion(values=values, total=len(values), has_more=False)
        if uri == "notes://note/{note_id}" and argument.name == "note_id":
            response = notes_list_notes(limit=50, offset=0)
            values = [] if isinstance(response, NotesErrorResponse) else [item.note_id for item in response.notes]
            return types.Completion(values=values, total=len(values), has_more=False)
        if uri == "messages://conversation/{chat_id}" and argument.name == "chat_id":
            response = _messages_list_conversations(limit=50, offset=0)
            values = [] if isinstance(response, MessagesErrorResponse) else [item.chat_id for item in response.conversations]
            return types.Completion(values=values, total=len(values), has_more=False)
        if uri == "shortcuts://folder/{folder_name}" and argument.name == "folder_name":
            response = shortcuts_list_folders()
            values = [] if isinstance(response, ShortcutsErrorResponse) else [item.folder_name for item in response.folders]
            return types.Completion(values=values, total=len(values), has_more=False)
    return types.Completion(values=[], total=0, has_more=False)


def _looks_like_message_address(value: str) -> bool:
    if "@" in value:
        return True
    digits = re.sub(r"\D+", "", value)
    return len(digits) >= 7


def _failure(result: Any) -> Any:
    """The error of a source that failed, or None."""
    if isinstance(result, dict):
        return result if result.get("ok") is False else None
    return result if isinstance(result, MailErrorResponse) else getattr(result, "error", None)


def _add_failed_source(failed_sources: list[FailedSource], source: str, error: Any) -> None:
    details = _to_jsonable(error)
    failure: FailedSource = {
        "source": source,
        "error_code": details.get("error_code"),
        "message": details.get("message"),
        "suggestion": details.get("suggestion"),
    }
    if failure not in failed_sources:
        failed_sources.append(failure)


def _add_unread_calendars(failed_sources: list[FailedSource], names: list[str] | None) -> None:
    if names:
        _add_failed_source(failed_sources, "calendar", {
            "error_code": "CALENDARS_UNREAD",
            "message": f"Events are missing from these calendars: {', '.join(names)}.",
            "suggestion": "Call calendar_health to check Calendar access, then try again.",
        })


def _briefing_summary(summary: str, failed_sources: list[FailedSource], mail: list[MailHighlight]) -> str:
    if unread := sum(1 for item in mail if item.get("unread")):
        # Agents that see only a subject tend to list it and miss what the sender asks.
        summary += f" Only the subject of each mail was read. Open the unread ones ({unread}) with mail_get_message before saying what they need."
    if not failed_sources:
        return summary
    names = ", ".join(dict.fromkeys(failure["source"] for failure in failed_sources))
    return f"{summary} This is incomplete. These sources could not be fully read: {names}. See failed_sources for the reasons."


def _add_mail_gaps(failed_sources: list[FailedSource], result: MailMessageSearchResponse) -> None:
    if result.partial:
        places = [f"{' / '.join(filter(None, (gap.account, gap.mailbox)))}: {gap.reason}" for gap in result.not_searched]
        _add_failed_source(failed_sources, "mail", {
            "error_code": "MAIL_PARTLY_READ",
            "message": f"Messages may be missing from these accounts or mailboxes. {' '.join(places)}",
            "suggestion": "Call mail_search_messages with the account and mailbox named in the message.",
        })


def _mail_highlights(found: Any, failed_sources: list[FailedSource]) -> list[MailHighlight]:
    if failure := _failure(found):
        _add_failed_source(failed_sources, "mail", failure)
        return [{"error": _to_jsonable(failure)["message"]}]
    _add_mail_gaps(failed_sources, found)
    return [
        {
            "message_id": item.message_id,
            "subject": item.subject,
            "sender": item.sender,
            "date_received": item.date_received,
            "mailbox": item.mailbox,
            "unread": not item.is_read,
        }
        for item in found.results
    ]


def _search_highlights(query: str, limit: int) -> MailMessageSearchResponse | MailErrorResponse:
    return _mail_search_messages(query=query, limit=limit, unread_first=True)


_BRIEF_ROWS = 10
_BRIEF_PREVIEW = 100
# The rows of each section, and the fields an agent needs to say what matters or to open the item.
_BRIEF_FIELDS = {
    "calendar_today": ("events", ("event_id", "title", "start", "end", "all_day", "location")),
    "reminders_today": ("reminders", ("reminder_id", "title", "due_date", "priority", "list_name")),
    "messages_unread": ("conversations", ("chat_id", "display_name", "participants", "unread_count", "last_activity_at", "last_message_preview", "last_message_is_from_me")),
    "notes_recent": ("notes", ("note_id", "title", "modified_epoch", "preview")),
}


def _brief_row(row: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    brief = {field: row[field] for field in fields if row.get(field) not in (None, "", [], False)}
    if "participants" in brief:
        brief["participants"] = [person.get("display_name") or person.get("address") for person in brief["participants"][:3]]
    for preview in {"last_message_preview", "preview"} & brief.keys():
        brief[preview] = brief[preview][:_BRIEF_PREVIEW]
    return brief


def _brief_today(read: dict[str, Any]) -> dict[str, Any]:
    today = {section: read[section] for section in _BRIEF_FIELDS}
    for section, (rows, fields) in _BRIEF_FIELDS.items():
        if today[section].get("ok") is not False:
            today[section][rows] = [_brief_row(row, fields) for row in today[section].get(rows, [])[:_BRIEF_ROWS]]
    return today


def _build_daily_briefing_payload(mail_query: str, mail_limit: int, brief: bool = False) -> DailyBriefing:
    sources = {name: source for name, source in _today_sources().items() if name in _BRIEF_FIELDS or not brief}
    health = {} if brief else _health_sources()
    read = _read_together({"mail": lambda: _search_highlights(mail_query, mail_limit), **sources, **health})
    # In the order of apple://today and apple://overview.
    today = _brief_today(read) if brief else json.loads(json.dumps({name: read[name] for name in sources}, sort_keys=True, default=str))
    failed_sources: list[FailedSource] = []
    for section, payload in today.items():
        if payload.get("ok") is False:
            _add_failed_source(failed_sources, section.split("_", 1)[0], payload)
    _add_unread_calendars(failed_sources, today["calendar_today"].get("unread_calendars"))
    mail_highlights = _mail_highlights(read["mail"], failed_sources)
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "kind": "daily_briefing",
        "summary": _briefing_summary("Daily Apple briefing generated from today, overview, and Mail context.", failed_sources, mail_highlights),
        "failed_sources": failed_sources,
        "today": today,
        "focus": today.get("system_context", {}).get("focus"),
        "mail_highlights": mail_highlights,
        "domain_health": json.loads(json.dumps({name.removesuffix("_health"): read[name] for name in health}, sort_keys=True, default=str)),
    }


def _build_weekly_briefing_payload(days: int, mail_query: str, mail_limit: int) -> WeeklyBriefing:
    start = datetime.now().astimezone()
    read = _read_together({
        "mail": lambda: _search_highlights(mail_query, mail_limit),
        "calendar": lambda: calendar_list_events(start_iso=start.isoformat(), end_iso=(start + timedelta(days=days)).isoformat()),
        "reminders": lambda: reminders_list_reminders(limit=25, include_completed=False),
        "system": lambda: _safe_resource_call(system_context_resource),
    })
    upcoming, reminders, system_context = read["calendar"], read["reminders"], read["system"]
    failed_sources: list[FailedSource] = []
    calendar_payload: list[dict[str, Any]] = []
    if failure := _failure(upcoming):
        _add_failed_source(failed_sources, "calendar", failure)
    else:
        calendar_payload = [event.model_dump(mode="json") for event in upcoming.events]
        # Older Apple-Calendar-MCP versions do not report this.
        _add_unread_calendars(failed_sources, getattr(upcoming, "unread_calendars", None))
    reminders_payload: list[dict[str, Any]] = []
    if failure := _failure(reminders):
        _add_failed_source(failed_sources, "reminders", failure)
    else:
        reminders_payload = [item.model_dump(mode="json") for item in reminders.reminders]
    mail_highlights = _mail_highlights(read["mail"], failed_sources)
    if system_context.get("ok") is False:
        _add_failed_source(failed_sources, "system", system_context)
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "kind": "weekly_briefing",
        "days": days,
        "summary": _briefing_summary(f"Weekly Apple briefing generated for the next {days} days.", failed_sources, mail_highlights),
        "failed_sources": failed_sources,
        "calendar_events": calendar_payload,
        "reminders": reminders_payload,
        "focus": system_context.get("focus"),
        "mail_highlights": mail_highlights,
    }


def _build_triage_payload(mail_query: str, mail_limit: int, conversation_limit: int) -> CommunicationsTriage:
    read = _read_together({
        "mail": lambda: _search_highlights(mail_query, mail_limit),
        "messages_unread": lambda: json.loads(messages_unread_resource()),
        "messages_recent": lambda: messages_list_conversations(limit=conversation_limit, offset=0),
    })
    unread_messages, conversations = read["messages_unread"], read["messages_recent"]
    failed_sources: list[FailedSource] = []
    if unread_messages.get("ok") is False:
        _add_failed_source(failed_sources, "messages", unread_messages)
    mail_hits = _mail_highlights(read["mail"], failed_sources)
    conversations_payload: list[dict[str, Any]] = []
    if failure := _failure(conversations):
        _add_failed_source(failed_sources, "messages", failure)
    else:
        conversations_payload = [item.model_dump(mode="json") for item in conversations.conversations]
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "kind": "communications_triage",
        "summary": _briefing_summary("Unread Messages and Mail search results prepared for triage.", failed_sources, mail_hits),
        "failed_sources": failed_sources,
        "mail": mail_hits,
        "messages_unread": unread_messages,
        "recent_conversations": conversations_payload,
    }


@mcp.tool(
    name="apple_generate_daily_briefing",
    title="Apple Generate Daily Briefing",
    description="Generate a daily Apple briefing from today's context, domain health, and Mail highlights. Highlights hold subjects only: open unread mail with mail_get_message before saying what needs attention.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_generate_daily_briefing(mail_query: Annotated[str, Field(description=_MAIL_QUERY_DESCRIPTION)] = "*", mail_limit: Annotated[int, Field(description=_MAIL_LIMIT_DESCRIPTION)] = 5, brief: Annotated[bool, Field(description="Set true for a short answer: up to 10 rows each of today's events, reminders, unread conversations and recent notes, without files, settings or health checks. Each count is still the full count.")] = False) -> DailyBriefing:
    limit = _coerce_int_arg("mail_limit", mail_limit, minimum=1)
    return _build_daily_briefing_payload(str(mail_query or "*"), limit, brief)


@mcp.tool(
    name="apple_generate_weekly_briefing",
    title="Apple Generate Weekly Briefing",
    description="Generate a weekly Apple briefing from upcoming events, reminders, and Mail highlights.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_generate_weekly_briefing(days: Annotated[int, Field(description="Number of days ahead to cover, starting now (1 or more).")] = 7, mail_query: Annotated[str, Field(description=_MAIL_QUERY_DESCRIPTION)] = "*", mail_limit: Annotated[int, Field(description=_MAIL_LIMIT_DESCRIPTION)] = 5) -> WeeklyBriefing:
    days_value = _coerce_int_arg("days", days, minimum=1)
    limit = _coerce_int_arg("mail_limit", mail_limit, minimum=1)
    return _build_weekly_briefing_payload(days_value, str(mail_query or "*"), limit)


@mcp.tool(
    name="apple_triage_communications_task",
    title="Apple Triage Communications Task",
    description="Generate a cross-app communications triage summary from unread Messages and Mail search results.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def apple_triage_communications_task(mail_query: Annotated[str, Field(description=_MAIL_QUERY_DESCRIPTION)] = "*", mail_limit: Annotated[int, Field(description=_MAIL_LIMIT_DESCRIPTION)] = 10, conversation_limit: Annotated[int, Field(description="Maximum number of recent Messages conversations to include (1 or more).")] = 10) -> CommunicationsTriage:
    limit = _coerce_int_arg("mail_limit", mail_limit, minimum=1)
    conversations = _coerce_int_arg("conversation_limit", conversation_limit, minimum=1)
    return _build_triage_payload(str(mail_query or "*"), limit, conversations)


UNIFIED_TOOL_FUNCTIONS: list[FunctionType] = [
    mail_health,
    mail_list_mailboxes,
    mail_search_messages,
    mail_get_message,
    mail_save_attachments,
    mail_get_thread,
    mail_compose_draft,
    mail_reply_message,
    mail_reply_latest_in_thread,
    mail_forward_message,
    mail_mark_message,
    mail_move_message,
    mail_archive_thread,
    mail_delete_message,
    mail_send_message,
    calendar_health,
    calendar_list_calendars,
    calendar_list_events,
    calendar_find_free_time,
    calendar_get_event,
    calendar_create_event,
    calendar_update_event,
    calendar_delete_event,
    reminders_health,
    reminders_list_lists,
    reminders_create_list,
    reminders_delete_list,
    reminders_list_reminders,
    reminders_get_reminder,
    reminders_create_reminder,
    reminders_update_reminder,
    reminders_complete_reminder,
    reminders_uncomplete_reminder,
    reminders_delete_reminder,
    shortcuts_health,
    shortcuts_list_shortcuts,
    shortcuts_list_folders,
    shortcuts_view_shortcut,
    shortcuts_run_shortcut,
    files_health,
    files_list_allowed_roots,
    files_list_directory,
    files_search_files,
    files_get_file_info,
    files_read_text_file,
    files_recent_files,
    files_get_tags,
    files_list_recent_locations,
    files_get_icloud_status,
    files_create_folder,
    files_replace_text,
    files_move_path,
    files_open_path,
    files_reveal_in_finder,
    files_set_tags,
    files_add_tags,
    files_remove_tags,
    files_delete_path,
    system_health,
    system_status,
    system_get_device_info,
    system_get_battery,
    system_get_frontmost_app,
    system_list_running_apps,
    system_get_clipboard,
    system_list_settings_domains,
    system_get_appearance_settings,
    system_get_accessibility_settings,
    system_get_dock_settings,
    system_get_finder_settings,
    system_get_settings_snapshot,
    system_get_focus_status,
    system_get_context_snapshot,
    system_read_preference_domain,
    system_set_appearance_mode,
    system_set_show_all_extensions,
    system_set_show_hidden_files,
    system_set_finder_path_bar,
    system_set_finder_status_bar,
    system_set_dock_autohide,
    system_set_dock_show_recents,
    system_set_reduce_motion,
    system_set_increase_contrast,
    system_set_reduce_transparency,
    system_set_clipboard,
    system_show_notification,
    system_open_application,
    system_gui_list_menu_bar_items,
    system_gui_click_menu_path,
    system_gui_press_keys,
    system_gui_type_text,
    system_gui_click_button,
    system_gui_choose_popup_value,
    maps_health,
    maps_search_places,
    maps_get_directions,
    maps_build_maps_link,
    maps_open_directions_in_maps,
    contacts_health,
    contacts_list_contacts,
    contacts_create_contact,
    contacts_update_contact,
    contacts_delete_contact,
    contacts_search_contacts,
    contacts_get_contact,
    contacts_resolve_message_recipient,
    notes_health,
    notes_list_accounts,
    notes_list_folders,
    notes_list_notes,
    notes_get_note,
    notes_search_notes,
    notes_create_note,
    notes_append_to_note,
    notes_update_note,
    notes_delete_note,
    notes_move_note,
    notes_create_folder,
    notes_rename_folder,
    notes_delete_folder,
    notes_list_attachments,
    messages_health,
    messages_list_conversations,
    messages_get_conversation,
    messages_search_messages,
    messages_get_message,
    messages_list_attachments,
    messages_send_message,
    messages_reply_in_conversation,
    messages_send_attachment,
    messages_mark_conversation_read,
]

STANDALONE_SERVERS: dict[str, AppleMCPServer] = {
    "calendar": calendar_server,
    "contacts": contacts_server,
    "files": files_server,
    "mail": create_mail_server(),
    "maps": maps_server,
    "messages": messages_server,
    "notes": notes_server,
    "reminders": reminders_server,
    "shortcuts": shortcuts_server,
    "system": system_server,
}

DELEGATED_DESCRIPTION_OVERRIDES = {
    "notes_append_to_note": "Append plain text to an existing note without replacing its current content. Pass the text as body.",
}


def standalone_tool(name: str) -> LazyTool:
    """Return the standalone server's registration for a delegated tool name."""
    server = STANDALONE_SERVERS[name.split("_", 1)[0]]
    tool = server._tool_manager.get_tool(name)
    if not isinstance(tool, LazyTool):
        raise LookupError(f"{name} is not registered on its standalone server")
    return tool


def _register_delegated_tool(tool_fn: FunctionType) -> None:
    name = tool_fn.__name__
    source = standalone_tool(name)
    mcp.add_tool(
        tool_fn,
        name=name,
        title=source.title,
        description=DELEGATED_DESCRIPTION_OVERRIDES.get(name, source.description),
        annotations=source.annotations,
        structured_output=True,
    )
    registered = mcp._tool_manager.get_tool(name)
    assert isinstance(registered, LazyTool)
    registered.described_by = source


for tool_fn in UNIFIED_TOOL_FUNCTIONS:
    _register_delegated_tool(tool_fn)

mcp.resource(
    "mail://mailboxes",
    name="mailboxes_snapshot",
    title="Mailboxes",
    description="Current Apple Mail mailboxes.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.9),
)(_mailboxes_resource)

mcp.resource(
    "files://allowed-roots",
    name="files_allowed_roots",
    title="Allowed File Roots",
    description="The file system roots this MCP server is allowed to access.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.85),
)(files_allowed_roots_resource)

mcp.resource(
    "files://recent",
    name="files_recent",
    title="Recent Files",
    description="A compact snapshot of recently modified files inside the allowed roots.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)(files_recent_resource)

mcp.resource(
    "system://status",
    name="system_status",
    title="System Status",
    description="A compact macOS system status snapshot.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)(system_status_resource)

mcp.resource(
    "system://settings",
    name="system_settings",
    title="System Settings Snapshot",
    description="A read-only snapshot of appearance, accessibility, Dock, and Finder settings.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.78),
)(system_settings_resource)

mcp.resource(
    "system://applications",
    name="system_applications",
    title="Running Applications",
    description="Currently running foreground applications on macOS.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.7),
)(system_applications_resource)

mcp.resource(
    "maps://status",
    name="maps_status",
    title="Maps Status",
    description="Apple Maps helper availability and supported transport modes.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.7),
)(maps_status_resource)

mcp.resource(
    "contacts://directory",
    name="contacts_directory",
    title="Contacts Directory",
    description="Current Apple Contacts directory snapshot.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.85),
)(contacts_directory_resource)

mcp.resource(
    "contacts://contact/{contact_id}",
    name="contacts_detail",
    title="Contact Detail",
    description="A single Apple Contacts record.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.75),
)(contacts_contact_resource)

mcp.resource(
    "calendar://calendars",
    name="calendar_list_snapshot",
    title="Calendar List",
    description="Current Apple Calendar calendars.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.9),
)(calendar_calendars_resource)

mcp.resource(
    "calendar://events/today",
    name="calendar_today_snapshot",
    title="Today's Events",
    description="A compact snapshot of today's Apple Calendar events.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)(calendar_events_today_resource)

mcp.resource(
    "reminders://lists",
    name="reminder_lists",
    title="Reminder Lists",
    description="Current Apple Reminders lists.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.9),
)(reminders_lists_resource)

mcp.resource(
    "reminders://today",
    name="reminders_today",
    title="Upcoming Reminders",
    description="A compact snapshot of upcoming Apple Reminders tasks.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)(reminders_today_resource)

mcp.resource(
    "shortcuts://all",
    name="shortcuts_all",
    title="All Shortcuts",
    description="Current Apple Shortcuts folders and shortcuts.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)(shortcuts_all_resource)

mcp.resource(
    "shortcuts://folder/{folder_name}",
    name="shortcuts_folder",
    title="Shortcuts Folder",
    description="Shortcuts in a specific Apple Shortcuts folder.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.7),
)(shortcuts_folder_resource)

mcp.resource(
    "notes://folders",
    name="notes_folders_snapshot",
    title="Note Folders",
    description="Current Apple Notes folders.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)(notes_folders_resource)

mcp.resource(
    "notes://recent",
    name="notes_recent_snapshot",
    title="Recent Notes",
    description="A compact snapshot of recently modified Apple Notes notes.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)(notes_recent_resource)

mcp.resource(
    "notes://note/{note_id}",
    name="notes_note_detail",
    title="Note Detail",
    description="A single Apple Notes note.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.7),
)(notes_note_resource)

mcp.resource(
    "messages://conversations/recent",
    name="messages_recent",
    title="Recent Conversations",
    description="Recent Apple Messages conversations when history access is available.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)(messages_recent_resource)

mcp.resource(
    "messages://conversation/{chat_id}",
    name="messages_conversation",
    title="Conversation Snapshot",
    description="A paginated Apple Messages conversation snapshot.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.7),
)(messages_conversation_resource)

mcp.resource(
    "messages://unread",
    name="messages_unread",
    title="Unread Conversations",
    description="Unread Apple Messages conversations when history access is available.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.7),
)(messages_unread_resource)

mcp.prompt(name="mail_inbox_triage", title="Triage Inbox", description="Review inbox state and suggest the next Mail actions.")(mail_inbox_triage_prompt_text)
mcp.prompt(name="mail_draft_reply", title="Draft Reply", description="Find the right email and draft a reply with Apple Mail.")(mail_draft_reply_prompt_text)
mcp.prompt(name="calendar_plan_today", title="Plan Today", description="Review today in Apple Calendar and build a concise plan.")(calendar_plan_today_prompt)
mcp.prompt(name="calendar_prepare_agenda", title="Prepare Agenda", description="Prepare a meeting agenda from Apple Calendar context.")(calendar_prepare_agenda_prompt)
mcp.prompt(name="reminders_plan_today", title="Plan Today", description="Plan today using Apple Reminders lists and due items.")(reminders_plan_today_prompt)
mcp.prompt(name="reminders_inbox_triage", title="Triage Reminder Inbox", description="Triage Apple Reminders and organize follow-up work.")(reminders_inbox_triage_prompt)
mcp.prompt(name="files_prepare_attachment", title="Prepare Attachment", description="Locate the right local file before attaching or referencing it.")(files_prepare_attachment_prompt)
mcp.prompt(name="files_organize_workspace", title="Organize Workspace", description="Inspect and organize local folders inside the allowed roots.")(files_organize_workspace_prompt)
mcp.prompt(name="system_capture_context", title="Capture System Context", description="Capture frontmost app, battery, and running app context before acting.")(system_capture_context_prompt)
mcp.prompt(name="maps_plan_route", title="Plan Route", description="Find the right place and estimate travel before scheduling or messaging.")(maps_plan_route_prompt)
mcp.prompt(name="shortcuts_choose_and_run", title="Choose and Run Shortcut", description="Choose the right Apple Shortcut before running it.")(shortcuts_choose_and_run_prompt)
mcp.prompt(name="shortcuts_run_with_input", title="Run Shortcut With Structured Input", description="Prepare structured input for an Apple Shortcut run.")(shortcuts_run_with_input_prompt)
mcp.prompt(name="shortcuts_follow_up", title="Use Shortcut Output", description="Interpret Apple Shortcut output and decide the next action.")(shortcuts_follow_up_prompt)
mcp.prompt(name="notes_find_reference", title="Find Referenced Note", description="Find the right Apple Note for reference material.")(notes_find_reference_prompt)
mcp.prompt(name="notes_organize_topic", title="Organize Notes by Topic", description="Organize Apple Notes around a topic or project.")(notes_organize_topic_prompt)
mcp.prompt(name="notes_create_from_conversation", title="Create Note from Conversation", description="Create a note from conversation context.")(notes_create_from_conversation_prompt)
mcp.prompt(name="notes_cleanup", title="Clean Up Notes", description="Clean up and consolidate Apple Notes content.")(notes_cleanup_prompt)
mcp.prompt(name="messages_triage_unread", title="Triage Unread", description="Review unread Apple Messages and prioritize replies.")(messages_triage_unread_prompt)
mcp.prompt(name="messages_summarize_thread", title="Summarize Thread", description="Summarize an Apple Messages conversation thread.")(messages_summarize_thread_prompt)
mcp.prompt(name="messages_draft_reply", title="Draft Reply", description="Draft an Apple Messages reply from thread context.")(messages_draft_reply_prompt)
mcp.prompt(name="contacts_prepare_message_recipient", title="Prepare Message Recipient", description="Resolve the right Apple Contacts recipient before messaging.")(contacts_prepare_message_recipient_prompt)


@mcp.tool(
    title="Apple List Prompts",
    description="Fallback prompt discovery tool for clients that only support tools.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def apple_list_prompts() -> ApplePromptList:
    prompts = await mcp.list_prompts()
    return {
        "ok": True,
        "prompts": [
            {
                "name": prompt.name,
                "title": prompt.title,
                "description": prompt.description,
                "arguments": [argument.model_dump(mode="json") for argument in prompt.arguments or []],
            }
            for prompt in prompts
        ],
        "count": len(prompts),
    }


@mcp.tool(
    title="Apple Get Prompt",
    description="Fallback prompt rendering tool for clients that only support tools.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def apple_get_prompt(name: Annotated[str, Field(description="Prompt name from apple_list_prompts.")], arguments_json: Annotated[str | None, Field(description="Optional prompt arguments as a JSON object string, for example {\"topic\": \"launch\"}.")] = None) -> ApplePrompt | AppleErrorResponse:
    try:
        arguments = json.loads(arguments_json) if arguments_json else None
    except json.JSONDecodeError as exc:
        return _apple_error_response("INVALID_PROMPT_ARGUMENTS", f"arguments_json is not valid JSON: {exc}", "Pass a JSON object string or omit arguments_json.")
    try:
        prompt = await mcp.get_prompt(name, arguments)
    except Exception as exc:
        return _apple_error_response("PROMPT_LOOKUP_FAILED", str(exc), "Call apple_list_prompts first to inspect the available prompt names.")
    if isinstance(prompt, types.InputRequiredResult):
        return _apple_error_response(
            "PROMPT_INPUT_REQUIRED",
            f"Prompt '{name}' needs input from the client before it can render.",
            "Request this prompt through prompts/get with a client that supports input requests.",
        )
    return {
        "ok": True,
        "name": name,
        "description": prompt.description,
        "messages": render_messages(prompt.messages),
        "message_count": len(prompt.messages),
    }


TOOL_DISCOVERY = install_search_first_discovery(
    mcp,
    server_name="Apple Tools MCP",
    domain="apple",
    list_all_tools=mcp.catalog,
    # Words people use that the tools' own texts lack: "unread" found only the tools that mark things as read.
    metadata={
        "mail_search_messages": ToolSearchMetadata(aliases=("unread mail", "unread email"), tags=("unread",)),
        "messages_list_conversations": ToolSearchMetadata(aliases=("unread messages", "unread texts"), tags=("unread",)),
        "messages_reply_in_conversation": ToolSearchMetadata(aliases=("send group message", "send group text", "send message to group chat"), tags=("group", "send")),
    },
)


def main() -> None:
    if sys.argv[1:2] == ["setup"]:
        from apple_agent_mcp.setup import main as run_setup

        sys.exit(run_setup(sys.argv[2:]))
    if sys.argv[1:2] == ["doctor"]:
        from apple_agent_mcp.doctor import main as run_doctor

        sys.exit(run_doctor(sys.argv[2:]))
    settings = load_settings()
    logging.basicConfig(level=python_log_level(settings.log_level))
    conformance_value = os.environ.get("APPLE_AGENT_MCP_CONFORMANCE_MODE", "").strip().lower()
    conformance_mode = conformance_value in {"1", "true", "yes", "on", "legacy"}
    if conformance_mode:
        enable_conformance_mode(mcp)
    mcp.shorten_tool_list(settings.tool_list)
    if settings.transport == "stdio":
        mcp.run(transport="stdio")
        return
    mcp.settings.log_level = mcp_log_level(settings.log_level)
    mcp.run(
        transport="streamable-http",
        host=require_loopback_host(settings.host),
        port=settings.port,
        json_response=not conformance_mode,
        stateless_http=False,
    )
