from __future__ import annotations

import contextlib
import json
import unicodedata
from typing import Annotated, Literal

from anyio.to_thread import run_sync
from mcp.server.mcpserver import Context
from mcp.types import Annotations, InputRequiredResult, PromptMessage, ToolAnnotations
from pydantic import Field

from apple_mcp_common.confirmation import ConfirmationError, confirmation_required, require_approval
from apple_mcp_common.discovery import install_search_first_discovery
from apple_mcp_common.runtime import notify_resources_changed, require_loopback_host
from apple_mcp_common.safety import safety_mode_warning, untrusted_content_note
from apple_mcp_common.server import AppleMCPServer
from apple_system_mcp.config import load_settings
from apple_system_mcp.models import (
    AppRecord,
    ClipboardResponse,
    DeviceInfoResponse,
    ErrorResponse,
    FocusStatusResponse,
    GuiActionResponse,
    GuiMenuItemsResponse,
    HealthResponse,
    NotificationResponse,
    OpenAppResponse,
    PreferenceDomainResponse,
    RunningAppsResponse,
    SettingMutationResponse,
    SettingsDomainsResponse,
    SettingsSectionResponse,
    SettingsSnapshotResponse,
    StatusResponse,
    SystemContextResponse,
    ToolError,
)
from apple_system_mcp.permissions import SAFETY_ENV_VAR, SafetyError, ensure_action_allowed
from apple_system_mcp.system_bridge import LaunchTarget, SettingMutation, SystemBridge, SystemBridgeError, build_bridge

_GUI_REQUIREMENT = (
    " Requires APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, per-action user confirmation, and application or bundle_id "
    "naming a running app whose bundle id is listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS "
    "(comma-separated bundle ids; off while empty). Actions never target the frontmost app implicitly. "
    "Terminals, script editors, automation apps, launchers, password managers, and authorization dialogs are always refused, even if allow-listed."
)
_OPEN_REQUIREMENT = (
    " Requires APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, per-action user confirmation, and application or bundle_id "
    "whose bundle id is listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS "
    "(comma-separated bundle ids; off while empty). "
    "Terminals, script editors, automation apps, launchers, password managers, and authorization dialogs are always refused, even if allow-listed."
)
_GUI_INPUT_APPLICATION_DESCRIPTION = (
    "Name of a running application to target, for example TextEdit. Provide application or bundle_id; "
    "the app's bundle id must be listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS."
)
_GUI_INPUT_BUNDLE_ID_DESCRIPTION = (
    "Bundle identifier of a running application to target, for example com.apple.TextEdit. Takes precedence over application. "
    "Provide application or bundle_id; it must be listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS."
)
_OPEN_APPLICATION_DESCRIPTION = (
    "Application name to open, for example Safari. Provide application or bundle_id; "
    "the app's bundle id must be listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS."
)
_OPEN_BUNDLE_ID_DESCRIPTION = (
    "Application bundle identifier to open, for example com.apple.Safari. Takes precedence over application. "
    "Provide application or bundle_id; it must be listed in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS."
)

SERVER_INSTRUCTIONS = (
    "Use this server for macOS system context and control. "
    + untrusted_content_note("Clipboard contents, inventory entries and text read from other apps")
    + " Use system_get_device_info without arguments for About This Mac. Only supply a serial to match this Mac or a local inventory entry. "
    "Search here when the user wants battery state, the frontmost app, running applications, clipboard access, local notifications, truthful Focus support metadata, assistant-relevant macOS settings reads or writes, or opt-in full_access app launch and GUI automation for allow-listed apps."
)

mcp = AppleMCPServer(
    "Apple System MCP",
    title="Apple System",
    description="Check Mac hardware and battery status, manage settings and control approved desktop apps.",
    folder="AppleSystem-MCP",
    env_prefix="APPLE_SYSTEM_MCP",
    instructions=SERVER_INSTRUCTIONS,
    version=load_settings().version,
)


def _bridge():
    return build_bridge()


def _error_response(error_code: str, message: str, suggestion: str | None = None) -> ErrorResponse:
    return ErrorResponse(error=ToolError(error_code=error_code, message=message, suggestion=suggestion))


def _exception_response(exc: ConfirmationError | SafetyError | SystemBridgeError) -> ErrorResponse:
    if isinstance(exc, ConfirmationError):
        return _error_response(exc.code, str(exc), exc.suggestion)
    return _error_response(exc.error_code, exc.message, exc.suggestion)


def _quote_detail(value: str) -> str:
    # Show the whole value the user is approving, with control characters escaped.
    return "".join(
        char if unicodedata.category(char)[0] != "C" and char not in "\u2028\u2029"
        else f"\\u{ord(char):04x}"
        for char in json.dumps(value, ensure_ascii=False)
    )


def _system_action_question(
    prompt: str,
    *,
    target: AppRecord | LaunchTarget,
    details: list[tuple[str, str]] | None = None,
) -> str:
    lines = [
        prompt,
        f"Application: {_quote_detail(target.name)}",
        f"Bundle ID: {_quote_detail(target.bundle_id or '(unknown)')}",
    ]
    for label, value in details or []:
        lines.append(f"{label}: {_quote_detail(value)}")
    return "\n".join(lines)


def _ensure_confirmation_available() -> None:
    try:
        confirmation_required(SAFETY_ENV_VAR, True)
    except ConfirmationError as exc:
        if exc.code == "CONFIRMATION_UNAVAILABLE":
            raise ConfirmationError(
                "CONFIRMATION_UNAVAILABLE",
                "App launch and GUI actions require per-action user confirmation, "
                "but this client cannot show a confirmation form.",
                "Use an MCP client with form elicitation support to confirm each app-launch or GUI action.",
            ) from None
        raise


def _resource_json(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, default=str)


def _setting_mutation_response(section: str, setting: str, payload: SettingMutation) -> SettingMutationResponse:
    return SettingMutationResponse(
        section=section,
        setting=setting,
        requested_value=payload["requested_value"],
        observed_value=payload.get("observed_value"),
        restarted_processes=list(payload.get("restarted_processes", [])),
    )


@mcp.tool(
    title="About This Mac and device lookup",
    description="Read this Mac's model, chip, memory and macOS version. A serial number searches the configured local Apple device inventory and this Mac only. No online lookup.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def system_get_device_info(
    serial_number: Annotated[str | None, Field(description="Omit for About This Mac. Supply a serial only for a local device match.")] = None,
) -> DeviceInfoResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_get_device_info")
        return await run_sync(_bridge().device_info, serial_number)
    except (SafetyError, SystemBridgeError) as exc:
        return _exception_response(exc)


@mcp.resource(
    "system://status",
    name="system_status",
    title="System Status",
    description="A compact macOS system status snapshot.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.8),
)
def system_status_resource() -> str:
    bridge = _bridge()
    frontmost_application = bridge.frontmost_application()
    payload = {
        "battery": bridge.battery().model_dump(),
        "frontmost_app": frontmost_application.name,
        "frontmost_application": frontmost_application.model_dump(),
        "running_apps_count": len(bridge.running_apps()),
    }
    return _resource_json(payload)


@mcp.resource(
    "system://applications",
    name="system_applications",
    title="Running Applications",
    description="Currently running foreground applications on macOS.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.7),
)
def system_applications_resource() -> str:
    apps = _bridge().running_apps()
    return _resource_json({"apps": [item.model_dump() for item in apps], "count": len(apps)})


@mcp.resource(
    "system://settings",
    name="system_settings",
    title="System Settings Snapshot",
    description="A read-only snapshot of appearance, accessibility, Dock, and Finder settings.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.78),
)
def system_settings_resource() -> str:
    return _resource_json(_bridge().settings_snapshot())


@mcp.resource(
    "system://context",
    name="system_context",
    title="System Context Snapshot",
    description="Current macOS context, including frontmost app, battery, and truthful Focus support metadata.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.82),
)
def system_context_resource() -> str:
    return _resource_json(_bridge().context_snapshot())


@mcp.prompt(name="system_capture_context", title="Capture System Context")
def system_capture_context_prompt() -> str:
    return (
        "Use Apple System MCP to capture the current desktop context before acting. "
        "Check the frontmost app, battery status, and running applications when that helps route the next action."
    )


@mcp.tool(
    title="System Health",
    description="Report the active Apple System MCP configuration.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_health() -> HealthResponse:
    settings = load_settings()
    capabilities = [
        "status",
        "get_device_info",
        "get_battery",
        "get_frontmost_app",
        "list_running_apps",
        "get_clipboard",
        "list_settings_domains",
        "get_appearance_settings",
        "get_accessibility_settings",
        "get_dock_settings",
        "get_finder_settings",
        "get_settings_snapshot",
        "get_focus_status",
        "get_context_snapshot",
        "read_preference_domain",
        "resources",
        "prompts",
    ]
    if settings.safety_mode in {"safe_manage", "full_access"}:
        capabilities.extend(
            [
                "set_appearance_mode",
                "set_show_all_extensions",
                "set_show_hidden_files",
                "set_finder_path_bar",
                "set_finder_status_bar",
                "set_dock_autohide",
                "set_dock_show_recents",
                "set_reduce_motion",
                "set_increase_contrast",
                "set_reduce_transparency",
                "set_clipboard",
                "show_notification",
            ]
        )
    if settings.safety_mode == "full_access" and SystemBridge.effective_allowed_apps(settings.gui_allowed_apps):
        capabilities.extend(
            [
                "open_application",
                "gui_list_menu_bar_items",
                "gui_click_menu_path",
                "gui_press_keys",
                "gui_type_text",
                "gui_click_button",
                "gui_choose_popup_value",
            ]
        )
    return HealthResponse(
        server_name=settings.server_name,
        version=settings.version,
        safety_mode=settings.safety_mode,
        safety_mode_warning=safety_mode_warning(SAFETY_ENV_VAR, settings.safety_mode),
        transport=settings.transport,
        capabilities=capabilities,
        supports=["stdio", "streamable-http"],
    )


@mcp.tool(
    title="System Permission Guide",
    description="Explain what system access this MCP may need on macOS.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_permission_guide() -> dict[str, object]:
    settings = load_settings()
    return {
        "ok": True,
        "domain": "system",
        "can_prompt_in_app": True,
        "requires_manual_system_settings": True,
        "steps": [
            "Read-only system tools usually work without a prompt.",
            "If System Events prompts for permission, approve the macOS automation request.",
            "App launch and GUI tools require APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, an operator allowlist in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS, per-action confirmation, and Accessibility access for GUI tools in System Settings -> Privacy & Security -> Accessibility.",
            "Settings inspection tools read macOS preference domains through the defaults system.",
            "Focus support is best-effort and truthful on unsigned local installs, and this MCP does not claim Notification Center history support where macOS does not expose it cleanly.",
            "If clipboard or notification behavior is blocked, re-open the host app after granting access.",
        ],
        "notes": [
            f"Current safety mode: {settings.safety_mode}",
            "Accessibility access is a manual System Settings step for GUI fallback tools.",
        ],
    }


@mcp.tool(
    title="System Status",
    description="Return current battery, frontmost app, and running app count.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_status() -> StatusResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_status")
        bridge = _bridge()
        apps = bridge.running_apps()
        frontmost_application = bridge.frontmost_application()
        return StatusResponse(
            battery=bridge.battery(),
            frontmost_app=frontmost_application.name,
            frontmost_application=frontmost_application,
            running_apps_count=len(apps),
        )
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Battery",
    description="Get the current battery state from macOS.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_battery() -> dict[str, object] | ErrorResponse:
    try:
        ensure_action_allowed("system_get_battery")
        return {"ok": True, "battery": _bridge().battery().model_dump()}
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Frontmost App",
    description="Get the name of the current frontmost application.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_frontmost_app() -> dict[str, object] | ErrorResponse:
    try:
        ensure_action_allowed("system_get_frontmost_app")
        application = _bridge().frontmost_application()
        return {"ok": True, "application": application.model_dump()}
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="List Running Apps",
    description="List currently running foreground applications.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_list_running_apps() -> RunningAppsResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_list_running_apps")
        apps = _bridge().running_apps()
        return RunningAppsResponse(apps=apps, count=len(apps))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Clipboard",
    description="Read the current text clipboard contents.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_clipboard() -> ClipboardResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_get_clipboard")
        return ClipboardResponse(text=_bridge().get_clipboard())
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="List Settings Domains",
    description="List the common macOS preference domains exposed by Apple System MCP.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_list_settings_domains() -> SettingsDomainsResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_list_settings_domains")
        domains = _bridge().list_settings_domains()
        return SettingsDomainsResponse(domains=domains, count=len(domains))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Appearance Settings",
    description="Read current macOS appearance settings such as light or dark mode and accent color.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_appearance_settings() -> SettingsSectionResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_get_appearance_settings")
        return SettingsSectionResponse(section="appearance", values=_bridge().appearance_settings())
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Accessibility Settings",
    description="Read common macOS accessibility settings such as reduce motion and increase contrast.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_accessibility_settings() -> SettingsSectionResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_get_accessibility_settings")
        return SettingsSectionResponse(section="accessibility", values=_bridge().accessibility_settings())
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Dock Settings",
    description="Read common macOS Dock settings such as autohide, magnification, and orientation.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_dock_settings() -> SettingsSectionResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_get_dock_settings")
        return SettingsSectionResponse(section="dock", values=_bridge().dock_settings())
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Finder Settings",
    description="Read common macOS Finder settings such as path bar, status bar, and preferred view style.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_finder_settings() -> SettingsSectionResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_get_finder_settings")
        return SettingsSectionResponse(section="finder", values=_bridge().finder_settings())
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Settings Snapshot",
    description="Return a combined read-only snapshot of appearance, accessibility, Dock, and Finder settings.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_settings_snapshot() -> SettingsSnapshotResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_get_settings_snapshot")
        snapshot = _bridge().settings_snapshot()
        return SettingsSnapshotResponse(
            appearance=snapshot["appearance"],
            accessibility=snapshot["accessibility"],
            dock=snapshot["dock"],
            finder=snapshot["finder"],
        )
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Focus Status",
    description="Return truthful Focus support metadata and the best available current Focus state.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_focus_status() -> FocusStatusResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_get_focus_status")
        return FocusStatusResponse(**_bridge().focus_status())
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get System Context Snapshot",
    description="Return a richer macOS context snapshot, including battery, frontmost app, and Focus metadata.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_get_context_snapshot() -> SystemContextResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_get_context_snapshot")
        return SystemContextResponse(**_bridge().context_snapshot())
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Read Preference Domain",
    description="Read a macOS preference domain through defaults export. Binary values and values whose key looks like a secret are redacted; redacted_count says how many.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def system_read_preference_domain(
    domain: Annotated[str, Field(description="Preference domain name, for example com.apple.finder or NSGlobalDomain (-g also works). File paths and command options are rejected.")],
    current_host: Annotated[bool, Field(description="True to read the per-host (defaults -currentHost) variant of the domain.")] = False,
) -> PreferenceDomainResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_read_preference_domain")
        values, redacted_count = _bridge().export_preference_domain(domain, current_host=current_host)
        return PreferenceDomainResponse(domain=domain, current_host=current_host, values=values, redacted_count=redacted_count)
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Appearance Mode",
    description="Set macOS appearance mode to light or dark.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_appearance_mode(mode: Annotated[str, Field(description="light or dark (case-insensitive).")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_appearance_mode")
        return _setting_mutation_response("appearance", "mode", _bridge().set_appearance_mode(mode))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Show All Extensions",
    description="Show or hide filename extensions in macOS.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_show_all_extensions(enabled: Annotated[bool, Field(description="True to show all filename extensions in Finder, false to hide them.")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_show_all_extensions")
        return _setting_mutation_response("appearance", "show_all_extensions", _bridge().set_show_all_extensions(enabled))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Show Hidden Files",
    description="Show or hide hidden files in Finder.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_show_hidden_files(enabled: Annotated[bool, Field(description="True to show hidden files in Finder, false to hide them.")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_show_hidden_files")
        return _setting_mutation_response("finder", "show_hidden_files", _bridge().set_show_hidden_files(enabled))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Finder Path Bar",
    description="Show or hide the Finder path bar.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_finder_path_bar(enabled: Annotated[bool, Field(description="True to show the Finder path bar, false to hide it.")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_finder_path_bar")
        return _setting_mutation_response("finder", "show_path_bar", _bridge().set_finder_path_bar(enabled))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Finder Status Bar",
    description="Show or hide the Finder status bar.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_finder_status_bar(enabled: Annotated[bool, Field(description="True to show the Finder status bar, false to hide it.")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_finder_status_bar")
        return _setting_mutation_response("finder", "show_status_bar", _bridge().set_finder_status_bar(enabled))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Dock Autohide",
    description="Enable or disable Dock autohide.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_dock_autohide(enabled: Annotated[bool, Field(description="True to hide the Dock automatically, false to keep it visible.")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_dock_autohide")
        return _setting_mutation_response("dock", "autohide", _bridge().set_dock_autohide(enabled))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Dock Show Recents",
    description="Enable or disable recent applications in the Dock.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_dock_show_recents(enabled: Annotated[bool, Field(description="True to show recent apps in the Dock, false to hide them.")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_dock_show_recents")
        return _setting_mutation_response("dock", "show_recents", _bridge().set_dock_show_recents(enabled))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Reduce Motion",
    description="Enable or disable macOS reduce motion accessibility mode.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_reduce_motion(enabled: Annotated[bool, Field(description="True to turn on Reduce Motion, false to turn it off.")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_reduce_motion")
        return _setting_mutation_response("accessibility", "reduce_motion", _bridge().set_reduce_motion(enabled))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Increase Contrast",
    description="Enable or disable macOS increase contrast accessibility mode.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_increase_contrast(enabled: Annotated[bool, Field(description="True to turn on Increase Contrast, false to turn it off.")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_increase_contrast")
        return _setting_mutation_response("accessibility", "increase_contrast", _bridge().set_increase_contrast(enabled))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Set Reduce Transparency",
    description="Enable or disable macOS reduce transparency accessibility mode.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_reduce_transparency(enabled: Annotated[bool, Field(description="True to turn on Reduce Transparency, false to turn it off.")]) -> SettingMutationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_reduce_transparency")
        return _setting_mutation_response("accessibility", "reduce_transparency", _bridge().set_reduce_transparency(enabled))
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="List Menu Bar Items",
    description="List the top-level menu bar items for a named allow-listed application. This is a GUI fallback tool." + _GUI_REQUIREMENT,
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=True),
    structured_output=True,
)
def system_gui_list_menu_bar_items(
    application: Annotated[str | None, Field(description=_GUI_INPUT_APPLICATION_DESCRIPTION)] = None,
    bundle_id: Annotated[str | None, Field(description=_GUI_INPUT_BUNDLE_ID_DESCRIPTION)] = None,
) -> GuiMenuItemsResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_gui_list_menu_bar_items")
        SystemBridge.validate_allowed_target_inputs(application=application, bundle_id=bundle_id)
        _ensure_confirmation_available()
        bridge = _bridge()
        target = bridge.prepare_gui_target(application=application, bundle_id=bundle_id)
        question = _system_action_question(
            "Activate this application and list its menu bar items?",
            target=target,
        )
        require_approval(
            question,
            "system_gui_list_menu_bar_items",
            application=target.name,
            bundle_id=target.bundle_id,
        )
        target_app, items = bridge.gui_list_menu_bar_items(application=None, bundle_id=target.bundle_id)
        return GuiMenuItemsResponse(
            application=target_app.name,
            bundle_id=target_app.bundle_id,
            process_id=target_app.process_id,
            menu_bar_items=items,
            count=len(items),
        )
    except (ConfirmationError, SafetyError, SystemBridgeError) as exc:
        return _exception_response(exc)


@mcp.tool(
    title="Click Menu Path",
    description="Click a menu path in a named application, for example ['File', 'New Window']. This is a GUI fallback tool." + _GUI_REQUIREMENT,
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def system_gui_click_menu_path(
    menu_path: Annotated[list[str], Field(description="Menu titles from the menu bar item down to the item to click, at least two entries, for example [\"File\", \"New Window\"]. Titles must match exactly.")],
    application: Annotated[str | None, Field(description=_GUI_INPUT_APPLICATION_DESCRIPTION)] = None,
    bundle_id: Annotated[str | None, Field(description=_GUI_INPUT_BUNDLE_ID_DESCRIPTION)] = None,
) -> GuiActionResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_gui_click_menu_path")
        SystemBridge.validate_gui_menu_path(menu_path)
        SystemBridge.validate_allowed_target_inputs(application=application, bundle_id=bundle_id)
        _ensure_confirmation_available()
        bridge = _bridge()
        target = bridge.prepare_gui_target(application=application, bundle_id=bundle_id)
        question = _system_action_question(
            "Click this menu path?",
            target=target,
            details=[("Menu path", " > ".join(menu_path))],
        )
        require_approval(
            question,
            "system_gui_click_menu_path",
            application=target.name,
            bundle_id=target.bundle_id,
            menu_path=menu_path,
        )
        target_app = bridge.gui_click_menu_path(menu_path=menu_path, application=None, bundle_id=target.bundle_id)
        return GuiActionResponse(
            action="click_menu_path",
            application=target_app.name,
            bundle_id=target_app.bundle_id,
            process_id=target_app.process_id,
            target=" > ".join(menu_path),
            selector_type="menu_path",
            value=menu_path,
        )
    except (ConfirmationError, SafetyError, SystemBridgeError) as exc:
        return _exception_response(exc)


@mcp.tool(
    title="Press Keys",
    description="Press a key or key chord in a named application. This is a GUI fallback tool." + _GUI_REQUIREMENT,
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def system_gui_press_keys(
    key: Annotated[str, Field(description="A printable character such as n, or a special key: return, enter, tab, space, escape, delete, forward_delete, left, right, up, down.")],
    modifiers: Annotated[list[str] | None, Field(description="Modifier keys held during the press: command, control, option, shift. Omit for none.")] = None,
    application: Annotated[str | None, Field(description=_GUI_INPUT_APPLICATION_DESCRIPTION)] = None,
    bundle_id: Annotated[str | None, Field(description=_GUI_INPUT_BUNDLE_ID_DESCRIPTION)] = None,
) -> GuiActionResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_gui_press_keys")
        key_value, normalized_modifiers, _ = SystemBridge.validate_gui_press_keys(key, modifiers)
        SystemBridge.validate_allowed_target_inputs(application=application, bundle_id=bundle_id)
        _ensure_confirmation_available()
        bridge = _bridge()
        target = bridge.prepare_gui_target(application=application, bundle_id=bundle_id)
        details = [("Key", key_value)]
        if normalized_modifiers:
            details.append(("Modifiers", ", ".join(normalized_modifiers)))
        question = _system_action_question(
            "Press keys in this application?",
            target=target,
            details=details,
        )
        require_approval(
            question,
            "system_gui_press_keys",
            application=target.name,
            bundle_id=target.bundle_id,
            key=key_value,
            modifiers=normalized_modifiers,
        )
        target_app = bridge.gui_press_keys(key=key, modifiers=modifiers, application=None, bundle_id=target.bundle_id)
        value: bool | str | list[str] | None = key
        if modifiers:
            value = [key, *modifiers]
        return GuiActionResponse(
            action="press_keys",
            application=target_app.name,
            bundle_id=target_app.bundle_id,
            process_id=target_app.process_id,
            target=key,
            selector_type="keystroke",
            value=value,
        )
    except (ConfirmationError, SafetyError, SystemBridgeError) as exc:
        return _exception_response(exc)


@mcp.tool(
    title="Type Text",
    description="Type text into the focused control of a named application. This is a GUI fallback tool." + _GUI_REQUIREMENT,
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def system_gui_type_text(
    text: Annotated[str, Field(description="Text typed as keystrokes into the focused control of the target application.")],
    application: Annotated[str | None, Field(description=_GUI_INPUT_APPLICATION_DESCRIPTION)] = None,
    bundle_id: Annotated[str | None, Field(description=_GUI_INPUT_BUNDLE_ID_DESCRIPTION)] = None,
) -> GuiActionResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_gui_type_text")
        SystemBridge.validate_allowed_target_inputs(application=application, bundle_id=bundle_id)
        _ensure_confirmation_available()
        bridge = _bridge()
        target = bridge.prepare_gui_target(application=application, bundle_id=bundle_id)
        question = _system_action_question(
            "Type text into this application?",
            target=target,
            details=[("Text", text)],
        )
        require_approval(
            question,
            "system_gui_type_text",
            application=target.name,
            bundle_id=target.bundle_id,
            text=text,
        )
        target_app = bridge.gui_type_text(text=text, application=None, bundle_id=target.bundle_id)
        return GuiActionResponse(
            action="type_text",
            application=target_app.name,
            bundle_id=target_app.bundle_id,
            process_id=target_app.process_id,
            selector_type="text",
            value=text,
        )
    except (ConfirmationError, SafetyError, SystemBridgeError) as exc:
        return _exception_response(exc)


@mcp.tool(
    title="Click Button",
    description="Click a named button in the front window of a named application. This is a GUI fallback tool." + _GUI_REQUIREMENT,
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def system_gui_click_button(
    label: Annotated[str | None, Field(description="Exact button name in the front window. Provide label or description.")] = None,
    description: Annotated[str | None, Field(description="Accessibility description of the button, used when label is omitted.")] = None,
    index: Annotated[int, Field(description="Which matching button to click when several match, starting at 1.")] = 1,
    application: Annotated[str | None, Field(description=_GUI_INPUT_APPLICATION_DESCRIPTION)] = None,
    bundle_id: Annotated[str | None, Field(description=_GUI_INPUT_BUNDLE_ID_DESCRIPTION)] = None,
) -> GuiActionResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_gui_click_button")
        SystemBridge.validate_gui_click_button(label=label, description=description, index=index)
        SystemBridge.validate_allowed_target_inputs(application=application, bundle_id=bundle_id)
        _ensure_confirmation_available()
        bridge = _bridge()
        target = bridge.prepare_gui_target(application=application, bundle_id=bundle_id)
        details: list[tuple[str, str]] = []
        if label:
            details.append(("Button label", label))
        elif description:
            details.append(("Button description", description))
        details.append(("Index", str(index)))
        question = _system_action_question(
            "Click this button?",
            target=target,
            details=details,
        )
        require_approval(
            question,
            "system_gui_click_button",
            application=target.name,
            bundle_id=target.bundle_id,
            label=label,
            description=description,
            index=index,
        )
        target_app = bridge.gui_click_button(label=label, description=description, index=index, application=None, bundle_id=target.bundle_id)
        selector_type = "button_name" if label else "button_description"
        target_value = label or description
        return GuiActionResponse(
            action="click_button",
            application=target_app.name,
            bundle_id=target_app.bundle_id,
            process_id=target_app.process_id,
            target=target_value,
            selector_type=selector_type,
            value=target_value,
        )
    except (ConfirmationError, SafetyError, SystemBridgeError) as exc:
        return _exception_response(exc)


@mcp.tool(
    title="Choose Pop-Up Value",
    description="Choose a value from a named pop-up button in the front window of a named application. This is a GUI fallback tool." + _GUI_REQUIREMENT,
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def system_gui_choose_popup_value(
    label: Annotated[str | None, Field(description="Exact name of the pop-up button in the front window, or null to match by description.")],
    value: Annotated[str, Field(description="Exact title of the menu item to choose from the pop-up.")],
    description: Annotated[str | None, Field(description="Accessibility description of the pop-up button, used when label is null.")] = None,
    application: Annotated[str | None, Field(description=_GUI_INPUT_APPLICATION_DESCRIPTION)] = None,
    bundle_id: Annotated[str | None, Field(description=_GUI_INPUT_BUNDLE_ID_DESCRIPTION)] = None,
) -> GuiActionResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_gui_choose_popup_value")
        SystemBridge.validate_gui_choose_popup(label=label, description=description)
        SystemBridge.validate_allowed_target_inputs(application=application, bundle_id=bundle_id)
        _ensure_confirmation_available()
        bridge = _bridge()
        target = bridge.prepare_gui_target(application=application, bundle_id=bundle_id)
        details: list[tuple[str, str]] = []
        if label:
            details.append(("Pop-up label", label))
        elif description:
            details.append(("Pop-up description", description))
        details.append(("Value", value))
        question = _system_action_question(
            "Choose this pop-up menu value?",
            target=target,
            details=details,
        )
        require_approval(
            question,
            "system_gui_choose_popup_value",
            application=target.name,
            bundle_id=target.bundle_id,
            label=label,
            description=description,
            value=value,
        )
        target_app = bridge.gui_choose_popup_value(label=label, value=value, description=description, application=None, bundle_id=target.bundle_id)
        selector_type = "popup_name" if label else "popup_description"
        return GuiActionResponse(
            action="choose_popup_value",
            application=target_app.name,
            bundle_id=target_app.bundle_id,
            process_id=target_app.process_id,
            target=label or description,
            selector_type=selector_type,
            value=value,
        )
    except (ConfirmationError, SafetyError, SystemBridgeError) as exc:
        return _exception_response(exc)


@mcp.tool(
    title="Set Clipboard",
    description="Write text into the macOS clipboard.",
    annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    structured_output=True,
)
def system_set_clipboard(text: Annotated[str, Field(description="Text to place on the clipboard; replaces the current clipboard contents.")]) -> ClipboardResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_set_clipboard")
        _bridge().set_clipboard(text)
        return ClipboardResponse(text=text)
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Show Notification",
    description="Display a local macOS notification.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def system_show_notification(
    title: Annotated[str, Field(description="Notification title.")],
    body: Annotated[str, Field(description="Main notification text.")],
    subtitle: Annotated[str | None, Field(description="Optional line shown under the title.")] = None,
) -> NotificationResponse | ErrorResponse:
    try:
        ensure_action_allowed("system_show_notification")
        _bridge().show_notification(title=title, body=body, subtitle=subtitle)
        return NotificationResponse(delivered=True, title=title)
    except (SafetyError, SystemBridgeError) as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


def _open_application_sync(application: str | None = None, bundle_id: str | None = None) -> AppRecord:
    ensure_action_allowed("system_open_application")
    SystemBridge.validate_allowed_target_inputs(application=application, bundle_id=bundle_id, reject_paths=True)
    _ensure_confirmation_available()
    bridge = _bridge()
    target = bridge.prepare_open_target(application=application, bundle_id=bundle_id)
    question = _system_action_question("Open this application?", target=target, details=[("Path", target.path)])
    require_approval(
        question,
        "system_open_application",
        application=target.name,
        bundle_id=target.bundle_id,
        path=target.path,
    )
    return bridge.open_application(application=application, bundle_id=bundle_id, confirmed_target=target)


@mcp.tool(
    title="Open Application",
    description="Open an allow-listed application by name or bundle identifier on macOS." + _OPEN_REQUIREMENT,
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
async def system_open_application(
    application: Annotated[str | None, Field(description=_OPEN_APPLICATION_DESCRIPTION)] = None,
    bundle_id: Annotated[str | None, Field(description=_OPEN_BUNDLE_ID_DESCRIPTION)] = None,
    ctx: Context | None = None,
) -> OpenAppResponse | ErrorResponse:
    try:
        opened_application = await run_sync(_open_application_sync, application, bundle_id)
        if ctx is not None:
            with contextlib.suppress(ValueError):
                await notify_resources_changed(ctx)
        return OpenAppResponse(opened=True, application=opened_application.name, bundle_id=opened_application.bundle_id)
    except (ConfirmationError, SafetyError, SystemBridgeError) as exc:
        return _exception_response(exc)


def _serialize_prompt_messages(messages: list[PromptMessage]) -> list[dict[str, object]]:
    return [
        {
            "role": getattr(message, "role", "user"),
            "content": message.content.model_dump(mode="json") if hasattr(message.content, "model_dump") else message.content,
        }
        for message in messages
    ]


@mcp.tool(
    title="System List Prompts",
    description="Fallback prompt discovery tool for tool-only MCP clients.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def system_list_prompts() -> dict[str, object]:
    prompts = await mcp.list_prompts()
    return {
        "ok": True,
        "prompts": [{"name": prompt.name, "title": prompt.title, "description": prompt.description} for prompt in prompts],
        "count": len(prompts),
    }


@mcp.tool(
    name="system_get_prompt",
    title="System Get Prompt",
    description="Fallback prompt rendering tool for tool-only MCP clients.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
async def system_get_prompt_prompt(
    name: Annotated[str, Field(description="Prompt name from system_list_prompts.")],
    arguments_json: Annotated[str | None, Field(description="Optional prompt arguments as a JSON object string.")] = None,
) -> dict[str, object]:
    arguments = json.loads(arguments_json) if arguments_json else None
    prompt = await mcp.get_prompt(name, arguments)
    if isinstance(prompt, InputRequiredResult):
        return {"ok": False, "name": name, "error": {"error_code": "PROMPT_INPUT_REQUIRED", "message": f"Prompt '{name}' needs client input before it can render."}}
    return {"ok": True, "name": name, "messages": _serialize_prompt_messages(prompt.messages), "message_count": len(prompt.messages)}


TOOL_DISCOVERY = install_search_first_discovery(
    mcp,
    server_name="Apple System MCP",
    domain="system",
)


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


def main() -> None:
    settings = load_settings()
    if settings.transport == "stdio":
        mcp.run(transport="stdio")
        return
    mcp.settings.log_level = _mcp_log_level(settings.log_level)
    mcp.run(
        transport="streamable-http",
        host=require_loopback_host(settings.host),
        port=settings.port,
        json_response=True,
        stateless_http=False,
    )
