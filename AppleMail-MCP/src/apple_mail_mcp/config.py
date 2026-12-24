from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from apple_mail_mcp.models import SafetyProfile
from apple_mcp_common.confirmation import confirmation_enabled

SUPPORTED_TRANSPORTS = {"stdio", "streamable-http"}
DEFAULT_SCRIPT_TIMEOUT_SECONDS = 120
MIN_SCRIPT_TIMEOUT_SECONDS = 5
CONFIRMATION_ENV_VAR = "APPLE_MAIL_MCP_CONFIRM_ACTIONS"
ATTACHMENT_ROOT_ENV_VAR = "APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT"
VISIBLE_DRAFTS_ENV_VAR = "APPLE_MAIL_MCP_VISIBLE_DRAFTS"


@dataclass(slots=True)
class Settings:
    server_name: str = "Apple Mail MCP"
    version: str = "1.4.0"
    safety_profile: SafetyProfile = SafetyProfile.SAFE_MANAGE
    transport: str = "stdio"
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    allowed_attachment_root: Path | None = None
    default_search_limit: int = 10
    visible_drafts: bool = True
    script_timeout_seconds: int = DEFAULT_SCRIPT_TIMEOUT_SECONDS
    confirm_actions: bool = False


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_transport(value: str | None) -> str:
    if value is None:
        return "stdio"
    normalized = value.strip().lower()
    if normalized in SUPPORTED_TRANSPORTS:
        return normalized
    return "stdio"


def _parse_script_timeout(value: str | None) -> int:
    if value is None:
        return DEFAULT_SCRIPT_TIMEOUT_SECONDS
    try:
        parsed = int(value.strip())
    except ValueError:
        return DEFAULT_SCRIPT_TIMEOUT_SECONDS
    if parsed < MIN_SCRIPT_TIMEOUT_SECONDS:
        return DEFAULT_SCRIPT_TIMEOUT_SECONDS
    return parsed


def load_settings() -> Settings:
    raw_profile = os.getenv("APPLE_MAIL_MCP_SAFETY_PROFILE", SafetyProfile.SAFE_MANAGE.value).strip()
    try:
        safety_profile = SafetyProfile(raw_profile)
    except ValueError:
        safety_profile = SafetyProfile.SAFE_READONLY

    raw_port = os.getenv("APPLE_MAIL_MCP_PORT", "8000")
    try:
        port = int(raw_port)
    except ValueError:
        port = 8000

    raw_limit = os.getenv("APPLE_MAIL_MCP_DEFAULT_SEARCH_LIMIT", "10")
    try:
        default_search_limit = max(1, min(int(raw_limit), 100))
    except ValueError:
        default_search_limit = 10

    attachment_root = os.getenv(ATTACHMENT_ROOT_ENV_VAR)
    allowed_attachment_root = Path(attachment_root).expanduser() if attachment_root else None

    return Settings(
        server_name="Apple Mail MCP",
        version="1.4.0",
        safety_profile=safety_profile,
        transport=_parse_transport(os.getenv("APPLE_MAIL_MCP_TRANSPORT")),
        host=os.getenv("APPLE_MAIL_MCP_HOST", "127.0.0.1"),
        port=port,
        log_level=os.getenv("APPLE_MAIL_MCP_LOG_LEVEL", "INFO").upper(),
        allowed_attachment_root=allowed_attachment_root,
        default_search_limit=default_search_limit,
        visible_drafts=_parse_bool(os.getenv(VISIBLE_DRAFTS_ENV_VAR), True),
        confirm_actions=confirmation_enabled(CONFIRMATION_ENV_VAR),
        script_timeout_seconds=_parse_script_timeout(os.getenv("APPLE_MAIL_MCP_SCRIPT_TIMEOUT_SECONDS")),
    )
