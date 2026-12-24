"""The built helper itself. Run build.sh first. Nothing here can show a permission prompt.

It runs under its own ad hoc identity, which has no access on a normal Mac, so the reads
below are refused. On a Mac where it does have access they pass too, and print nothing.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import signal
import subprocess
import time
import tomllib
from pathlib import Path

import pytest

from apple_mcp_common import signed_helper

ROOT = Path(__file__).parents[1]
APP = ROOT / "src/apple_mcp_helper/Apple MCP Helper.app"
PROGRAM = APP / "Contents/MacOS/apple-mcp-helper"
SOURCE = (ROOT / "Helper.swift").read_text()
pytestmark = pytest.mark.skipif(not PROGRAM.is_file(), reason="run build.sh first")

WINDOW = {"start": "2026-01-01", "end": "2026-01-02", "calendar_id": None, "limit": 1}
REMINDERS = {"list_id": None, "include_completed": False, "limit": 1, "search": None, "due_after": None, "due_before": None}
READS = {
    "list-calendar-calendars": [],
    "list-calendar-events": [json.dumps(WINDOW)],
    "get-calendar-event": ["none"],
    "get-calendar-events": ['{"event_ids": ["none"]}'],
    "list-reminder-lists": [],
    "list-reminders": [json.dumps(REMINDERS)],
    "get-reminder": ["none"],
    "list_contacts": ["1", "0"],
    "search_contacts": ["zzzz", "1"],
    "lookup_handles": ['["+15550000000"]'],
    "get_contact": ["none"],
}


@pytest.fixture
def helper():
    with subprocess.Popen([str(PROGRAM)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        yield process
        process.kill()


def ask(process, command, *args, **extra):
    process.stdin.write(json.dumps({"id": 7, "command": command, "args": list(args), **extra}) + "\n")
    process.stdin.flush()
    answer = json.loads(process.stdout.readline())
    assert answer.pop("id") == 7
    return answer


def status() -> dict:
    return json.loads(subprocess.run([str(PROGRAM), "--status"], capture_output=True, check=True, timeout=60).stdout)


def test_the_server_knows_the_same_commands_and_protocol() -> None:
    commands = set(re.findall(r'^    case "([\w-]+)":$', SOURCE.split("// MARK: Commands")[1].split("// MARK: Records")[0], re.M))
    assert commands == {"status", *signed_helper.APPS} == {"status", *READS}
    assert status()["protocol_version"] == signed_helper.PROTOCOL


def test_it_runs_under_its_own_identity() -> None:
    assert status()["own_identity"] is True


@pytest.mark.parametrize("command", READS)
def test_reads_answer_or_are_refused_without_asking(helper, command) -> None:
    before = status()["access"]
    answer = ask(helper, command, *READS[command])
    assert "result" in answer or "error" in answer if before[signed_helper.APPS[command]] == "allowed" else answer == {"refused": "access"}
    assert status()["access"] == before


@pytest.mark.parametrize(
    "command",
    ["create-reminder", "update-calendar-event", "delete_contact", "run_script", "--ask", "request_access", "/bin/ls", "SELECT 1", "", "list_contacts_cached"],
)
def test_anything_else_is_refused(helper, command) -> None:
    assert ask(helper, command, "x") == {"refused": "unknown_command"}
    assert "result" in ask(helper, "status")


def test_bad_arguments_are_refused(helper) -> None:
    for command, args in [
        ("list-calendar-events", []),
        ("list-calendar-events", [json.dumps({**WINDOW, "new_filter": 1})]),
        ("list-calendar-events", [json.dumps({**WINDOW, "limit": "all"})]),
        ("list-reminders", ["[]"]),
        ("get-calendar-events", ['{"event_ids": "one"}']),
    ]:
        assert ask(helper, command, *args) == {"refused": "bad_request"}, args
    helper.stdin.write("not json\n")
    helper.stdin.flush()
    assert json.loads(helper.stdout.readline()) == {"id": 0, "refused": "bad_request"}


def test_it_stops_when_the_server_goes_away(helper) -> None:
    ask(helper, "status")
    helper.stdin.close()
    assert helper.wait(timeout=10) == 0


def test_unknown_options_are_refused() -> None:
    assert subprocess.run([str(PROGRAM), "--ask", "Mail"], capture_output=True, timeout=60).returncode == 64


def test_the_source_can_only_read() -> None:
    for word in ("NSAppleScript", "NSAppleEventDescriptor", "CNSaveRequest", "CNMutableContact", "FileManager", "Process()", "sqlite", "URLSession", ".save(", ".remove("):
        assert word not in SOURCE, word


def test_a_store_is_opened_for_each_read_and_outlives_it() -> None:
    """Reading an event whose store was released crashed the helper, and only live data shows that."""
    top_level = [line for line in SOURCE.splitlines() if re.match(r"(let|var) .*(EKEventStore|CNContactStore)", line)]
    assert not top_level and "static let store" not in SOURCE
    before, opened = SOURCE.split("let store = EKEventStore()")
    assert "EKEventStore()" not in opened and before.count("EKEventStore()") == 1, "only --ask opens another one"
    body = opened.split("\n}\n")[0]
    assert "return try withExtendedLifetime(store)" in body
    assert "guard !store.sources.isEmpty else { startOver() }" in body, "a process with too many open stores reads nothing, without an error"
    assert "autoreleasepool {" in SOURCE.split("work.async")[1]


def test_signature_entitlements_and_versions() -> None:
    shown = subprocess.run(["codesign", "-dv", "--entitlements", ":-", str(APP)], capture_output=True, text=True, check=True, timeout=60)
    assert re.search(r"flags=0x\w+\(.*runtime", shown.stderr)
    granted = plistlib.loads(shown.stdout[shown.stdout.index("<?xml"):].encode())
    assert set(granted) == {"com.apple.security.personal-information.addressbook", "com.apple.security.personal-information.calendars"}
    assert set(subprocess.run(["lipo", "-archs", str(PROGRAM)], capture_output=True, text=True, check=True, timeout=60).stdout.split()) == {"arm64", "x86_64"}
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert plistlib.loads((APP / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"] == version == status()["version"]


def test_code_cannot_be_injected(tmp_path) -> None:
    source = tmp_path / "x.c"
    source.write_text(f'#include <stdio.h>\n__attribute__((constructor)) static void f(void) {{ fclose(fopen("{tmp_path}/ran", "w")); }}\n')
    subprocess.run(["cc", "-dynamiclib", "-arch", "arm64", "-arch", "x86_64", str(source), "-o", str(tmp_path / "x.dylib")], check=True, timeout=120)
    subprocess.run([str(PROGRAM), "--status"], env={**os.environ, "DYLD_INSERT_LIBRARIES": str(tmp_path / "x.dylib")}, capture_output=True, timeout=60, check=False)
    assert not (tmp_path / "ran").exists()


def test_the_bundle_identifier_is_written_once() -> None:
    identifier = plistlib.loads((APP / "Contents/Info.plist").read_bytes())["CFBundleIdentifier"]
    repository = ROOT.parent
    found = subprocess.run(["git", "grep", "-lF", "--untracked", f"{identifier}\""], cwd=repository, capture_output=True, text=True, timeout=60).stdout.split()
    assert found == ["AppleMCPHelper/build.sh"]


def test_it_works_with_the_real_client(monkeypatch) -> None:
    monkeypatch.setenv(signed_helper.SWITCH, "1")
    monkeypatch.setattr(signed_helper, "executable", lambda: PROGRAM)
    client = signed_helper.SignedHelper()
    monkeypatch.setattr(signed_helper, "_helper", client)
    access = status()["access"]
    for app, state in access.items():
        assert ("In use" in signed_helper.health(app)) == (state == "allowed")
    pid = client._process.pid
    os.kill(pid, signal.SIGKILL)
    time.sleep(0.2)
    assert signed_helper.health("Contacts")
    assert client._process.pid != pid
    client._stop()
