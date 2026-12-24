"""`apple-tools-mcp setup`: connect a client, build the helpers and ask for permissions."""

from __future__ import annotations

import argparse
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from apple_agent_mcp import clients, mac_checks
from apple_agent_mcp import onboarding_text as text
from apple_agent_mcp.doctor import prerequisites, show
from apple_mcp_common import signed_helper
from apple_mcp_common.native import NativeHelperError

FULL_DISK_ACCESS_PAGE = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"


def _choose(question: str, options: dict[str, str]) -> str:
    print(f"\n{question}")
    for number, label in enumerate(options.values(), 1):
        print(f"  {number}. {label}")
    while True:
        answer = input(text.ASK_NUMBER).strip()
        if answer.isdecimal() and 1 <= int(answer) <= len(options):
            return list(options)[int(answer) - 1]


def _agree(question: str, *, default: bool = True) -> bool:
    answer = input(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    return answer in ("y", "yes") or (default and not answer)


def _show_access(env: dict[str, Any]) -> None:
    print(f"\n{text.ACCESS_TABLE}:")
    for app, variable in clients.MODE_VARIABLES.items():
        mode = clients.effective_mode(app, env)
        print(f"  {app:<10} {text.MODE_ALLOWS[app][mode]}\n             {variable}={mode}")
    for app, variable in clients.CONFIRM_VARIABLES.items():
        if env.get(variable) == "1":
            print(f"  {app:<10} {variable}=1")
    print(text.READING_NOTE)


def _show_change(client: str, old: dict[str, Any] | None, entry: dict[str, Any]) -> None:
    if old is None:
        label = text.WILL_RUN if client in clients.TERMINAL_CLIENTS else text.WILL_WRITE.format(path=_short(clients.config_path(client)))
        print(f"\n{label}\n{clients.snippet(client, entry)}")
        return
    before = old.get("env", {})
    print(f"\n{text.WILL_EDIT.format(client=clients.CLIENTS[client])}")
    for app, variable in clients.MODE_VARIABLES.items():
        if before.get(variable) != entry["env"][variable]:
            print(f"  {variable}: {clients.effective_mode(app, before)} -> {entry['env'][variable]}")
    for variable in (*clients.CONFIRM_VARIABLES.values(), signed_helper.SWITCH):
        if before.get(variable) != entry["env"].get(variable):
            print(f"  {variable}: -> 1")
    if old.get("args") != entry.get("args"):
        print(f"  args: -> {shlex.join(entry['args'])}")
    if client == "claude-code":
        print(text.WILL_REPLACE)


def _short(path: Path) -> str:
    return str(path).replace(str(Path.home()), "~", 1)


def _configure(client: str, level: str, confirm: bool, options: argparse.Namespace) -> dict[str, Any] | None:
    """Show and save the client's settings and return them. None means setup should stop."""
    fresh = clients.new_entry(clients.merged_env(level, confirm, None))
    if options.signed_helper:
        fresh = clients.with_signed_helper(fresh)
    if client == "json":
        _show_access(fresh["env"])
        print(f"\n{text.PASTE_THIS}\n{clients.snippet(client, fresh)}")
        return fresh["env"]
    title = clients.CLIENTS[client]
    try:
        path = clients.config_path(client)
        if client not in clients.TERMINAL_CLIENTS:
            clients.refuse_symlink(path)
        content = clients.read_config(path)
        name, old = clients.find_entry(client, content)
        clients.check_editable(client, old)
        entry = fresh
        if old is not None:
            before = old.get("env", {})
            looser = clients.loosened(level, before)
            if looser:
                print(f"\n{text.EXISTING_KEEPS.format(client=title)}")
                for app in looser:
                    print(f"  {app}: {clients.effective_mode(app, before)} -> {clients.LEVELS[level][app]}")
            allow = bool(looser) and not options.yes and not options.dry_run and _agree(text.ASK_LOOSEN, default=False)
            if looser and not allow:
                print(text.KEPT_STRICT)
            entry = {**old, "env": clients.merged_env(level, confirm, before, loosen=allow)}
            if options.signed_helper:
                entry = clients.with_signed_helper(entry)
        _show_access(entry["env"])
        if old == entry:
            print(f"\n{text.NOTHING_TO_CHANGE.format(client=title)}")
            return entry["env"]
        _show_change(client, old, entry)
        if options.dry_run:
            return entry["env"]
        if client not in clients.TERMINAL_CLIENTS:
            print(text.QUIT_FIRST.format(client=title))
        if not options.yes and not _agree(text.ASK_SAVE):
            print(text.NOT_SAVED.format(client=title))
            return None
        backup = clients.save_entry(client, name, entry, old, content)
    except clients.EntryError as error:
        _show_access(fresh["env"])
        print(f"\n{error}")
        return None
    except clients.ConfigError as error:
        print(f"\n{error}\n{text.BY_HAND}\n{clients.snippet(client, fresh)}")
        return None
    print(text.SAVED)
    if backup is not None:
        print(text.BACKUP.format(path=_short(backup)))
    return entry["env"]


def _build_helpers() -> None:
    print(f"\n{text.BUILDING}")
    for app, (path, build) in mac_checks.helpers().items():
        print(f"  {app}... ", end="", flush=True)
        try:
            if not path.is_file():
                build()
            print("ok")
        except NativeHelperError as error:
            print(text.BUILD_FAILED.format(code=error.error_code, fix=error.suggestion or text.UPDATE_TOOLS))


def _controlled_apps(client: str, env: dict[str, Any]) -> list[str]:
    """Apps whose Automation permission is worth asking for from this terminal."""
    if client not in clients.TERMINAL_CLIENTS:
        return []
    sends = clients.effective_mode("Messages", env) != "safe_readonly"
    return [app for app in mac_checks.BUNDLE_IDS if app != "Messages" or sends]


def _ask_permissions(client: str, env: dict[str, Any], yes: bool) -> None:
    host = mac_checks.host_app() or text.UNKNOWN_HOST
    print(f"\n{text.PERMISSIONS}")
    for app in mac_checks.STATUS_COMMANDS:
        state, held_by_helper = mac_checks.data_access(app)
        if state == "not_built":
            print(f"\n{text.ACCESS.format(app=app, state=text.STATES[state])}")
            continue
        print(f"\n{text.WHY[app]}")
        if state == "not_asked" and (yes or _agree(text.ASK_PERMISSION)):
            mac_checks.read_items(app)
            state, held_by_helper = mac_checks.data_access(app)
        print(f"  {text.STATES[state]}")
        if state == "allowed":
            print(f"  {text.HELD_BY_HELPER if held_by_helper else text.HELD_BY_HOST.format(host=host)}")
        elif state in ("denied", "limited"):
            print(f"  {text.TURN_ON_DATA.format(pane='Calendars' if app == 'Calendar' else app, app=app, host=host)}")
    if client not in clients.TERMINAL_CLIENTS:
        print(f"\n{text.OTHER_HOST.format(client=clients.CLIENTS.get(client, 'your AI app'))}")
        uv = shutil.which("uv")
        if client == "claude-desktop" and uv:
            print(text.DESKTOP_HOST.format(uv=Path(uv).resolve()))
        return
    for app in _controlled_apps(client, env):
        print(f"\n{text.WHY[app].format(host=host)}")
        state = mac_checks.automation(app)
        if state in ("not_asked", "not_running") and (yes or _agree(text.ASK_PERMISSION)):
            state = mac_checks.open_with_apple_events(app)
        print(f"  {text.STATES[state]}")
        if state == "denied":
            print(f"  {text.TURN_ON_AUTOMATION.format(app=app, host=host)}")
    print(f"\n{text.SAME_TERMINAL.format(host=host, client=clients.CLIENTS[client])}")
    if mac_checks.message_history() == "denied":
        print(f"\n{text.HISTORY.format(host=host)}")
        if not yes and _agree(text.ASK_OPEN_SETTINGS, default=False):
            subprocess.run(["/usr/bin/open", FULL_DISK_ACCESS_PAGE], check=False)


def _ask_signed_helper(yes: bool) -> None:
    print(f"\n{text.SIGNED_PERMISSIONS}")
    for app, state in (mac_checks.signed_helper_access() or {}).items():
        print(f"\n{text.WHY[app]}")
        if state == "not_asked" and (yes or _agree(text.ASK_PERMISSION)):
            state = mac_checks.ask_signed_helper(app)
        print(f"  {text.STATES.get(state, text.STATES['unknown'])}")


def _first_read() -> str | None:
    for app in mac_checks.STATUS_COMMANDS:
        if mac_checks.data_access(app)[0] == "allowed" and (count := mac_checks.read_items(app)) is not None:
            print(f"\n{text.READ_WORKED.format(app=app, count=count, items=text.ITEMS[app])}")
            return app
    print(f"\n{text.NO_READ}")
    return None


def _run(options: argparse.Namespace, interactive: bool) -> int:
    print(text.CHECKING)
    checks = prerequisites(uv_missing="problem", tools_missing="problem")
    show(checks)
    if any(check.status == "problem" for check in checks) and not options.dry_run:
        print(f"\n{text.FIX_FIRST}")
        return 1
    installed = signed_helper.executable() is not None
    if options.signed_helper and not installed:
        print(f"\n{text.SIGNED_NOT_INSTALLED}")
        return 1
    client = options.client or _choose(text.ASK_CLIENT, {**clients.CLIENTS, "json": text.CLIENT_JSON})
    level = options.access or _choose(text.ASK_ACCESS, text.LEVELS)
    confirm = options.confirm
    if not confirm and level != "read" and interactive and not options.yes and not options.dry_run:
        print(f"\n{text.CONFIRM_LIMITS}")
        confirm = _agree(text.ASK_CONFIRM, default=False)
    if installed and interactive and not options.signed_helper and not options.yes and not options.dry_run:
        options.signed_helper = _agree(f"\n{text.ASK_SIGNED}", default=False)
    env = _configure(client, level, confirm, options)
    if env is None:
        return 1
    if options.dry_run:
        apps = [*mac_checks.STATUS_COMMANDS, *_controlled_apps(client, env)]
        print(f"\n{text.DRY_HELPERS.format(apps=', '.join(mac_checks.helpers()))}")
        print(f"{text.DRY_PERMISSIONS.format(apps=', '.join(apps))}\n\n{text.DRY_RUN}")
        return 0
    _build_helpers()
    app = None
    if interactive:
        _ask_permissions(client, env, options.yes)
        if options.signed_helper:
            _ask_signed_helper(options.yes)
        app = _first_read()
    else:
        print(f"\n{text.NO_TERMINAL_PERMISSIONS}")
    print(f"\n{text.NEXT.format(client=clients.CLIENTS.get(client, 'your AI app'))}\n\n  {text.FIRST_PROMPTS[app]}")
    return 0


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="apple-tools-mcp setup", description=text.USAGE_SETUP)
    parser.add_argument("--client", choices=[*clients.CLIENTS, "json"], help="the AI app to connect")
    parser.add_argument("--access", choices=list(clients.LEVELS), help="how much the assistant may do")
    parser.add_argument("--confirm", action="store_true", help="ask in the AI app before mail and messages are sent or mail is deleted")
    parser.add_argument("--signed-helper", action="store_true", help="read through the signed helper, if it is installed")
    parser.add_argument("--yes", action="store_true", help="accept every step, but never loosen stricter settings you already have")
    parser.add_argument("--dry-run", action="store_true", help="show what would change and do nothing")
    options = parser.parse_args(arguments)
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if not interactive and not (options.client and options.access and (options.yes or options.dry_run)):
        print(text.NEEDS_ANSWERS, file=sys.stderr)
        return 2
    try:
        return _run(options, interactive)
    except (KeyboardInterrupt, EOFError):
        print(text.STOPPED)
        return 130
