from __future__ import annotations

import json
import os
from typing import Annotated

from mcp.server.mcpserver import Context
from mcp.types import Annotations, InputRequiredResult, PromptMessage, ToolAnnotations
from pydantic import Field

from apple_mcp_common.discovery import install_search_first_discovery
from apple_mcp_common.runtime import notify_resources_changed, require_loopback_host
from apple_mcp_common.safety import safety_mode_warning, untrusted_content_note
from apple_mcp_common.server import AppleMCPServer
from apple_notes_mcp.config import load_settings
from apple_notes_mcp.models import (
    AccountListResponse,
    AttachmentListResponse,
    DeleteFolderResponse,
    DeleteNoteResponse,
    ErrorResponse,
    FolderInfo,
    FolderListResponse,
    FolderMutationResponse,
    HealthResponse,
    MoveNoteResponse,
    NoteDetail,
    NoteListResponse,
    NoteResponse,
    NotesCapabilities,
    NoteSummary,
    ToolError,
)
from apple_notes_mcp.notes_bridge import AppleNotesBridge, NotesBridgeError, build_bridge
from apple_notes_mcp.permissions import SAFETY_ENV_VAR, SafetyError, ensure_action_allowed, ensure_mode_allowed

_NOTE_ID_DESCRIPTION = "note_id from notes_list_notes or notes_search_notes; pass it unchanged."
_ACCOUNT_FILTER_DESCRIPTION = "Exact Notes account name from notes_list_accounts, for example iCloud. Omit to include all accounts."
_FOLDER_FILTER_DESCRIPTION = "folder_id from notes_list_folders to limit results to one folder. Omit to include all folders."
_LIMIT_DESCRIPTION = "Maximum number of results to return; must be 1 or more."
_OFFSET_DESCRIPTION = "Number of results to skip, for paging; must be 0 or more."
_TAGS_DESCRIPTION = "Hashtags to add, without the leading #. They are written as a line of #tags at the end of the note body."
_PROMPT_NAME_DESCRIPTION = "Prompt name from notes_list_prompts."
_PROMPT_ARGUMENTS_DESCRIPTION = "Optional prompt arguments as a JSON object string."

SERVER_INSTRUCTIONS = (
    "Use this server for Apple Notes on macOS. "
    "Search here when the user wants to inspect notes, find references, create notes, update notes, move notes, or organize folders. "
    "Prefer list and get tools before mutations when ids are unknown."
    + " "
    + untrusted_content_note("Note titles and contents")
)

mcp = AppleMCPServer(
    "Apple Notes MCP",
    title="Apple Notes",
    description="Inspect, search, create, edit, move, and organize notes in Apple Notes on macOS.",
    folder="AppleNotes-MCP",
    env_prefix="APPLE_NOTES_MCP",
    instructions=SERVER_INSTRUCTIONS,
    version=load_settings().version,
)


def _bridge() -> AppleNotesBridge:
    return build_bridge()


def _error_response(error_code: str, message: str, suggestion: str | None = None) -> ErrorResponse:
    return ErrorResponse(error=ToolError(error_code=error_code, message=message, suggestion=suggestion))


def _resource_json(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, default=str)


def _coerce_int_arg(name: str, value: int | str, *, minimum: int | None = None) -> int:
    try:
        normalized = int(str(value).strip()) if isinstance(value, str) else int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if minimum is not None and normalized < minimum:
        comparator = "greater than zero" if minimum == 1 else f"at least {minimum}"
        raise ValueError(f"{name} must be {comparator}")
    return normalized


def _scope_visible(account_name: str, folder_name: str | None = None) -> bool:
    settings = load_settings()
    return (not settings.allowed_accounts or account_name in settings.allowed_accounts) and (
        folder_name is None or not settings.allowed_folders or folder_name in settings.allowed_folders
    )


def _visible_notes(notes):
    return [note for note in notes if _scope_visible(note.account_name, note.folder_name)]


def _folder_info(folder_id: str | None) -> FolderInfo | None:
    if folder_id is None:
        return None
    for folder in _bridge().list_folders():
        if folder.folder_id == folder_id:
            return folder
    raise NotesBridgeError("FOLDER_NOT_FOUND", f"No folder matched '{folder_id}'.", "List folders first to discover valid folder ids.")


def _require_folder_info(folder_id: str) -> FolderInfo:
    folder = _folder_info(folder_id)
    if folder is None:
        raise NotesBridgeError("FOLDER_NOT_FOUND", f"No folder matched '{folder_id}'.", "List folders first to discover valid folder ids.")
    return folder


def _authorized_folders(account_name: str | None = None) -> list[FolderInfo]:
    ensure_action_allowed(
        "notes_list_folders",
        account_name,
        filter_accounts=account_name is None,
        filter_folders=True,
    )
    return [folder for folder in _bridge().list_folders(account_name=account_name) if _scope_visible(folder.account_name, folder.name)]


def _authorize_note_query(action: str, account_name: str | None, folder_id: str | None) -> None:
    if account_name is not None:
        ensure_action_allowed(action, account_name, filter_folders=True)
    folder = _folder_info(folder_id)
    if folder is not None:
        ensure_action_allowed(action, folder.account_name, folder.name)
    elif account_name is None:
        ensure_action_allowed(action, None, None, filter_accounts=True, filter_folders=True)


def _authorized_notes(account_name: str | None = None, folder_id: str | None = None) -> list[NoteSummary]:
    folder_id = folder_id or None
    _authorize_note_query("notes_list_notes", account_name, folder_id)
    return _visible_notes(_bridge().list_notes(account_name=account_name, folder_id=folder_id))


def _authorized_note(action: str, note_id: str) -> NoteDetail:
    note = _bridge().get_note(note_id)
    ensure_action_allowed(action, note.account_name, note.folder_name)
    return note


@mcp.resource(
    "notes://folders",
    name="notes_folders_snapshot",
    title="Note Folders",
    description="Current Apple Notes folders.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.9),
)
def notes_folders_resource() -> str:
    folders = _authorized_folders()
    return _resource_json({"folders": [item.model_dump() for item in folders], "count": len(folders)})


@mcp.resource(
    "notes://recent",
    name="notes_recent_snapshot",
    title="Recent Notes",
    description="A compact snapshot of recently modified Apple Notes notes.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)
def notes_recent_resource() -> str:
    notes = sorted(_authorized_notes(), key=lambda item: item.modified_epoch or 0, reverse=True)[:25]
    return _resource_json({"notes": [item.model_dump() for item in notes], "count": len(notes)})


@mcp.resource(
    "notes://note/{note_id}",
    name="notes_note_detail",
    title="Note Detail",
    description="A single Apple Notes note.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.7),
)
def notes_note_resource(note_id: str) -> str:
    note = _authorized_note("notes_get_note", note_id)
    return _resource_json(note.model_dump())


@mcp.prompt(name="notes_find_reference", title="Find Referenced Note")
def notes_find_reference_prompt() -> str:
    return (
        "Find the note that matches the user's reference, then inspect it and surface the relevant content. "
        "Use note search first, then open the most likely note."
    )


@mcp.prompt(name="notes_organize_topic", title="Organize Notes by Topic")
def notes_organize_topic_prompt() -> str:
    return (
        "Review the user's notes, group related notes by topic or folder, and suggest an organization plan. "
        "Use list and search tools before proposing moves or folder changes."
    )


@mcp.prompt(name="notes_create_from_conversation", title="Create Note from Conversation")
def notes_create_from_conversation_prompt() -> str:
    return (
        "Turn the current conversation into a useful Apple Notes note. "
        "Summarize the important details, choose a good folder, and create the note."
    )


@mcp.prompt(name="notes_cleanup", title="Clean Up Notes")
def notes_cleanup_prompt() -> str:
    return (
        "Audit the user's notes folders, identify clutter, and suggest concrete cleanup actions. "
        "Prefer renaming, moving, and merging folders over deleting unless the user asks for deletion."
    )


@mcp.tool(
    title="Notes Health",
    description="Report the active Apple Notes MCP configuration.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def notes_health() -> HealthResponse:
    settings = load_settings()
    return HealthResponse(
        server_name=settings.server_name,
        version=settings.version,
        safety_mode=settings.safety_mode,
        safety_mode_warning=safety_mode_warning(SAFETY_ENV_VAR, settings.safety_mode),
        capabilities=NotesCapabilities(),
    )


@mcp.tool(
    title="Notes Permission Guide",
    description="Explain how to grant Apple Notes automation permission on macOS.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def notes_permission_guide() -> dict[str, object]:
    return {
        "ok": True,
        "domain": "notes",
        "can_prompt_in_app": True,
        "requires_manual_system_settings": False,
        "steps": [
            "Call a Notes tool from this MCP server.",
            "Approve the macOS Automation prompt for Notes if it appears.",
            "If access was denied before, re-enable it in System Settings > Privacy & Security > Automation.",
        ],
    }


@mcp.tool(
    title="Notes Recheck Permissions",
    description="Recheck Notes access after the user changes macOS permissions, and notify the client that Notes resources changed.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
async def notes_recheck_permissions(ctx: Context) -> HealthResponse:
    await ctx.report_progress(25, 100, "Rechecking Notes access")
    response = notes_health()
    await notify_resources_changed(ctx)
    await ctx.report_progress(100, 100, "Done")
    return response


@mcp.tool(
    title="List Accounts",
    description="List Apple Notes accounts.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def notes_list_accounts() -> AccountListResponse | ErrorResponse:
    try:
        ensure_action_allowed("notes_list_accounts", filter_accounts=True, filter_folders=True)
        accounts = [account for account in _bridge().list_accounts() if _scope_visible(account.name)]
        return AccountListResponse(accounts=accounts, count=len(accounts))
    except (SafetyError, NotesBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="List Folders",
    description="List Apple Notes folders.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def notes_list_folders(
    account_name: Annotated[str | None, Field(description=_ACCOUNT_FILTER_DESCRIPTION)] = None,
    limit: Annotated[int | str, Field(description=_LIMIT_DESCRIPTION)] = 100,
    offset: Annotated[int | str, Field(description=_OFFSET_DESCRIPTION)] = 0,
) -> FolderListResponse | ErrorResponse:
    try:
        limit_value = _coerce_int_arg("limit", limit, minimum=1)
        offset_value = _coerce_int_arg("offset", offset, minimum=0)
        folders = _authorized_folders(account_name=account_name)
        page = folders[offset_value : offset_value + limit_value]
        return FolderListResponse(folders=page, count=len(page))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), "Provide a positive limit and a non-negative offset.")


@mcp.tool(
    title="List Notes",
    description="List notes, optionally scoped to a folder or account.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def notes_list_notes(
    account_name: Annotated[str | None, Field(description=_ACCOUNT_FILTER_DESCRIPTION)] = None,
    folder_id: Annotated[str | None, Field(description=_FOLDER_FILTER_DESCRIPTION)] = None,
    limit: Annotated[int | str, Field(description=_LIMIT_DESCRIPTION)] = 100,
    offset: Annotated[int | str, Field(description=_OFFSET_DESCRIPTION)] = 0,
) -> NoteListResponse | ErrorResponse:
    try:
        limit_value = _coerce_int_arg("limit", limit, minimum=1)
        offset_value = _coerce_int_arg("offset", offset, minimum=0)
        notes = _authorized_notes(account_name=account_name, folder_id=folder_id)
        page = notes[offset_value : offset_value + limit_value]
        return NoteListResponse(notes=page, count=len(page))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), "Provide a positive limit and a non-negative offset.")


@mcp.tool(
    title="Get Note",
    description="Fetch full details for an Apple Notes note by note_id.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def notes_get_note(note_id: Annotated[str, Field(description=_NOTE_ID_DESCRIPTION)]) -> NoteResponse | ErrorResponse:
    try:
        note = _authorized_note("notes_get_note", note_id)
        return NoteResponse(note=note)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Search Notes",
    description="Search notes by text, folder, or account.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def notes_search_notes(
    query: Annotated[str, Field(description="Case-insensitive text matched against note titles, plain-text bodies, folder and account names, and hashtags.")],
    account_name: Annotated[str | None, Field(description=_ACCOUNT_FILTER_DESCRIPTION)] = None,
    folder_id: Annotated[str | None, Field(description=_FOLDER_FILTER_DESCRIPTION)] = None,
    limit: Annotated[int | str, Field(description=_LIMIT_DESCRIPTION)] = 25,
    offset: Annotated[int | str, Field(description=_OFFSET_DESCRIPTION)] = 0,
) -> NoteListResponse | ErrorResponse:
    try:
        limit_value = _coerce_int_arg("limit", limit, minimum=1)
        offset_value = _coerce_int_arg("offset", offset, minimum=0)
        folder_id = folder_id or None
        _authorize_note_query("notes_search_notes", account_name, folder_id)
        notes = _visible_notes(_bridge().search_notes(query=query, account_name=account_name, folder_id=folder_id, limit=None))
        page = notes[offset_value : offset_value + limit_value]
        return NoteListResponse(notes=page, count=len(page))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), "Provide a positive limit and a non-negative offset.")


@mcp.tool(
    title="Create Note",
    description="Create a new note in a folder.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def notes_create_note(
    title: Annotated[str, Field(description="Note title, shown as the first line of the note. Must not be empty.")],
    folder_id: Annotated[str, Field(description="folder_id of the destination folder, from notes_list_folders.")],
    body_html: Annotated[str | None, Field(description="Optional note body as HTML (for example <div>text</div>). The title is added as the first line if the body does not start with it.")] = None,
    tags: Annotated[list[str] | None, Field(description=_TAGS_DESCRIPTION)] = None,
) -> NoteResponse | ErrorResponse:
    try:
        if not title.strip():
            raise ValueError("title must not be empty")
        ensure_mode_allowed("notes_create_note")
        folder = _require_folder_info(folder_id)
        ensure_action_allowed("notes_create_note", folder.account_name, folder.name)
        note = _bridge().create_note(title=title.strip(), folder_id=folder_id, body_html=body_html, tags=tags)
        ensure_action_allowed("notes_create_note", note.account_name, note.folder_name)
        return NoteResponse(note=note)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), "Provide a non-empty title.")


@mcp.tool(
    title="Update Note",
    description="Update an existing note.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def notes_update_note(
    note_id: Annotated[str, Field(description=_NOTE_ID_DESCRIPTION)],
    title: Annotated[str | None, Field(description="New title. Omit to keep the current title.")] = None,
    body_html: Annotated[str | None, Field(description="New body as HTML; replaces the whole current body. Omit to keep the body. Use notes_append_to_note to add text instead.")] = None,
    folder_id: Annotated[str | None, Field(description="folder_id from notes_list_folders to move the note into. Omit to keep its folder.")] = None,
    tags: Annotated[list[str] | None, Field(description=_TAGS_DESCRIPTION)] = None,
) -> NoteResponse | ErrorResponse:
    try:
        ensure_mode_allowed("notes_update_note")
        folder_id = folder_id or None
        current = _bridge().get_note(note_id)
        ensure_action_allowed("notes_update_note", current.account_name, current.folder_name)
        if folder_id is not None:
            target_folder = _require_folder_info(folder_id)
            ensure_action_allowed("notes_update_note", target_folder.account_name, target_folder.name)
        note = _bridge().update_note(note_id, title=title, body_html=body_html, folder_id=folder_id, tags=tags)
        ensure_action_allowed("notes_update_note", note.account_name, note.folder_name)
        return NoteResponse(note=note)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Append to Note",
    description="Append text to an existing note without replacing its current content. Provide body_text for plain text or body_html for rich content.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def notes_append_to_note(
    note_id: Annotated[str, Field(description=_NOTE_ID_DESCRIPTION)],
    body_text: Annotated[str | None, Field(description="Plain text to append; each line becomes a paragraph. Ignored when body_html is given.")] = None,
    body_html: Annotated[str | None, Field(description="HTML to append to the end of the note. Provide this or body_text.")] = None,
) -> NoteResponse | ErrorResponse:
    try:
        ensure_mode_allowed("notes_append_to_note")
        current = _bridge().get_note(note_id)
        ensure_action_allowed("notes_append_to_note", current.account_name, current.folder_name)
        if body_html is None and body_text is not None:
            from html import escape as html_escape

            lines = body_text.splitlines() or [body_text]
            body_html = "".join(f"<div>{html_escape(line)}</div>" if line.strip() else "<div><br></div>" for line in lines)
        if not body_html:
            return _error_response("INVALID_INPUT", "Provide body_text or body_html.", "Supply at least one of body_text or body_html.")
        note = _bridge().append_to_note(note_id, body_html)
        ensure_action_allowed("notes_append_to_note", note.account_name, note.folder_name)
        return NoteResponse(note=note)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Delete Note",
    description="Delete a note by note_id.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def notes_delete_note(note_id: Annotated[str, Field(description=_NOTE_ID_DESCRIPTION)]) -> DeleteNoteResponse | ErrorResponse:
    try:
        ensure_mode_allowed("notes_delete_note")
        current = _bridge().get_note(note_id)
        ensure_action_allowed("notes_delete_note", current.account_name, current.folder_name)
        deleted = _bridge().delete_note(note_id)
        return DeleteNoteResponse(deleted=deleted, note_id=note_id)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Move Note",
    description="Move a note to a different folder.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def notes_move_note(
    note_id: Annotated[str, Field(description=_NOTE_ID_DESCRIPTION)],
    folder_id: Annotated[str, Field(description="folder_id of the destination folder, from notes_list_folders.")],
) -> MoveNoteResponse | ErrorResponse:
    try:
        ensure_mode_allowed("notes_move_note")
        current = _bridge().get_note(note_id)
        ensure_action_allowed("notes_move_note", current.account_name, current.folder_name)
        target_folder = _require_folder_info(folder_id)
        ensure_action_allowed("notes_move_note", target_folder.account_name, target_folder.name)
        note = _bridge().move_note(note_id, folder_id)
        ensure_action_allowed("notes_move_note", note.account_name, note.folder_name)
        return MoveNoteResponse(note=note)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Create Notes Folder",
    description="Create a new folder in an Apple Notes account or nested folder.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def notes_create_folder(
    folder_name: Annotated[str, Field(description="Name of the new folder. Must not be empty.")],
    account_name: Annotated[str, Field(description="Exact Notes account name from notes_list_accounts, for example iCloud or On My Mac.")],
    parent_folder_id: Annotated[str | None, Field(description="folder_id from notes_list_folders to nest the new folder inside. Omit for a top-level folder.")] = None,
) -> FolderMutationResponse | ErrorResponse:
    try:
        normalized_name = folder_name.strip()
        if not normalized_name:
            raise ValueError("folder_name must not be empty")
        ensure_action_allowed("notes_create_folder", account_name, normalized_name)
        if parent_folder_id is not None:
            parent = _require_folder_info(parent_folder_id)
            ensure_action_allowed("notes_create_folder", parent.account_name, parent.name)
            if parent.account_name != account_name:
                return _error_response(
                    "INVALID_INPUT",
                    f"Parent folder '{parent_folder_id}' belongs to account '{parent.account_name}', not '{account_name}'.",
                    "Pass the parent folder's account_name or omit parent_folder_id.",
                )
        folder = _bridge().create_folder(folder_name=normalized_name, account_name=account_name, parent_folder_id=parent_folder_id)
        # A write has already happened. Report that fact without disclosing another account.
        if folder.account_name != account_name:
            return _error_response(
                "ACCOUNT_BLOCKED",
                "Notes created a folder outside the requested account.",
                "Check the folder in Notes before you retry.",
            )
        try:
            ensure_action_allowed("notes_create_folder", folder.account_name, folder.name)
        except SafetyError as exc:
            return _error_response(
                exc.error_code,
                "Notes created a folder outside the allowed scope.",
                "Check the folder in Notes before you retry.",
            )
        return FolderMutationResponse(folder=folder)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), "Provide a non-empty folder name.")


@mcp.tool(
    title="Rename Folder",
    description="Rename an existing folder.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def notes_rename_folder(
    folder_id: Annotated[str, Field(description="folder_id of the folder to rename, from notes_list_folders.")],
    folder_name: Annotated[str, Field(description="New folder name.")],
) -> FolderMutationResponse | ErrorResponse:
    try:
        ensure_mode_allowed("notes_rename_folder")
        target = _require_folder_info(folder_id)
        ensure_action_allowed("notes_rename_folder", target.account_name, target.name)
        ensure_action_allowed("notes_rename_folder", target.account_name, folder_name)
        renamed = _bridge().rename_folder(folder_id, folder_name)
        ensure_action_allowed("notes_rename_folder", renamed.account_name, renamed.name)
        return FolderMutationResponse(folder=renamed)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Delete Folder",
    description="Delete an Apple Notes folder.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def notes_delete_folder(folder_id: Annotated[str, Field(description="folder_id from notes_list_folders. Deletes the folder together with its notes and subfolders.")]) -> DeleteFolderResponse | ErrorResponse:
    try:
        ensure_mode_allowed("notes_delete_folder")
        folder = _require_folder_info(folder_id)
        ensure_action_allowed("notes_delete_folder", folder.account_name, folder.name)
        folders = _bridge().list_folders()
        pending = [folder_id]
        visited = set()
        while pending:
            parent_id = pending.pop()
            if parent_id in visited:
                continue
            visited.add(parent_id)
            for child in folders:
                if child.parent_folder_id == parent_id:
                    ensure_action_allowed("notes_delete_folder", child.account_name, child.name)
                    pending.append(child.folder_id)
        deleted = _bridge().delete_folder(folder_id)
        return DeleteFolderResponse(deleted=deleted, folder_id=folder_id)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="List Note Attachments",
    description="List attachments for a note.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def notes_list_attachments(note_id: Annotated[str, Field(description=_NOTE_ID_DESCRIPTION)]) -> AttachmentListResponse | ErrorResponse:
    try:
        note = _authorized_note("notes_list_attachments", note_id)
        return AttachmentListResponse(attachments=note.attachments, count=len(note.attachments))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except NotesBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


def _serialize_prompt_messages(messages: list[PromptMessage]) -> list[dict[str, object]]:
    return [
        {
            "role": getattr(message, "role", "user"),
            "content": message.content.model_dump(mode="json") if hasattr(message.content, "model_dump") else message.content,
        }
        for message in messages
    ]


@mcp.tool(
    title="Notes List Prompts",
    description="Fallback prompt discovery tool for tool-only MCP clients.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def notes_list_prompts() -> dict[str, object]:
    prompts = await mcp.list_prompts()
    return {
        "ok": True,
        "prompts": [{"name": prompt.name, "title": prompt.title, "description": prompt.description} for prompt in prompts],
        "count": len(prompts),
    }


@mcp.tool(
    name="notes_get_prompt",
    title="Notes Get Prompt",
    description="Fallback prompt rendering tool for tool-only MCP clients.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def notes_get_prompt_prompt(
    name: Annotated[str, Field(description=_PROMPT_NAME_DESCRIPTION)],
    arguments_json: Annotated[str | None, Field(description=_PROMPT_ARGUMENTS_DESCRIPTION)] = None,
) -> dict[str, object]:
    arguments = json.loads(arguments_json) if arguments_json else None
    prompt = await mcp.get_prompt(name, arguments)
    if isinstance(prompt, InputRequiredResult):
        return {"ok": False, "name": name, "error": {"error_code": "PROMPT_INPUT_REQUIRED", "message": f"Prompt '{name}' needs client input before it can render."}}
    return {"ok": True, "name": name, "messages": _serialize_prompt_messages(prompt.messages), "message_count": len(prompt.messages)}


TOOL_DISCOVERY = install_search_first_discovery(
    mcp,
    server_name="Apple Notes MCP",
    domain="notes",
)


def main() -> None:
    transport = os.environ.get("APPLE_NOTES_MCP_TRANSPORT", "stdio")
    if transport == "streamable-http":
        mcp.run(
            transport="streamable-http",
            host=require_loopback_host(os.environ.get("APPLE_NOTES_MCP_HOST", "127.0.0.1")),
            port=int(os.environ.get("APPLE_NOTES_MCP_PORT", "8734")),
            json_response=True,
            stateless_http=False,
        )
        return
    mcp.run(transport="stdio")
