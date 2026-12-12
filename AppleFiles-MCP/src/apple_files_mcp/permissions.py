from __future__ import annotations

from dataclasses import dataclass

from apple_files_mcp.config import load_settings
from apple_mcp_common.safety import safety_block_suggestion

SAFETY_ENV_VAR = "APPLE_FILES_MCP_SAFETY_MODE"


@dataclass(frozen=True)
class SafetyError(Exception):
    error_code: str
    message: str
    suggestion: str | None = None


READ_ONLY_ACTIONS = {
    "files_health",
    "files_list_allowed_roots",
    "files_list_directory",
    "files_search_files",
    "files_get_file_info",
    "files_read_text_file",
    "files_recent_files",
    "files_get_tags",
    "files_list_recent_locations",
    "files_get_icloud_status",
}

MANAGE_ACTIONS = {
    "files_create_folder",
    "files_replace_text",
    "files_move_path",
    "files_open_path",
    "files_reveal_in_finder",
    "files_set_tags",
    "files_add_tags",
    "files_remove_tags",
}

FULL_ACCESS_ACTIONS = {
    "files_delete_path",
}


def ensure_action_allowed(action: str) -> None:
    safety_mode = load_settings().safety_mode
    if action in READ_ONLY_ACTIONS:
        return
    if action in MANAGE_ACTIONS and safety_mode in {"safe_manage", "full_access"}:
        return
    if action in FULL_ACCESS_ACTIONS and safety_mode == "full_access":
        return
    required_mode = "full_access" if action in FULL_ACCESS_ACTIONS else "safe_manage"
    raise SafetyError(
        error_code="SAFETY_RESTRICTION",
        message=f"{action} is not allowed while {SAFETY_ENV_VAR}={safety_mode}.",
        suggestion=safety_block_suggestion(SAFETY_ENV_VAR, required_mode, safety_mode),
    )
