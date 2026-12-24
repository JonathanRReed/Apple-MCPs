"""Safety levels, and the apple-tools entry in each MCP client's own config."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

from apple_agent_mcp import onboarding_text as text
from apple_mcp_common.safety import SAFETY_MODES, SAFETY_SETTING_TITLES

SERVER = "apple-tools"
PACKAGE = "apple-tools-mcp"
# uvx apple-tools-mcp@1.3.0, a venv's bin/apple-tools-mcp, or a clone's start.sh or server.py.
STARTS_SERVER = re.compile(r"(.*/bin/)?apple-tools-mcp([@=\[<>~].*)?|.*/apple-tools-mcp/(start\.sh|server\.py)", re.IGNORECASE)
CLIENTS = {"claude-code": "Claude Code", "codex": "Codex", "claude-desktop": "Claude Desktop", "cursor": "Cursor"}
# These run inside the terminal app, so they use the permissions given to it.
TERMINAL_CLIENTS = ("claude-code", "codex")

MODE_VARIABLES = {title.removesuffix(" safety mode"): variable for variable, title in SAFETY_SETTING_TITLES.items()}
FULL_BY_DEFAULT = ("Messages", "Notes", "Shortcuts")
CONFIRM_VARIABLES = {"Mail": "APPLE_MAIL_MCP_CONFIRM_ACTIONS", "Messages": "APPLE_MESSAGES_MCP_CONFIRM_SENDS"}
LEVELS = {
    "read": dict.fromkeys(MODE_VARIABLES, "safe_readonly"),
    # Messages and Shortcuts have no middle ground: safe_manage already sends and runs.
    "drafts": {**dict.fromkeys(MODE_VARIABLES, "safe_manage"), "Messages": "safe_readonly", "Shortcuts": "safe_readonly"},
    "full": dict.fromkeys(MODE_VARIABLES, "full_access"),
}


class ConfigError(Exception):
    """A client config that setup must not change. The message is safe to show."""


class EntryError(ConfigError):
    """Apple Tools is already there in a form that setup cannot change."""


def effective_mode(app: str, env: dict[str, Any]) -> str:
    """The mode the server would run with, which is read only for an unknown value."""
    value = env.get(MODE_VARIABLES[app])
    if value is None:
        return "full_access" if app in FULL_BY_DEFAULT else "safe_manage"
    mode = str(value).strip()
    if app in ("Files", "System"):
        mode = mode.lower()
    return mode if mode in SAFETY_MODES else "safe_readonly"


def loosened(level: str, env: dict[str, Any]) -> list[str]:
    return [app for app, mode in LEVELS[level].items() if SAFETY_MODES.index(mode) > SAFETY_MODES.index(effective_mode(app, env))]


def merged_env(level: str, confirm: bool, current: dict[str, Any] | None, *, loosen: bool = False) -> dict[str, Any]:
    keep = [] if current is None or loosen else loosened(level, current)
    env = dict(current or {})
    for app, mode in LEVELS[level].items():
        env[MODE_VARIABLES[app]] = effective_mode(app, env) if app in keep else mode
    if confirm:
        env.update(dict.fromkeys(CONFIRM_VARIABLES.values(), "1"))
    return env


def config_path(client: str) -> Path:
    home = Path.home()
    return {
        "claude-code": Path(os.environ.get("CLAUDE_CONFIG_DIR") or home) / ".claude.json",
        "codex": Path(os.environ.get("CODEX_HOME") or home / ".codex") / "config.toml",
        "claude-desktop": home / "Library/Application Support/Claude/claude_desktop_config.json",
        "cursor": home / ".cursor/mcp.json",
    }[client]


def desktop_extension_installed() -> bool:
    return any(config_path("claude-desktop").parent.glob("Claude Extensions/*apple-tools*"))


def read_config(path: Path) -> str | None:
    try:
        return path.read_bytes().decode()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        raise ConfigError(text.CONFIG_UNREADABLE) from None


def find_entry(client: str, content: str | None) -> tuple[str, dict[str, Any] | None]:
    """Return the name and entry of the unified server, or the default name and None."""
    if content is None or not content.strip():
        return SERVER, None
    try:
        config = tomllib.loads(content) if client == "codex" else json.loads(content)
        return _ours(config.get("mcp_servers" if client == "codex" else "mcpServers", {}))
    except (ValueError, AttributeError, TypeError, RecursionError):
        raise ConfigError(text.CONFIG_UNPARSABLE) from None


def _ours(servers: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    for name, entry in sorted(servers.items(), key=lambda item: item[0] != SERVER):
        launch = [entry.get("command"), *entry.get("args", [])]
        if name == SERVER or any(STARTS_SERVER.fullmatch(str(part)) for part in launch):
            entry.get("env", {}).items()
            return name, entry
    return SERVER, None


def project_entries(client: str, content: str | None) -> list[tuple[str, str, dict[str, Any]]]:
    """Folder, name and entry of each Claude Code entry saved for one project. In that folder it wins over the user's entry."""
    if client != "claude-code" or content is None or not content.strip():
        return []
    try:
        found = [(folder, *_ours(project.get("mcpServers") or {})) for folder, project in json.loads(content).get("projects", {}).items()]
    except (ValueError, AttributeError, TypeError, RecursionError):
        raise ConfigError(text.CONFIG_UNPARSABLE) from None
    return [(folder, name, entry) for folder, name, entry in found if entry is not None]


def new_entry(env: dict[str, Any]) -> dict[str, Any]:
    return {"command": shutil.which("uvx") or "uvx", "args": [PACKAGE], "env": env}


def _add_command(client: str, name: str, entry: dict[str, Any]) -> list[str]:
    launch = ["--", entry["command"], *entry.get("args", [])]
    pairs = [f"{key}={value}" for key, value in entry["env"].items()]
    if client == "codex":
        return ["codex", "mcp", "add", name, *(part for pair in pairs for part in ("--env", pair)), *launch]
    return ["claude", "mcp", "add", "--scope", "user", "--transport", "stdio", name, *(part for pair in pairs for part in ("-e", pair)), *launch]


def snippet(client: str, entry: dict[str, Any]) -> str:
    """What to run or paste by hand for a new entry."""
    if client in TERMINAL_CLIENTS:
        return shlex.join(_add_command(client, SERVER, entry))
    return json.dumps({"mcpServers": {SERVER: entry}}, indent=2)


def check_editable(client: str, entry: dict[str, Any] | None) -> None:
    if client in TERMINAL_CLIENTS and shutil.which(_program(client)) is None:
        raise ConfigError(text.CLI_MISSING.format(program=_program(client)))
    if client == "claude-desktop" and entry is None and desktop_extension_installed():
        raise EntryError(text.EXTENSION_INSTALLED)
    if entry is None:
        return
    if "command" not in entry:
        raise EntryError(text.ENTRY_IS_HTTP)
    # The CLIs can only replace a whole entry, and would show its values to other processes.
    private = any(not key.startswith("APPLE_") or "TOKEN" in key for key in entry.get("env", {}))
    if client in TERMINAL_CLIENTS and (private or set(entry) - {"type", "command", "args", "env"}):
        raise EntryError(text.ENTRY_HAS_EXTRAS)


def _program(client: str) -> str:
    return "codex" if client == "codex" else "claude"


def save_entry(client: str, name: str, entry: dict[str, Any], old: dict[str, Any] | None, content: str | None) -> Path | None:
    """Write the entry and return the backup path, if a file was replaced by us."""
    if client not in TERMINAL_CLIENTS:
        return _write_json(config_path(client), content, name, entry)
    if read_config(config_path(client)) != content:
        raise ConfigError(text.CONFIG_CHANGED)
    # Codex replaces an entry in place. Claude Code refuses to add a name that exists.
    if old is not None and client == "claude-code" and not _run(["claude", "mcp", "remove", "--scope", "user", name]):
        raise ConfigError(text.CLI_FAILED.format(program="claude"))
    if not _run(_add_command(client, name, entry)):
        if old is not None and client == "claude-code":
            _run(_add_command(client, name, {**old, "env": old.get("env", {})}))
        raise ConfigError(text.CLI_FAILED.format(program=_program(client)))
    return None


def _run(command: list[str]) -> bool:
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, check=False, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def refuse_symlink(path: Path) -> None:
    if path.is_symlink() or path.parent.is_symlink():
        raise ConfigError(text.CONFIG_SYMLINK)


def _write_json(path: Path, content: str | None, name: str, entry: dict[str, Any]) -> Path | None:
    refuse_symlink(path)
    updated = insert_entry(content or "", name, entry)
    temporary = backup = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = 0o600 if content is None else stat.S_IMODE(path.stat().st_mode)
        temporary = _write_beside(path, updated, mode)
        if read_config(path) != content:
            raise ConfigError(text.CONFIG_CHANGED)
        if content is not None:
            backup = path.with_name(f"{path.name}.backup-{datetime.now():%Y%m%d-%H%M%S-%f}")
            _write_beside(path, content, mode).rename(backup)
        temporary.replace(path)
    except OSError:
        raise ConfigError(text.CONFIG_NOT_WRITTEN) from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return backup


def _write_beside(path: Path, content: str, mode: int) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(content.encode())
        handle.flush()
        os.fchmod(descriptor, mode)
        os.fsync(descriptor)
    return Path(name)


def insert_entry(content: str, name: str, entry: dict[str, Any]) -> str:
    """Set mcpServers[name] by editing only that part of the text."""
    if not content.strip():
        return json.dumps({"mcpServers": {name: entry}}, indent=2) + "\n"
    expected = json.loads(content)
    expected.setdefault("mcpServers", {})[name] = entry
    root, root_end = _members(content, content.index("{"))
    if "mcpServers" in root:
        servers, servers_end = _members(content, root["mcpServers"][0])
        updated = _set_member(content, servers, servers_end, name, entry, depth=2)
    else:
        updated = _set_member(content, root, root_end, "mcpServers", {name: entry}, depth=1)
    if json.loads(updated) != expected:
        raise ConfigError(text.CONFIG_NOT_WRITTEN)
    return updated


def _skip_space(content: str, position: int) -> int:
    while content[position] in " \t\r\n":
        position += 1
    return position


def _members(content: str, brace: int) -> tuple[dict[str, tuple[int, int]], int]:
    """Where each value of a JSON object starts and ends, and where the object closes."""
    found: dict[str, tuple[int, int]] = {}
    position = _skip_space(content, brace + 1)
    while content[position] != "}":
        if content[position] == ",":
            position = _skip_space(content, position + 1)
        key, position = json.JSONDecoder().raw_decode(content, position)
        start = _skip_space(content, _skip_space(content, position) + 1)
        end = json.JSONDecoder().raw_decode(content, start)[1]
        found[key] = (start, end)
        position = _skip_space(content, end)
    return found, position


def _set_member(content: str, members: dict[str, tuple[int, int]], close: int, key: str, value: Any, depth: int) -> str:
    first_line = next((line for line in content.splitlines()[1:] if line.strip()), "")
    indent = first_line[: len(first_line) - len(first_line.lstrip())] or "  "
    newline = "\r\n" if "\r\n" in content else "\n"
    rendered = json.dumps(value, indent=indent).replace("\n", newline + indent * depth)
    if key in members:
        start, end = members[key]
        return content[:start] + rendered + content[end:]
    member = f"{newline}{indent * depth}{json.dumps(key)}: {rendered}"
    if members:
        end = max(end for _, end in members.values())
        return f"{content[:end]},{member}{content[end:]}"
    return f"{content[:close].rstrip()}{member}{newline}{indent * (depth - 1)}{content[close:]}"
