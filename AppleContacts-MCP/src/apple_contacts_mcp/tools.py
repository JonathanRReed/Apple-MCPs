from __future__ import annotations

import json
import os
from typing import Annotated, Literal

from mcp.server.mcpserver import Context
from mcp.types import Annotations, InputRequiredResult, PromptMessage, ToolAnnotations
from pydantic import Field

from apple_contacts_mcp.config import load_settings
from apple_contacts_mcp.contacts_bridge import CONTACTS_HELPER_BUNDLE, AppleContactsBridge, ContactsBridgeError, build_bridge
from apple_contacts_mcp.models import (
    ContactListResponse,
    ContactMethod,
    ContactResponse,
    CreateContactResponse,
    DeleteContactResponse,
    DuplicateContactListResponse,
    ErrorResponse,
    HandleLookupResponse,
    HealthResponse,
    ResolvedRecipientResponse,
    ToolError,
)
from apple_contacts_mcp.permissions import SAFETY_ENV_VAR, SafetyError, ensure_action_allowed
from apple_mcp_common.discovery import install_search_first_discovery
from apple_mcp_common.privacy import helper_permission_guide
from apple_mcp_common.runtime import notify_resources_changed, require_loopback_host
from apple_mcp_common.safety import safety_mode_warning, untrusted_content_note
from apple_mcp_common.server import AppleMCPServer

SERVER_INSTRUCTIONS = (
    "Use this server for Apple Contacts on macOS. "
    "Search here when the user wants to inspect contacts, find a phone number or email address, "
    "or resolve a contact into a message-ready recipient before using Apple Messages."
    + " "
    + untrusted_content_note("Contact names, notes and other fields")
)

_CONTACT_ID = "Contact id: the contact_id returned by contacts_search_contacts or contacts_list_contacts."
_LOOKUP_QUERY = "A name, phone number, or email address to look up."
_PHONES = "Phone numbers as {label, value} objects, e.g. {\"label\": \"mobile\", \"value\": \"+15551234567\"}."
_EMAILS = "Email addresses as {label, value} objects, e.g. {\"label\": \"work\", \"value\": \"person@example.com\"}."
_UNCHANGED = "Empty keeps the current value."
_REPLACES = "When given, replaces all existing entries; [] removes them all. Omit to keep them."

mcp = AppleMCPServer(
    "Apple Contacts",
    title="Apple Contacts",
    description="Inspect and search Apple Contacts on macOS, and resolve a contact into a message-ready recipient.",
    folder="AppleContacts-MCP",
    env_prefix="APPLE_CONTACTS_MCP",
    instructions=SERVER_INSTRUCTIONS,
    version=load_settings().version,
)


_PERMISSION_STATUS_BY_ERROR_CODE: dict[str, Literal["unknown", "denied"]] = {
    "AUTHORIZATION_UNKNOWN": "unknown",
    "PERMISSION_DENIED": "denied",
}



def _bridge() -> AppleContactsBridge:
    return build_bridge()


def _error_response(error_code: str, message: str, suggestion: str | None = None) -> ErrorResponse:
    return ErrorResponse(error=ToolError(error_code=error_code, message=message, suggestion=suggestion))


def _resource_json(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, default=str)


@mcp.resource(
    "contacts://directory",
    name="contacts_directory",
    title="Contacts Directory",
    description="A compact Apple Contacts directory snapshot.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)
def contacts_directory_resource() -> str:
    contacts = _bridge().list_contacts(limit=100)
    return _resource_json({"contacts": [item.model_dump() for item in contacts], "count": len(contacts)})


@mcp.resource(
    "contacts://contact/{contact_id}",
    name="contacts_detail",
    title="Contact Detail",
    description="A single Apple Contacts record.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.7),
)
def contacts_contact_resource(contact_id: str) -> str:
    contact = _bridge().get_contact(contact_id)
    return _resource_json(contact.model_dump())


@mcp.prompt(name="contacts_prepare_message_recipient", title="Prepare Message Recipient")
def contacts_prepare_message_recipient_prompt() -> str:
    return (
        "Use Apple Contacts to find the right recipient, verify the phone number or email address, "
        "and return the best message-ready contact method before using Apple Messages."
    )


@mcp.tool(
    title="Contacts Health",
    description="Report the active Apple Contacts MCP configuration.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def contacts_health() -> HealthResponse:
    settings = load_settings()
    bridge = _bridge()
    accessible, error = bridge.permission_diagnostic()
    capabilities = [
        "list_contacts",
        "search_contacts",
        "get_contact",
        "resolve_message_recipient",
        "find_duplicates",
        "suggest_merge_candidates",
        "resources",
        "prompts",
    ]
    if settings.safety_mode in {"safe_manage", "full_access"}:
        capabilities.extend(["create_contact", "update_contact"])
    if settings.safety_mode == "full_access":
        capabilities.append("delete_contact")
    return HealthResponse(
        server_name=settings.server_name,
        version=settings.version,
        safety_mode=settings.safety_mode,
        safety_mode_warning=safety_mode_warning(SAFETY_ENV_VAR, settings.safety_mode),
        capabilities=capabilities,
        contacts_accessible=accessible,
        permission_status=("authorized" if accessible else _PERMISSION_STATUS_BY_ERROR_CODE.get(error.error_code if error is not None else "", "failed")),
        permission_error_code=error.error_code if error is not None else None,
        permission_error=error.message if error is not None else None,
        permission_suggestion=error.suggestion if error is not None else None,
        permission_client=getattr(bridge, "permission_client", None),
    )


@mcp.tool(
    title="Contacts Permission Guide",
    description="Explain how to grant Apple Contacts permission on macOS.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def contacts_permission_guide() -> dict[str, object]:
    if load_settings().backend == "applescript":
        # The AppleScript backend never launches the native helper: osascript
        # drives Contacts.app, so access belongs to the app running this server.
        return {
            "ok": True,
            "domain": "contacts",
            "backend": "applescript",
            "can_prompt_in_app": True,
            "requires_manual_system_settings": False,
            "steps": [
                "Call a Contacts tool from this MCP server.",
                "Approve the macOS prompts to let the app running this server control Contacts and access your contacts.",
                "If access was denied before, re-enable that app in System Settings > Privacy & Security > Automation (Contacts) and > Contacts.",
                "Or unset APPLE_CONTACTS_MCP_BACKEND to use the native helper, which can ask for access in its own name.",
            ],
        }
    return helper_permission_guide("contacts", "Contacts", "AddressBook", CONTACTS_HELPER_BUNDLE)


@mcp.tool(
    title="Contacts Recheck Permissions",
    description="Recheck Contacts access after the user changes macOS permissions, and notify the client that Contacts resources changed.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
async def contacts_recheck_permissions(ctx: Context) -> HealthResponse:
    await ctx.report_progress(25, 100, "Rechecking Contacts access")
    response = contacts_health()
    await notify_resources_changed(ctx)
    await ctx.report_progress(100, 100, "Done")
    return response


@mcp.tool(
    title="List Contacts",
    description="List Apple Contacts entries.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def contacts_list_contacts(
    limit: Annotated[int, Field(description="Maximum number of contacts to return, from 1 to 100.")] = 100,
    offset: Annotated[int, Field(description="Number of contacts to skip, for paging; 0 or more.")] = 0,
) -> ContactListResponse | ErrorResponse:
    try:
        if limit < 1:
            raise ValueError("limit must be greater than zero")
        if limit > 100:
            raise ValueError("limit must not exceed 100")
        if offset < 0:
            raise ValueError("offset must not be negative")
        ensure_action_allowed("contacts_list_contacts")
        contacts = _bridge().list_contacts(limit=limit, offset=offset)
        return ContactListResponse(contacts=contacts, count=len(contacts))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ContactsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), "Provide a positive limit and a non-negative offset.")


@mcp.tool(
    title="Search Contacts",
    description="Search Apple Contacts by name, phone number, or email address.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def contacts_search_contacts(
    query: Annotated[str, Field(description=_LOOKUP_QUERY + " Must not be empty.")],
    limit: Annotated[int, Field(description="Maximum number of matches to return; 1 or more, capped at 100.")] = 25,
) -> ContactListResponse | ErrorResponse:
    try:
        if limit < 1:
            raise ValueError("limit must be greater than zero")
        ensure_action_allowed("contacts_search_contacts")
        contacts = _bridge().search_contacts(query=query, limit=limit)
        return ContactListResponse(contacts=contacts, count=len(contacts))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ContactsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ValueError as exc:
        return _error_response("INVALID_INPUT", str(exc), "Provide a positive limit.")


@mcp.tool(
    title="Get Contact",
    description="Fetch full details for an Apple Contacts record by contact_id.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def contacts_get_contact(
    contact_id: Annotated[str, Field(description=_CONTACT_ID)],
    include_note: Annotated[bool, Field(description="Read the note through Contacts.app if APPLE_CONTACTS_MCP_NOTES is enabled.")] = True,
) -> ContactResponse | ErrorResponse:
    try:
        ensure_action_allowed("contacts_get_contact")
        return ContactResponse(contact=_bridge().get_contact(contact_id, include_note=include_note))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ContactsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


def contacts_lookup_handles(handles: list[str]) -> HandleLookupResponse | ErrorResponse:
    """Owners of Messages handles, for callers that already hold the handles (not an MCP tool).

    Passive by design, so a Messages read elsewhere never raises a macOS prompt:
    it never compiles the native helper, never runs the AppleScript backend (which
    would launch Contacts.app), and the helper's ``lookup_handles`` command
    returns PERMISSION_DENIED or AUTHORIZATION_UNKNOWN instead of requesting
    access. One helper process per call.
    """
    bridge = _bridge()
    if bridge.helper_source is None:
        return _error_response(
            "AUTHORIZATION_UNKNOWN", "Handle lookups need the native Contacts helper.",
            "Unset APPLE_CONTACTS_MCP_BACKEND=applescript to name Messages handles.",
        )
    if not bridge.helper_built():
        return _error_response(
            "HELPER_NOT_BUILT", "The native Contacts helper has not been built yet.",
            "Run any Contacts tool once; it builds the helper and asks for Contacts access.",
        )
    try:
        return HandleLookupResponse(contacts=bridge.lookup_handles(handles))
    except ContactsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Resolve Message Recipient",
    description="Resolve a contact into a message-ready phone number or email address.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def contacts_resolve_message_recipient(
    query: Annotated[str, Field(description=_LOOKUP_QUERY + " Several matches return AMBIGUOUS_CONTACT; then pick a contact_id with contacts_search_contacts.")],
    channel: Annotated[str, Field(description="Which contact method to return: phone, email, or any.")] = "phone",
) -> ResolvedRecipientResponse | ErrorResponse:
    try:
        ensure_action_allowed("contacts_resolve_message_recipient")
        return _bridge().resolve_message_recipient(query=query, channel=channel)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ContactsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Find Duplicate Contacts",
    description="Find likely duplicate Apple Contacts records using names, nicknames, phone numbers, and email addresses.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def contacts_find_duplicates() -> DuplicateContactListResponse | ErrorResponse:
    try:
        ensure_action_allowed("contacts_find_duplicates")
        groups = _bridge().find_duplicates()
        return DuplicateContactListResponse(groups=groups, count=len(groups))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ContactsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Suggest Merge Candidates",
    description="Return likely duplicate Apple Contacts groups that are strong candidates for cleanup review.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def contacts_suggest_merge_candidates(
    query: Annotated[str | None, Field(description="Only groups whose names or matching phone/email contain this text; omit for all.")] = None,
) -> DuplicateContactListResponse | ErrorResponse:
    try:
        ensure_action_allowed("contacts_suggest_merge_candidates")
        groups = _bridge().suggest_merge_candidates(query=query)
        return DuplicateContactListResponse(groups=groups, count=len(groups))
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ContactsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Create Contact",
    description="Create a new contact in Apple Contacts with a first name (required) and optional last name, organization, and note.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def contacts_create_contact(
    first_name: Annotated[str, Field(description="Given name of the new contact.")],
    last_name: Annotated[str, Field(description="Family name.")] = "",
    organization: Annotated[str, Field(description="Company or organization.")] = "",
    phones: Annotated[list[ContactMethod] | None, Field(description=_PHONES)] = None,
    emails: Annotated[list[ContactMethod] | None, Field(description=_EMAILS)] = None,
    note: Annotated[str, Field(description="Free-text note stored on the contact.")] = "",
) -> CreateContactResponse | ErrorResponse:
    try:
        ensure_action_allowed("contacts_create_contact")
        return _bridge().create_contact(
            first_name=first_name,
            last_name=last_name,
            organization=organization,
            phones=phones,
            emails=emails,
            note=note,
        )
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ContactsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Update Contact",
    description="Update an existing contact's information. Only the fields you provide will be changed.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def contacts_update_contact(
    contact_id: Annotated[str, Field(description=_CONTACT_ID)],
    first_name: Annotated[str, Field(description="New given name. " + _UNCHANGED)] = "",
    last_name: Annotated[str, Field(description="New family name. " + _UNCHANGED)] = "",
    organization: Annotated[str, Field(description="New company or organization. " + _UNCHANGED)] = "",
    phones: Annotated[list[ContactMethod] | None, Field(description=_PHONES + " " + _REPLACES)] = None,
    emails: Annotated[list[ContactMethod] | None, Field(description=_EMAILS + " " + _REPLACES)] = None,
    note: Annotated[str, Field(description="New note, replacing the current one. " + _UNCHANGED)] = "",
) -> ContactResponse | ErrorResponse:
    try:
        ensure_action_allowed("contacts_update_contact")
        contact = _bridge().update_contact(
            contact_id,
            first_name=first_name,
            last_name=last_name,
            organization=organization,
            phones=phones,
            emails=emails,
            note=note,
        )
        return ContactResponse(contact=contact)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ContactsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Delete Contact",
    description="Permanently delete a contact by contact_id. Requires full_access safety mode.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def contacts_delete_contact(contact_id: Annotated[str, Field(description=_CONTACT_ID + " Deletion is permanent.")]) -> DeleteContactResponse | ErrorResponse:
    try:
        ensure_action_allowed("contacts_delete_contact")
        return _bridge().delete_contact(contact_id)
    except SafetyError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except ContactsBridgeError as exc:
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
    title="Contacts List Prompts",
    description="Fallback prompt discovery tool for tool-only MCP clients.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def contacts_list_prompts() -> dict[str, object]:
    prompts = await mcp.list_prompts()
    return {
        "ok": True,
        "prompts": [{"name": prompt.name, "title": prompt.title, "description": prompt.description} for prompt in prompts],
        "count": len(prompts),
    }


@mcp.tool(
    name="contacts_get_prompt",
    title="Contacts Get Prompt",
    description="Fallback prompt rendering tool for tool-only MCP clients.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def contacts_get_prompt_prompt(
    name: Annotated[str, Field(description="Prompt name from contacts_list_prompts.")],
    arguments_json: Annotated[str | None, Field(description="Prompt arguments as a JSON object string; omit when the prompt takes none.")] = None,
) -> dict[str, object]:
    arguments = json.loads(arguments_json) if arguments_json else None
    prompt = await mcp.get_prompt(name, arguments)
    if isinstance(prompt, InputRequiredResult):
        return {"ok": False, "name": name, "error": {"error_code": "PROMPT_INPUT_REQUIRED", "message": f"Prompt '{name}' needs client input before it can render."}}
    return {"ok": True, "name": name, "messages": _serialize_prompt_messages(prompt.messages), "message_count": len(prompt.messages)}


TOOL_DISCOVERY = install_search_first_discovery(
    mcp,
    server_name="Apple Contacts",
    domain="contacts",
)


def main() -> None:
    transport = os.environ.get("APPLE_CONTACTS_MCP_TRANSPORT", "stdio")
    if transport == "streamable-http":
        mcp.run(
            transport="streamable-http",
            host=require_loopback_host(os.environ.get("APPLE_CONTACTS_MCP_HOST", "127.0.0.1")),
            port=int(os.environ.get("APPLE_CONTACTS_MCP_PORT", "8733")),
            json_response=True,
            stateless_http=False,
        )
        return
    mcp.run(transport="stdio")
