"""`apple-tools-mcp doctor`: a report that is safe to paste into a public issue.

Output is built only from onboarding_text, app and package names we define, version
numbers, recognised mode names and the host app's name. Never add a value or an error
message that came from a config file, the environment or another program.
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Any, NamedTuple

from apple_agent_mcp import clients, mac_checks
from apple_agent_mcp import onboarding_text as text
from apple_mcp_common import signed_helper
from apple_mcp_common.runtime import require_loopback_host

OFF_VALUES = {"0", "false", "no", "off"}


class Check(NamedTuple):
    status: str
    text: str
    fix: str | None = None


def _bad(status: str, words: tuple[str, str], **values: str) -> Check:
    return Check(status, words[0].format(**values), words[1].format(**values))


def prerequisites(*, uv_missing: str, tools_missing: str) -> list[Check]:
    version, uv = mac_checks.macos_version(), mac_checks.uv_version()
    if not version:
        return [_bad("problem", text.MACOS_NONE)]
    old = int(version.split(".")[0]) < 14
    return [
        _bad("warning", text.MACOS_OLD, version=version) if old else Check("ok", text.MACOS_OK.format(version=version)),
        Check("ok", text.PYTHON_OK.format(version=mac_checks.python_version())),
        Check("ok", text.UV_OK.format(version=uv)) if uv else _bad(uv_missing, text.UV_MISSING),
        Check("ok", text.TOOLS_OK) if mac_checks.command_line_tools() else _bad(tools_missing, text.TOOLS_MISSING),
    ]


def _versions() -> Check:
    versions = mac_checks.package_versions()
    own = versions.pop("apple-tools-mcp")
    if own is None:
        return _bad("warning", text.VERSIONS_SOURCE)
    if missing := [name for name, version in versions.items() if version is None]:
        return _bad("problem", text.VERSIONS_MISSING, names=", ".join(missing))
    if different := [f"{name} {version}" for name, version in versions.items() if version != own]:
        return _bad("warning", text.VERSIONS_DIFFER, version=own, names=", ".join(different))
    return Check("ok", text.VERSIONS_OK.format(version=own))


def _data_permission(app: str, host: str) -> Check:
    state, held_by_helper = mac_checks.data_access(app)
    if state == "allowed":
        return Check("ok", (text.ACCESS_BY_HELPER if held_by_helper else text.ACCESS_BY_HOST).format(app=app, host=host))
    if state == "not_built":
        fix = text.BUILD_FIRST
    elif state in ("denied", "limited"):
        fix = text.TURN_ON_DATA.format(pane="Calendars" if app == "Calendar" else app, app=app, host=host)
    else:
        fix = text.ASK_ON_USE.format(app=app)
    # Denied here means both the host app and the helper are, so no AI app can use it.
    return Check("problem" if state == "denied" else "warning", text.ACCESS.format(app=app, state=text.STATES[state]), fix)


def _signed_helper() -> list[Check]:
    access = mac_checks.signed_helper_access()
    if access is None:
        return [_bad("warning", text.SIGNED_MISSING)] if signed_helper.enabled() else []
    if not access:
        return [_bad("warning", text.SIGNED_BROKEN)]
    checks = []
    for app, state in access.items():
        line = text.SIGNED_ACCESS.format(app=app, state=text.STATES.get(state, text.STATES["unknown"]))
        fix = {"allowed": None, "not_asked": text.SIGNED_ASK}.get(state, text.SIGNED_TURN_ON.format(pane="Calendars" if app == "Calendar" else app))
        checks.append(Check("warning" if fix else "ok", line, fix))
    return checks


def _automation_permission(app: str, host: str) -> Check:
    state = mac_checks.automation(app)
    fixes = {"denied": text.TURN_ON_AUTOMATION, "not_running": text.OPEN_APP, "allowed": None}
    fix = fixes.get(state, text.ASK_ON_USE)
    return Check("warning" if fix else "ok", text.CONTROL.format(app=app, host=host, state=text.STATES[state]), fix and fix.format(app=app, host=host))


def _history_permission(host: str) -> Check:
    state = mac_checks.message_history()
    line = text.MESSAGE_HISTORY.format(host=host, state=text.STATES[state])
    return Check("ok", line) if state in ("allowed", "no_history") else Check("warning", line, text.MESSAGE_HISTORY_FIX.format(host=host))


def _http(source: str, env: dict[str, Any]) -> Check:
    def value(name: str, default: str = "") -> str:
        return str(env.get(f"APPLE_AGENT_MCP_{name}", default)).strip()

    if (value("TRANSPORT", "stdio").lower() or "stdio") == "stdio":
        return Check("ok", text.HTTP_OFF.format(source=source))
    broken = []
    try:
        require_loopback_host(value("HOST", "127.0.0.1"))
    except ValueError:
        broken.append("APPLE_AGENT_MCP_HOST")
    if value("HTTP_AUTH").lower() not in {"", "1", "true", "yes", "on"}:
        broken.append("APPLE_AGENT_MCP_HTTP_AUTH")
    if "APPLE_AGENT_MCP_HTTP_TOKEN" in env and not 43 <= len(value("HTTP_TOKEN")) <= 512:
        broken.append("APPLE_AGENT_MCP_HTTP_TOKEN")
    if broken:
        return _bad("problem", text.HTTP_BROKEN, source=source, names=", ".join(broken))
    return Check("ok", text.HTTP_OK.format(source=source))


def _access(client: str, env: dict[str, Any]) -> list[Check]:
    modes = ", ".join(f"{app} {clients.effective_mode(app, env)}" for app in clients.MODE_VARIABLES)
    asks = {app: name in env and str(env[name]).strip().lower() not in OFF_VALUES for app, name in clients.CONFIRM_VARIABLES.items()}
    checks = [
        Check("ok", text.MODES.format(client=client, modes=modes)),
        Check("ok", text.CONFIRMS.format(client=client, confirms=", ".join(f"{app} {'yes' if on else 'no'}" for app, on in asks.items()))),
    ]
    unknown = [app for app, name in clients.MODE_VARIABLES.items() if name in env and str(env[name]).strip().lower() != clients.effective_mode(app, env)]
    if unknown:
        checks.append(_bad("problem", text.MODES_INVALID, client=client, apps=", ".join(unknown)))
    return checks


def _clients() -> list[Check]:
    checks: list[Check] = []
    extension = clients.desktop_extension_installed()
    for client, name in clients.CLIENTS.items():
        try:
            _, entry = clients.find_entry(client, clients.read_config(clients.config_path(client)))
        except clients.ConfigError:
            checks.append(_bad("problem", text.CLIENT_BROKEN, client=name))
            continue
        if client == "claude-desktop" and extension:
            checks.append(_bad("warning", text.CLIENT_TWICE) if entry else Check("ok", text.CLIENT_EXTENSION))
        elif entry is not None and "command" in entry:
            checks.append(Check("ok", text.CLIENT_OK.format(client=name)))
        if entry is not None and "command" not in entry:
            checks.append(Check("ok", text.CLIENT_HTTP.format(client=name)))
        elif entry is not None:
            env = entry.get("env", {})
            checks += [*_access(name, env), _http(name, env)]
            if signed_helper.enabled(env):
                checks.append(Check("ok", text.SIGNED_ON.format(client=name)))
    return checks or [_bad("warning", text.NO_CLIENT)]


def report() -> dict[str, Any]:
    host = mac_checks.host_app() or text.UNKNOWN_HOST
    missing = [app for app, (path, _) in mac_checks.helpers().items() if not path.is_file()]
    checks = [
        *prerequisites(uv_missing="warning", tools_missing="problem" if missing else "warning"),
        _versions(),
        _bad("warning", text.HELPERS_MISSING, apps=", ".join(missing)) if missing else Check("ok", text.HELPERS_OK),
        *(_data_permission(app, host) for app in mac_checks.STATUS_COMMANDS),
        *_signed_helper(),
        *(_automation_permission(app, host) for app in mac_checks.BUNDLE_IDS),
        _history_permission(host),
        *_clients(),
        _http(text.THIS_SHELL, dict(os.environ)),
    ]
    return {
        "usable": all(check.status != "problem" for check in checks),
        "host_app": host,
        "checks": checks,
        "not_checked": text.NOT_CHECKED,
    }


def show(checks: list[Check]) -> None:
    for check in checks:
        print(f"{check.status:<8} {check.text}")
        if check.fix:
            print(f"         Fix: {check.fix}")


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="apple-tools-mcp doctor", description=text.USAGE_DOCTOR)
    parser.add_argument("--json", action="store_true", help="print JSON")
    options = parser.parse_args(arguments)
    result = report()
    if options.json:
        print(json.dumps({**result, "checks": [check._asdict() for check in result["checks"]]}, indent=2))
    else:
        show(result["checks"])
        print(f"\n{text.APPLIES_TO.format(host=result['host_app'])}\n\n{text.NOT_CHECKED_TITLE}:")
        print("\n".join(f"  - {line}" for line in result["not_checked"]))
        print(f"\n{text.USABLE if result['usable'] else text.NOT_USABLE}")
    return 0 if result["usable"] else 1
