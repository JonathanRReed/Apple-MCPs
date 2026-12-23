import os
from dataclasses import dataclass, field
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    server_name: str
    version: str
    transport: str
    log_level: str
    host: str
    port: int
    state_file: str
    photos_enabled: bool = False
    music_mode: str = "off"
    home_snapshot: str | None = field(default=None, repr=False)
    health_export: str | None = field(default=None, repr=False)
    tool_list: str = "all"


def _parse_int(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


TOOL_LIST_VARIABLE = "APPLE_AGENT_MCP_TOOL_LIST"
TOOL_LIST_APPS = ("apple", "calendar", "contacts", "files", "mail", "maps", "messages", "notes", "reminders", "shortcuts", "system")


def parse_tool_list(value: str) -> tuple[str, bool]:
    """The tool list to use, and whether ``value`` was understood. Every tool is listed when it was not."""
    wanted = {name.strip().lower() for name in value.split(",") if name.strip()}
    if not wanted or wanted == {"all"}:
        return "all", True
    if wanted == {"search"} or wanted <= set(TOOL_LIST_APPS):
        return ",".join(sorted(wanted)), True
    return "all", False


@lru_cache(maxsize=1)
def load_settings() -> Settings:
    return Settings(
        server_name="Apple-Tools-MCP",
        version="1.3.0",
        transport=os.environ.get("APPLE_AGENT_MCP_TRANSPORT", "stdio").strip().lower() or "stdio",
        log_level=os.environ.get("APPLE_AGENT_MCP_LOG_LEVEL", "INFO").strip().upper() or "INFO",
        host=os.environ.get("APPLE_AGENT_MCP_HOST", "127.0.0.1"),
        port=_parse_int(os.environ.get("APPLE_AGENT_MCP_PORT"), 8000),
        photos_enabled=os.environ.get("APPLE_PHOTOS_ENABLED", "").strip() == "1",
        music_mode=os.environ.get("APPLE_MUSIC_MODE", "").strip().lower() or "off",
        home_snapshot=os.environ.get("APPLE_HOME_SNAPSHOT", "").strip() or None,
        health_export=os.environ.get("APPLE_HEALTH_EXPORT", "").strip() or None,
        tool_list=os.environ.get(TOOL_LIST_VARIABLE, "").strip() or "all",
        state_file=os.environ.get("APPLE_AGENT_MCP_STATE_FILE", os.path.expanduser("~/.apple-tools-mcp/preferences.json")),
    )
