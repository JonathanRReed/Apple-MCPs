import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal, cast

from apple_mcp_common.confirmation import confirmation_enabled

CONFIRMATION_ENV_VAR = "APPLE_MESSAGES_MCP_CONFIRM_SENDS"
ALLOWED_ROOTS_ENV_VAR = "APPLE_MESSAGES_MCP_ALLOWED_ROOTS"
MARK_READ_SHORTCUT_ENV_VAR = "APPLE_MESSAGES_MCP_MARK_READ_SHORTCUT"
DEFAULT_MARK_READ_SHORTCUT = "Mark Messages Conversation Read"

SafetyMode = Literal["safe_readonly", "safe_manage", "full_access"]
VALID_SAFETY_MODES = frozenset({"safe_readonly", "safe_manage", "full_access"})


@dataclass(frozen=True)
class Settings:
    server_name: str
    version: str
    safety_mode: SafetyMode
    db_path: Path
    log_level: str
    transport: str
    allowed_roots: tuple[Path, ...]
    confirm_sends: bool = False
    mark_read_shortcut: str = DEFAULT_MARK_READ_SHORTCUT


def _parse_roots(value: str | None) -> tuple[Path, ...]:
    roots: list[Path] = []
    for raw in (value or "").split(","):
        entry = raw.strip()
        if not entry:
            continue
        try:
            roots.append(Path(entry).expanduser())
        except RuntimeError:
            roots.append(Path(entry))
    return tuple(roots)


@lru_cache(maxsize=1)
def load_settings() -> Settings:
    raw_safety_mode = os.environ.get("APPLE_MESSAGES_MCP_SAFETY_MODE", "full_access").strip()
    if raw_safety_mode not in VALID_SAFETY_MODES:
        raw_safety_mode = "safe_readonly"

    return Settings(
        server_name="Apple Messages MCP",
        version="1.2.0",
        safety_mode=cast(SafetyMode, raw_safety_mode),
        db_path=Path(os.environ.get("APPLE_MESSAGES_MCP_DB_PATH", str(Path.home() / "Library" / "Messages" / "chat.db"))).expanduser(),
        log_level=os.environ.get("APPLE_MESSAGES_MCP_LOG_LEVEL", "INFO").strip().upper() or "INFO",
        transport=os.environ.get("APPLE_MESSAGES_MCP_TRANSPORT", "stdio").strip().lower() or "stdio",
        confirm_sends=confirmation_enabled(CONFIRMATION_ENV_VAR),
        allowed_roots=_parse_roots(os.environ.get(ALLOWED_ROOTS_ENV_VAR)),
        mark_read_shortcut=os.environ.get(MARK_READ_SHORTCUT_ENV_VAR, "").strip() or DEFAULT_MARK_READ_SHORTCUT,
    )
