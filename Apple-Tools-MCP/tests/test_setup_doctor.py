"""setup and doctor, with a temporary HOME and every other program replaced by a fake."""

from __future__ import annotations

import ctypes
import importlib
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from apple_agent_mcp import clients, doctor, mac_checks, setup
from apple_agent_mcp import onboarding_text as text
from apple_mcp_common.native import NativeHelperError
from apple_mcp_common.safety import SAFETY_MODES

REAL_POPEN = subprocess.Popen
SECRET = "sk-planted-secret-4242"
CONFIG_MODULES = {
    app: f"apple_{app.lower()}_mcp.config"
    for app in ("Mail", "Calendar", "Reminders", "Files", "System", "Contacts", "Notes", "Messages", "Shortcuts", "Maps")
}


def _clear_settings() -> None:
    for module in CONFIG_MODULES.values():
        clear = getattr(importlib.import_module(module).load_settings, "cache_clear", None)
        if clear:
            clear()


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    folder = tmp_path / "planted-user"
    folder.mkdir()
    for name in list(os.environ):
        if name.startswith("APPLE_") or name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(folder))
    _clear_settings()
    yield folder
    _clear_settings()


class Commands:
    """Stands in for subprocess.run and remembers every command."""

    def __init__(self) -> None:
        self.ran: list[list[str]] = []
        self.failing: tuple[str, ...] = ()
        self.helper_status = "authorized"
        self.held_by_helper = True

    def __call__(self, command, **options):
        self.ran.append(command)
        output = ""
        if command[0] == "uvx":
            output = f"uvx 0.13.6 ({SECRET})"
        elif command[0].endswith("xcode-select"):
            output = "/nonexistent"
        elif ".apple-mcps" in command[0]:
            output = json.dumps({"status": self.helper_status, "helper_is_responsible": self.held_by_helper, "message": SECRET, "count": 3, "items": [SECRET]})
        code = 1 if command[1:3] == list(self.failing) else 0
        return subprocess.CompletedProcess(command, code, output if options.get("text") else output.encode(), SECRET)


@pytest.fixture(autouse=True)
def commands(monkeypatch):
    fake = Commands()
    monkeypatch.setattr(subprocess, "run", fake)
    monkeypatch.setattr(subprocess, "Popen", lambda *_, **__: pytest.fail("started a program"))
    monkeypatch.setattr("shutil.which", lambda name, **_: f"/bin/{name}")
    monkeypatch.setattr(mac_checks, "macos_version", lambda: "27.4")
    monkeypatch.setattr(mac_checks, "command_line_tools", lambda: True)
    monkeypatch.setattr(mac_checks, "host_app", lambda: "Terminal")
    monkeypatch.setattr(mac_checks, "automation", lambda _app: "not_running")
    return fake


@pytest.fixture
def answers(monkeypatch):
    """Pretend a person is at the terminal and types these answers."""

    def give(*lines: str) -> None:
        remaining = iter(lines)
        monkeypatch.setattr("builtins.input", lambda _prompt: next(remaining))
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
        monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)

    return give


def _build_all_helpers() -> None:
    for path, _ in mac_checks.helpers().values():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fake")


def _write(client: str, content: str) -> Path:
    path = clients.config_path(client)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


# Startup


def test_starting_the_server_does_not_load_setup_or_doctor(home) -> None:
    code = (
        "import sys; sys.argv = ['apple-tools-mcp']\n"
        "from apple_agent_mcp.tools import main\n"
        "main()\n"
        "names = {'setup', 'doctor', 'clients', 'mac_checks', 'onboarding_text'}\n"
        "print(sorted(names & {n.removeprefix('apple_agent_mcp.') for n in sys.modules}), file=sys.stderr)"
    )
    process = REAL_POPEN([sys.executable, "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    stdout, stderr = process.communicate(timeout=60)
    assert process.returncode == 0, stderr
    assert stdout == ""
    assert stderr.splitlines()[-1] == "[]"
    assert not list(home.iterdir())


@pytest.mark.parametrize("command", ["setup", "doctor"])
def test_the_commands_are_reached_from_the_entry_point(monkeypatch, command) -> None:
    from apple_agent_mcp import tools

    monkeypatch.setattr(sys, "argv", ["apple-tools-mcp", command, "--flag"])
    monkeypatch.setattr(f"apple_agent_mcp.{command}.main", lambda arguments: 7 if arguments == ["--flag"] else 0)
    with pytest.raises(SystemExit) as stopped:
        tools.main()
    assert stopped.value.code == 7


# Access levels


@pytest.mark.parametrize("value", [None, "", "safe_readonly", " full_access ", "FULL_ACCESS", "typo"])
@pytest.mark.parametrize("app", clients.MODE_VARIABLES)
def test_effective_mode_matches_the_server(monkeypatch, app, value) -> None:
    env = {} if value is None else {clients.MODE_VARIABLES[app]: value}
    for name, setting in env.items():
        monkeypatch.setenv(name, setting)
    settings = importlib.import_module(CONFIG_MODULES[app]).load_settings()
    assert clients.effective_mode(app, env) == str(getattr(settings, "safety_mode", None) or settings.safety_profile.value)


CANNOT = {
    "read": {
        "Mail": ["mail_send_message", "mail_compose_draft", "mail_delete_message"],
        "Messages": ["messages_send_message"],
        "Calendar": ["calendar_create_event", "calendar_delete_event"],
        "Reminders": ["reminders_create_reminder"],
        "Contacts": ["contacts_create_contact"],
        "Notes": ["notes_create_note", "notes_delete_note"],
        "Shortcuts": ["shortcuts_run_shortcut"],
        "Files": ["files_create_folder"],
        "System": ["system_set_clipboard"],
    },
    "drafts": {
        "Mail": ["mail_send_message"],
        "Messages": ["messages_send_message", "messages_send_attachment"],
        "Reminders": ["reminders_delete_reminder"],
        "Contacts": ["contacts_delete_contact"],
        "Shortcuts": ["shortcuts_run_shortcut"],
        "Files": ["files_delete_path", "files_replace_text"],
        "System": ["system_open_application"],
    },
}
# The words shown for "drafts" admit to these.
DRAFTS_STILL_ALLOWS = {"Mail": "mail_delete_message", "Calendar": "calendar_delete_event", "Notes": "notes_delete_note"}


def _blocked(app: str, action: str) -> bool:
    package = f"apple_{app.lower()}_mcp"
    permissions = importlib.import_module(f"{package}.permissions")
    try:
        if app == "Mail":
            permissions.ensure_tool_allowed(importlib.import_module(f"{package}.config").load_settings().safety_profile, action)
        else:
            permissions.ensure_action_allowed(action)
    except Exception as error:
        assert getattr(error, "error_code", "") != "UNKNOWN_ACTION"
        return True
    return False


@pytest.mark.parametrize("level", CANNOT)
def test_the_servers_block_what_a_level_says_it_blocks(monkeypatch, level) -> None:
    for name, value in clients.merged_env(level, False, None).items():
        monkeypatch.setenv(name, value)
    _clear_settings()
    for app, actions in CANNOT[level].items():
        assert all(_blocked(app, action) for action in actions), app
    if level == "drafts":
        assert not any(_blocked(app, action) for app, action in DRAFTS_STILL_ALLOWS.items())


def test_every_mode_has_words() -> None:
    assert set(text.MODE_ALLOWS) == set(clients.MODE_VARIABLES)
    assert all(tuple(words) == SAFETY_MODES for words in text.MODE_ALLOWS.values())


# Writing config files


@pytest.mark.parametrize(
    "content",
    [
        "{}",
        '{"a": [1, 2], "b": "} , {"}',
        '{\n\t"a": [1,   2],\n\t"mcpServers": {}\n}\n',
        '{\n    "mcpServers": {\n        "other": {"env": {"KEY": "a\\"}b"}}\n    },\n    "z": 1e5\n}\n',
        '{\r\n  "mcpServers": {\r\n    "other": {}\r\n  }\r\n}\r\n',
        '{"mcpServers": {"apple-tools": {"command": "old"}, "z": {"args": [ ]}}, "q": null}',
    ],
)
def test_only_our_entry_changes(content) -> None:
    entry = {"command": "uvx", "args": ["apple-tools-mcp"], "env": {"A": "1"}}
    updated = clients.insert_entry(content, "apple-tools", entry)
    expected = json.loads(content)
    expected.setdefault("mcpServers", {})["apple-tools"] = entry
    assert json.loads(updated) == expected
    for untouched in ('[1, 2], "b": "} , {"', "[1,   2]", '{"KEY": "a\\"}b"}', "1e5", '{"args": [ ]}}, "q": null'):
        assert (untouched in content) == (untouched in updated)
    assert "\r\n" not in content or "\n" not in updated.replace("\r\n", "")


def test_saving_backs_up_and_keeps_permissions_and_other_servers(capsys) -> None:
    before = json.dumps({"mcpServers": {"other": {"env": {"KEY": SECRET}}}})
    path = _write("cursor", before)
    path.chmod(0o640)
    assert setup.main(["--client", "cursor", "--access", "read", "--yes"]) == 0
    servers = json.loads(path.read_text())["mcpServers"]
    assert servers["other"] == {"env": {"KEY": SECRET}}
    assert servers["apple-tools"]["env"] == clients.merged_env("read", False, None)
    backup = next(path.parent.glob("mcp.json.backup-*"))
    assert backup.read_text() == before
    assert {stat.S_IMODE(file.stat().st_mode) for file in path.parent.iterdir()} == {0o640}
    assert len(list(path.parent.iterdir())) == 2
    assert SECRET not in capsys.readouterr().out


def test_a_new_config_file_is_private(home) -> None:
    assert setup.main(["--client", "claude-desktop", "--access", "read", "--yes"]) == 0
    assert stat.S_IMODE(clients.config_path("claude-desktop").stat().st_mode) == 0o600


@pytest.mark.parametrize("content", ["{// a comment\n}", f'{{"mcpServers": "{SECRET}"}}', "[]", '{"mcpServers": {"apple-tools": 3}}'])
def test_a_config_that_does_not_parse_is_left_alone(capsys, content) -> None:
    path = _write("cursor", content)
    assert setup.main(["--client", "cursor", "--access", "read", "--yes"]) == 1
    output = capsys.readouterr().out
    assert path.read_text() == content
    assert '"apple-tools"' in output and SECRET not in output


@pytest.mark.parametrize("link", ["file", "folder"])
def test_symbolic_links_are_refused(home, link) -> None:
    real = home / "real"
    real.mkdir()
    (real / "mcp.json").write_text("{}")
    if link == "folder":
        (home / ".cursor").symlink_to(real)
    else:
        (home / ".cursor").mkdir()
        (home / ".cursor/mcp.json").symlink_to(real / "mcp.json")
    assert setup.main(["--client", "cursor", "--access", "read", "--yes"]) == 1
    assert (real / "mcp.json").read_text() == "{}"


LIMITS = {"APPLE_MAIL_MCP_SAFETY_PROFILE": "safe_readonly", "APPLE_CALENDAR_MCP_ALLOWED_CALENDARS": SECRET}


def _by_hand(output: str) -> str:
    return output[output.index("To do it yourself"):]


def test_steps_by_hand_keep_the_limits_of_an_entry_behind_a_link(home, capsys) -> None:
    (home / "real.json").write_text(json.dumps({"mcpServers": {"apple-tools": {"command": "uvx", "args": ["apple-tools-mcp"], "env": LIMITS}}}))
    (home / ".cursor").mkdir()
    (home / ".cursor/mcp.json").symlink_to(home / "real.json")
    assert setup.main(["--client", "cursor", "--access", "full", "--yes"]) == 1
    output = capsys.readouterr().out
    assert "keep the Apple Tools entry" in _by_hand(output) and "mcpServers" not in output and SECRET not in output
    assert "APPLE_NOTES_MCP_SAFETY_MODE=full_access" in _by_hand(output) and "APPLE_MAIL_MCP" not in _by_hand(output)


def test_steps_by_hand_keep_the_limits_when_the_codex_command_fails(commands, capsys) -> None:
    _write("codex", '[mcp_servers.apple-tools]\ncommand = "uvx"\nargs = ["apple-tools-mcp"]\n[mcp_servers.apple-tools.env]\n' + "".join(f'{key} = "{value}"\n' for key, value in LIMITS.items()))
    commands.failing = ("mcp", "add")
    assert setup.main(["--client", "codex", "--access", "full", "--yes"]) == 1
    output = _by_hand(capsys.readouterr().out)
    assert "codex mcp add" not in output and "APPLE_MAIL_MCP" not in output and SECRET not in output


def test_steps_by_hand_for_a_file_that_cannot_be_read_warn_about_limits(capsys) -> None:
    _write("cursor", "{// a comment\n}")
    assert setup.main(["--client", "cursor", "--access", "full", "--yes"]) == 1
    assert "limits included" in _by_hand(capsys.readouterr().out)


def test_entries_for_one_project_are_reported(home, capsys) -> None:
    entry = {"command": "uvx", "args": ["apple-tools-mcp"], "env": {"APPLE_MESSAGES_MCP_SAFETY_MODE": "full_access"}}
    other = {"command": "npx", "args": ["other"]}
    path = _write("claude-code", json.dumps({"projects": {f"{home}/{SECRET}": {"mcpServers": {"mine": entry}}, "/other-project": {"mcpServers": {"other": other}}, "/c": {}}}))
    before = path.read_text()
    assert setup.main(["--client", "claude-code", "--access", "read", "--yes"]) == 0
    output = capsys.readouterr().out
    assert f"~/{SECRET}" in output and "claude mcp remove --scope local mine" in output and "/other-project" not in output
    assert path.read_text() == before

    doctor.main([])
    report = capsys.readouterr().out
    assert "single projects (1)" in report and "Messages full_access" in report and "not set up in" not in report
    assert SECRET not in report


def test_a_file_that_changed_meanwhile_is_not_overwritten() -> None:
    path = _write("cursor", '{"new": 1}')
    with pytest.raises(clients.ConfigError):
        clients.save_entry("cursor", "apple-tools", {}, None, "{}")
    assert path.read_text() == '{"new": 1}'
    assert len(list(path.parent.iterdir())) == 1


@pytest.mark.parametrize(
    ("command", "args", "ours"),
    [
        ("uvx", ["apple-tools-mcp@1.3.0"], True),
        ("/repo/Apple-Tools-MCP/start.sh", [], True),
        ("/repo/.venv/bin/apple-tools-mcp", [], True),
        ("npx", ["server-filesystem", "/repo/apple-tools-mcp"], False),
        ("uvx", ["apple-mcp-mail"], False),
    ],
)
def test_an_entry_under_another_name_is_found_by_what_it_starts(command, args, ours) -> None:
    entry = {"command": command, "args": args}
    expected = ("mine", entry) if ours else ("apple-tools", None)
    assert clients.find_entry("cursor", json.dumps({"mcpServers": {"mine": entry}})) == expected


# Clients with their own command


def test_claude_code_uses_its_own_command(commands) -> None:
    assert setup.main(["--client", "claude-code", "--access", "drafts", "--confirm", "--yes"]) == 0
    added = next(command for command in commands.ran if command[0] == "claude")
    assert added[:8] == ["claude", "mcp", "add", "--scope", "user", "--transport", "stdio", "apple-tools"]
    assert added[-3:] == ["--", "/bin/uvx", "apple-tools-mcp"]
    assert "APPLE_MAIL_MCP_CONFIRM_ACTIONS=1" in added
    assert not clients.config_path("claude-code").exists()


def test_a_failed_replace_puts_the_old_claude_entry_back(commands) -> None:
    _write("claude-code", json.dumps({"mcpServers": {"apple-tools": {"command": "old", "args": [], "env": {}}}}))
    commands.failing = ("mcp", "add")
    assert setup.main(["--client", "claude-code", "--access", "read", "--yes"]) == 1
    ran = [command for command in commands.ran if command[0] == "claude"]
    assert [command[2] for command in ran] == ["remove", "add", "add"]
    assert ran[-1][-2:] == ["--", "old"]


@pytest.mark.parametrize("extra", ['startup_timeout_sec = 40', f'env = {{ APPLE_AGENT_MCP_HTTP_TOKEN = "{SECRET}" }}'])
def test_codex_entries_that_would_lose_settings_are_left_alone(commands, capsys, extra) -> None:
    _write("codex", f'[mcp_servers.apple-tools]\ncommand = "uvx"\n{extra}\n')
    assert setup.main(["--client", "codex", "--access", "read", "--yes"]) == 1
    assert not any(command[0] == "codex" for command in commands.ran)
    assert SECRET not in capsys.readouterr().out


# Never loosening by accident


STRICT = {"mcpServers": {"apple-tools": {"command": "uvx", "args": ["apple-tools-mcp"], "env": {"APPLE_MAIL_MCP_SAFETY_PROFILE": "typo", "KEEP": SECRET}}}}


def test_yes_keeps_stricter_settings(capsys) -> None:
    path = _write("cursor", json.dumps(STRICT))
    assert setup.main(["--client", "cursor", "--access", "full", "--yes"]) == 0
    env = json.loads(path.read_text())["mcpServers"]["apple-tools"]["env"]
    assert env["APPLE_MAIL_MCP_SAFETY_PROFILE"] == "safe_readonly"
    assert env["APPLE_REMINDERS_MCP_SAFETY_MODE"] == "safe_manage"
    assert env["APPLE_MESSAGES_MCP_SAFETY_MODE"] == "full_access"
    assert env["KEEP"] == SECRET
    output = capsys.readouterr().out
    assert SECRET not in output and "typo" not in output


@pytest.mark.parametrize("client", ["cursor", "claude-code", "codex"])
def test_setup_keeps_the_tool_list(commands, client) -> None:
    if client == "codex":
        path = _write(client, '[mcp_servers.apple-tools]\ncommand = "uvx"\nargs = ["apple-tools-mcp"]\nenv = { APPLE_AGENT_MCP_TOOL_LIST = "search" }\n')
    else:
        entry = {"command": "uvx", "args": ["apple-tools-mcp"], "env": {"APPLE_AGENT_MCP_TOOL_LIST": "search"}}
        path = _write(client, json.dumps({"mcpServers": {"apple-tools": entry}}))
    assert setup.main(["--client", client, "--access", "read", "--yes"]) == 0
    if client == "cursor":
        assert json.loads(path.read_text())["mcpServers"]["apple-tools"]["env"]["APPLE_AGENT_MCP_TOOL_LIST"] == "search"
    else:
        added = next(command for command in commands.ran if command[1:3] == ["mcp", "add"])
        assert "APPLE_AGENT_MCP_TOOL_LIST=search" in added


@pytest.mark.parametrize(("answer", "mode"), [("", "safe_readonly"), ("y", "full_access")])
def test_loosening_needs_a_typed_yes(answers, answer, mode) -> None:
    path = _write("cursor", json.dumps(STRICT))
    answers("n", answer, "y")
    assert setup.main(["--client", "cursor", "--access", "full"]) == 0
    assert json.loads(path.read_text())["mcpServers"]["apple-tools"]["env"]["APPLE_MAIL_MCP_SAFETY_PROFILE"] == mode


# Running setup


@pytest.fixture(autouse=True)
def no_builds(monkeypatch):
    built: list[str] = []
    real = mac_checks.helpers
    monkeypatch.setattr(mac_checks, "helpers", lambda: {app: (path, lambda app=app: built.append(app)) for app, (path, _) in real().items()})
    return built


@pytest.mark.parametrize("flags", [[], ["--client", "json"], ["--client", "json", "--access", "read"], ["--yes"]])
def test_without_a_terminal_every_answer_must_be_a_flag(flags, no_builds) -> None:
    assert setup.main(flags) == 2
    assert not no_builds


@pytest.mark.parametrize("client", [*clients.CLIENTS, "json"])
def test_dry_run_changes_nothing(client, home, commands, no_builds, capsys) -> None:
    assert setup.main(["--client", client, "--access", "drafts", "--dry-run"]) == 0
    assert not list(home.iterdir())
    assert not no_builds
    assert [command[0] for command in commands.ran] == ["uvx"]
    assert "APPLE_MESSAGES_MCP_SAFETY_MODE" in capsys.readouterr().out


def test_missing_tools_stop_setup_with_the_command_to_run(monkeypatch, home, capsys) -> None:
    monkeypatch.setattr(mac_checks, "command_line_tools", lambda: False)
    assert setup.main(["--client", "cursor", "--access", "read", "--yes"]) == 1
    assert "xcode-select --install" in capsys.readouterr().out
    assert not list(home.iterdir())


def test_a_guided_run_ends_with_a_read_and_a_sentence(answers, commands, no_builds, capsys) -> None:
    _build_all_helpers()
    answers("2", "2", "n", "y", "n", "n")
    assert setup.main([]) == 0
    output = capsys.readouterr().out
    assert "Calendar answered with 3 events for today." in output
    assert output.rstrip().endswith(text.FIRST_PROMPTS["Calendar"])
    assert SECRET not in output
    assert not any("osascript" in command[0] for command in commands.ran), "Mail and Notes were skipped"


def test_other_apps_are_not_controlled_for_a_client_that_would_not_benefit(answers, commands, capsys) -> None:
    _build_all_helpers()
    answers()
    assert setup.main(["--client", "claude-desktop", "--access", "full", "--yes"]) == 0
    assert not any("osascript" in command[0] for command in commands.ran)
    assert text.OTHER_HOST.format(client="Claude Desktop") in capsys.readouterr().out


def test_a_failed_build_says_what_to_do_without_the_compiler_output(monkeypatch, capsys) -> None:
    def fail():
        raise NativeHelperError("HELPER_COMPILE_FAILED", SECRET)

    monkeypatch.setattr(mac_checks, "helpers", lambda: {"Maps": (Path("/nonexistent"), fail)})
    setup._build_helpers()
    output = capsys.readouterr().out
    assert text.UPDATE_TOOLS in output and SECRET not in output


def test_ctrl_c_stops_quietly(answers, monkeypatch) -> None:
    answers()
    monkeypatch.setattr("builtins.input", lambda _prompt: (_ for _ in ()).throw(KeyboardInterrupt))
    assert setup.main([]) == 130


# doctor


def _plant_secrets(monkeypatch) -> None:
    env = {name: f"{SECRET}-{index}" for index, name in enumerate(clients.MODE_VARIABLES.values())}
    env |= {
        "APPLE_CALENDAR_MCP_ALLOWED_CALENDARS": SECRET, "APPLE_AGENT_MCP_TRANSPORT": SECRET, "APPLE_AGENT_MCP_HOST": SECRET,
        "APPLE_AGENT_MCP_PORT": SECRET, "APPLE_AGENT_MCP_HTTP_TOKEN": SECRET, "APPLE_AGENT_MCP_HTTP_AUTH": SECRET, "OPENAI_API_KEY": SECRET,
        "APPLE_AGENT_MCP_TOOL_LIST": SECRET,
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    entry = {"command": SECRET, "args": ["apple-tools-mcp", SECRET], "env": env}
    for client in ("claude-code", "claude-desktop"):
        _write(client, json.dumps({SECRET: SECRET, "mcpServers": {SECRET: entry}}))
    _write("cursor", f'{{"mcpServers": {SECRET}')
    _write("codex", f'[mcp_servers.apple-tools]\nurl = "https://{SECRET}"\n')
    monkeypatch.setattr(mac_checks, "message_history", lambda: "unknown")


@pytest.mark.parametrize("built", [True, False])
@pytest.mark.parametrize("flags", [[], ["--json"]])
def test_doctor_never_prints_a_planted_secret_or_the_home_path(monkeypatch, home, capsys, flags, built) -> None:
    if built:
        _build_all_helpers()
    _plant_secrets(monkeypatch)
    assert doctor.main(flags) == 1
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "Claude Code" in output and "APPLE_AGENT_MCP_HTTP_TOKEN" in output
    assert "planted" not in output and str(home) not in output
    if flags:
        assert json.loads(captured.out)["usable"] is False


@pytest.mark.parametrize(
    ("env", "shown"),
    [
        ({}, "Cursor lists these tools: all."),
        ({"APPLE_AGENT_MCP_TOOL_LIST": "search"}, "Cursor lists these tools: search."),
        ({"APPLE_AGENT_MCP_TOOL_LIST": SECRET}, "Cursor: the tool list setting is not known, so every tool is listed."),
    ],
)
def test_doctor_shows_the_tool_list(capsys, env, shown) -> None:
    _write("cursor", json.dumps({"mcpServers": {"apple-tools": {"command": "uvx", "args": ["apple-tools-mcp"], "env": env}}}))
    doctor.main([])
    output = capsys.readouterr().out
    assert shown in output and SECRET not in output


def test_doctor_only_runs_passive_commands(commands, home) -> None:
    _build_all_helpers()
    files = sorted(home.rglob("*"))
    doctor.main([])
    allowed = {("uvx", "--version"), *((str(path), command) for app, command in mac_checks.STATUS_COMMANDS.items() for path in [mac_checks.helpers()[app][0]])}
    assert {tuple(command) for command in commands.ran} == allowed
    assert sorted(home.rglob("*")) == files


def test_doctor_does_not_build_helpers(commands, no_builds) -> None:
    doctor.main([])
    assert not no_builds
    assert [command[0] for command in commands.ran] == ["uvx"]


def test_automation_is_checked_without_asking(monkeypatch) -> None:
    monkeypatch.undo()
    calls = []

    class Services:
        def AECreateDesc(self, *_):
            return 0

        def AEDisposeDesc(self, *_):
            return 0

        def AEDeterminePermissionToAutomateTarget(self, *arguments):
            calls.append(arguments)
            return -1744

    monkeypatch.setattr(ctypes, "CDLL", lambda *_: Services())
    assert mac_checks.automation("Mail") == "not_asked"
    assert calls[0][-1] == 0


@pytest.mark.parametrize(("status", "code"), [("authorized", 0), ("not_determined", 0), ("denied", 1)])
def test_doctor_exit_code(commands, status, code) -> None:
    _build_all_helpers()
    commands.helper_status = status
    assert doctor.main([]) == code


@pytest.mark.parametrize("held_by_helper", [True, False])
def test_doctor_says_who_holds_a_permission(commands, capsys, held_by_helper) -> None:
    _build_all_helpers()
    commands.held_by_helper = held_by_helper
    doctor.main([])
    expected = text.ACCESS_BY_HELPER.format(app="Contacts") if held_by_helper else text.ACCESS_BY_HOST.format(app="Contacts", host="Terminal")
    assert expected in capsys.readouterr().out


def test_doctor_reports_mismatched_parts(monkeypatch, capsys) -> None:
    monkeypatch.setattr(mac_checks, "package_versions", lambda: {"apple-tools-mcp": "1.4.0", "apple-mcp-mail": "1.3.0", "apple-maps-mcp": "1.4.0"})
    doctor.main([])
    assert "these parts are not: apple-mcp-mail 1.3.0." in capsys.readouterr().out


def test_doctor_checks_the_real_package_list() -> None:
    project = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())["project"]
    siblings = {re.split("[=>]", name)[0] for name in project["dependencies"] if name.startswith("apple-")}
    assert set(mac_checks.package_versions()) == {"apple-tools-mcp", *siblings}


def test_the_printed_command_can_be_pasted() -> None:
    entry = clients.new_entry({"APPLE_X": "a b"})
    assert "APPLE_X=a b" in shlex.split(clients.snippet("codex", entry))
