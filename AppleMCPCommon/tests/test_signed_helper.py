"""The signed helper's client, against a fake helper that speaks the same protocol."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from apple_mcp_common import signed_helper
from apple_mcp_common.native import NativeHelperError

# Loads its answer once at the start, like a helper that keeps an old cache.
FAKE = '''#!{python}
import json, os, sys, time
from pathlib import Path
folder = Path({folder!r})
with (folder / "starts").open("a") as log:
    print(os.getpid(), file=log)
setup = json.loads((folder / "setup.json").read_text())
if setup.get("dies_at_start"):
    sys.exit(3)
for line in sys.stdin:
    request = json.loads(line)
    answer = {{"id": request["id"]}}
    if request["command"] == "status":
        answer["result"] = {{"protocol_version": setup.get("protocol", 1), "access": setup["access"]}}
    elif setup.get("dies"):
        sys.exit(3)
    elif setup.get("hangs"):
        time.sleep(60)
    elif setup.get("says"):
        answer.update(setup["says"])
    else:
        answer["result"] = {{"value": setup["value"], "command": request["command"], "args": request["args"]}}
    print(json.dumps(answer), flush=True)
'''
ALLOWED = {"Calendar": "allowed", "Reminders": "allowed", "Contacts": "allowed"}


class Fake:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.path = folder / "helper"
        self.path.write_text(FAKE.format(python=sys.executable, folder=str(folder)))
        self.path.chmod(0o755)
        self.set()

    def set(self, **setup: object) -> None:
        (self.folder / "setup.json").write_text(json.dumps({"access": ALLOWED, "value": 1, **setup}))

    @property
    def started(self) -> list[int]:
        log = self.folder / "starts"
        return [int(line) for line in log.read_text().split()] if log.exists() else []


@pytest.fixture
def fake(tmp_path, monkeypatch):
    fake = Fake(tmp_path)
    monkeypatch.setenv(signed_helper.SWITCH, "1")
    monkeypatch.setattr(signed_helper, "executable", lambda: fake.path)
    monkeypatch.setattr(signed_helper, "_helper", signed_helper.SignedHelper())
    yield fake
    signed_helper._helper._stop()


def _gone(pid: int) -> bool:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


def test_one_process_answers_every_read(fake) -> None:
    assert signed_helper.read("get-reminder", "é\n") == {"value": 1, "command": "get-reminder", "args": ["é\n"]}
    threads = [threading.Thread(target=signed_helper.read, args=("list_contacts", "1", "0")) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(fake.started) == 1
    assert signed_helper.answers("Contacts")


@pytest.mark.parametrize("value", [None, "", "0", "off", "maybe"])
def test_off_starts_and_looks_for_nothing(fake, monkeypatch, value) -> None:
    monkeypatch.delenv(signed_helper.SWITCH)
    if value is not None:
        monkeypatch.setenv(signed_helper.SWITCH, value)
    monkeypatch.setattr(signed_helper, "executable", lambda: pytest.fail("looked for the helper"))
    assert signed_helper.read("list_contacts", "1", "0") is None
    assert signed_helper.health("Contacts") is None
    assert not signed_helper.answers("Contacts")
    signed_helper.wrote()
    assert not fake.started


@pytest.mark.parametrize("command", ["create-reminder", "delete_contact", "calendar-access-status", "permission_check", "run_script", "--ask"])
def test_only_reads_are_sent(fake, command) -> None:
    assert signed_helper.read(command, "x") is None
    assert not fake.started


def test_an_answer_that_says_no_is_an_error_and_not_a_fallback(fake) -> None:
    fake.set(says={"error": {"ok": False, "error_code": "REMINDER_NOT_FOUND", "message": "No.", "suggestion": "List."}})
    with pytest.raises(NativeHelperError) as caught:
        signed_helper.read("get-reminder", "x")
    assert (caught.value.error_code, str(caught.value), caught.value.suggestion) == ("REMINDER_NOT_FOUND", "No.", "List.")
    assert signed_helper.answers("Reminders")


@pytest.mark.parametrize("refusal", ["failed", "bad_request", "unknown_command"])
def test_a_refused_read_falls_back_and_the_process_stays(fake, refusal) -> None:
    fake.set(says={"refused": refusal})
    assert signed_helper.read("get-reminder", "x") is None
    assert signed_helper.read("get-reminder", "x") is None
    assert len(fake.started) == 1


def test_a_write_retires_the_old_process(fake) -> None:
    assert signed_helper.read("list-reminders", "{}")["value"] == 1
    fake.set(value=2)
    assert signed_helper.read("list-reminders", "{}")["value"] == 1, "the fake must keep an old cache for this test to mean anything"
    signed_helper.wrote()
    assert signed_helper.read("list-reminders", "{}")["value"] == 2
    assert _gone(fake.started[0])


def test_it_starts_again_after_a_crash(fake) -> None:
    signed_helper.read("get-reminder", "x")
    os.kill(fake.started[0], signal.SIGKILL)
    assert _gone(fake.started[0]) or signed_helper._helper._process.wait() is not None
    assert signed_helper.read("get-reminder", "x")["value"] == 1
    assert len(fake.started) == 2


def test_a_crash_while_answering_falls_back_and_a_second_one_waits(fake, monkeypatch) -> None:
    fake.set(dies=True)
    assert signed_helper.read("get-reminder", "x") is None
    assert signed_helper.read("get-reminder", "x") is None
    assert signed_helper.read("list_contacts", "1", "0") is None
    assert len(fake.started) == 2
    fake.set()
    monkeypatch.setattr(signed_helper, "RETRY_SECONDS", 0)
    signed_helper._helper._paused.clear()
    assert signed_helper.read("get-reminder", "x")["value"] == 1


def test_a_hang_is_killed_and_not_tried_again_at_once(fake) -> None:
    signed_helper.read("get-reminder", "x")
    os.kill(fake.started[0], signal.SIGSTOP)
    before = time.monotonic()
    assert signed_helper.read("get-reminder", "x", timeout=0.3) is None
    assert signed_helper.read("get-reminder", "x") is None
    assert time.monotonic() - before < 5
    assert _gone(fake.started[0])
    assert len(fake.started) == 1
    assert "In use" in signed_helper.health("Reminders")
    assert signed_helper.read("get-reminder", "x")["value"] == 1


def test_a_waiting_read_gives_up_in_its_own_time(fake) -> None:
    fake.set(hangs=True)
    slow = threading.Thread(target=signed_helper.read, args=("list-reminders", "{}"), kwargs={"timeout": 3})
    slow.start()
    while not fake.started:
        time.sleep(0.01)
    before = time.monotonic()
    assert signed_helper.read("lookup_handles", "[]", timeout=0.2) is None
    assert time.monotonic() - before < 2
    slow.join()


@pytest.mark.parametrize(
    ("setup", "words"),
    [
        ({"protocol": 2}, "does not match this server"),
        ({"dies_at_start": True}, "did not start"),
        ({"access": {**ALLOWED, "Reminders": "not_asked"}, "says": {"refused": "access"}}, "setup --signed-helper"),
        ({"access": {**ALLOWED, "Reminders": "denied"}, "says": {"refused": "access"}}, "turned off"),
        ({"access": {**ALLOWED, "Reminders": "limited"}, "says": {"refused": "access"}}, "not read them"),
    ],
)
def test_health_says_why_the_built_in_helper_answers(fake, setup, words) -> None:
    fake.set(**setup)
    assert signed_helper.read("get-reminder", "x") is None
    started = len(fake.started)
    assert signed_helper.read("get-reminder", "x") is None
    assert len(fake.started) == started, "a known problem costs no process"
    sentence = signed_helper.health("Reminders")
    assert words in sentence and "built-in helper answers" in sentence
    fake.set()
    assert "In use" in signed_helper.health("Reminders"), "health looks again"
    assert signed_helper.read("get-reminder", "x")["value"] == 1


def test_no_access_to_one_app_does_not_stop_the_others(fake) -> None:
    fake.set(access={**ALLOWED, "Contacts": "denied"}, says={"refused": "access"})
    assert signed_helper.read("get_contact", "x") is None
    fake.set(access={**ALLOWED, "Contacts": "denied"})
    assert signed_helper.read("get-reminder", "x")["value"] == 1
    assert signed_helper.read("get_contact", "x") is None


def test_missing_package(fake, monkeypatch) -> None:
    monkeypatch.setattr(signed_helper, "executable", lambda: None)
    assert signed_helper.read("get-reminder", "x") is None
    assert "not installed" in signed_helper.health("Reminders")


def test_a_file_that_is_not_a_program(fake) -> None:
    fake.path.chmod(0o644)
    assert signed_helper.read("get-reminder", "x") is None
    assert "did not start" in signed_helper.health("Reminders")


@pytest.mark.parametrize("ending", ["", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"])
def test_the_helper_ends_with_its_server(fake, ending) -> None:
    server = f"""
from pathlib import Path
from apple_mcp_common import signed_helper
signed_helper.executable = lambda: Path({str(fake.path)!r})
assert signed_helper.read("get-reminder", "x")["value"] == 1
{ending}
"""
    path = os.pathsep.join([str(Path(signed_helper.__file__).parents[1]), *filter(None, [os.environ.get("PYTHONPATH")])])
    subprocess.run([sys.executable, "-c", server], check=False, timeout=60, env={**os.environ, "PYTHONPATH": path})
    assert len(fake.started) == 1
    assert _gone(fake.started[0])
