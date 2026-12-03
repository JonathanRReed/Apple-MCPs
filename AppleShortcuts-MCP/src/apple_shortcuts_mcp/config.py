import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal, cast

SafetyMode = Literal["safe_readonly", "safe_manage", "full_access"]
VALID_SAFETY_MODES = frozenset({"safe_readonly", "safe_manage", "full_access"})


@dataclass(frozen=True)
class Settings:
    server_name: str
    version: str
    safety_mode: SafetyMode
    log_level: str
    transport: str
    host: str
    port: int
    shortcuts_command: str
    command_timeout_seconds: int
    scripts_root: Path
    allowed_roots: tuple[Path, ...]


def _parse_int(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _default_roots() -> tuple[Path, ...]:
    home = Path.home()
    candidates = (
        home / "Desktop",
        home / "Documents",
        home / "Downloads",
        home / "Library" / "Mobile Documents" / "com~apple~CloudDocs",
    )
    existing = [path for path in candidates if path.exists()]
    return tuple(existing or [home / "Downloads"])


def _parse_roots(*values: str | None) -> tuple[Path, ...]:
    # Shortcuts writes output only inside these folders. With no Shortcuts
    # setting it follows the Files server's allowed roots, then the same
    # defaults, so the unified server keeps one set of allowed folders.
    # A value with no folder in it, such as spaces or a lone comma, counts as unset.
    for value in values:
        roots = tuple(Path(raw.strip()).expanduser() for raw in (value or "").split(",") if raw.strip())
        if roots:
            return roots
    return _default_roots()


@lru_cache(maxsize=1)
def load_settings() -> Settings:
    root_dir = Path(__file__).resolve().parents[2]
    raw_safety_mode = os.environ.get("APPLE_SHORTCUTS_MCP_SAFETY_MODE", "full_access").strip()
    if raw_safety_mode not in VALID_SAFETY_MODES:
        raw_safety_mode = "safe_readonly"

    return Settings(
        server_name="Apple Shortcuts MCP",
        version="1.1.10",
        safety_mode=cast(SafetyMode, raw_safety_mode),
        log_level=os.environ.get("APPLE_SHORTCUTS_MCP_LOG_LEVEL", "INFO").strip().upper() or "INFO",
        transport=os.environ.get("APPLE_SHORTCUTS_MCP_TRANSPORT", "stdio").strip() or "stdio",
        host=os.environ.get("APPLE_SHORTCUTS_MCP_HOST", "127.0.0.1"),
        port=_parse_int(os.environ.get("APPLE_SHORTCUTS_MCP_PORT"), 8000),
        shortcuts_command=os.environ.get("APPLE_SHORTCUTS_MCP_SHORTCUTS_COMMAND", "shortcuts").strip() or "shortcuts",
        command_timeout_seconds=_parse_int(os.environ.get("APPLE_SHORTCUTS_MCP_COMMAND_TIMEOUT_SECONDS"), 300),
        scripts_root=root_dir,
        allowed_roots=_parse_roots(os.environ.get("APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS"), os.environ.get("APPLE_FILES_MCP_ALLOWED_ROOTS")),
    )
