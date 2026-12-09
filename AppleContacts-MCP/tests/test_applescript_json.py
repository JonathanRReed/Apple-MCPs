import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "src" / "apple_contacts_mcp" / "applescripts"
CONTACT_ID = 'contact-"\\-\t'
CONTACT_NAME = 'Zoë "雪" \\ 👋' + "".join(chr(code) for code in range(1, 32) if code not in (10, 13))

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="AppleScript requires macOS")


def _run_pure_handler(tmp_path, script, expression):
    compiled = tmp_path / f"{script}.scpt"
    result = subprocess.run(
        ["osacompile", "-o", str(compiled), str(SCRIPTS / f"{script}.applescript")],
        capture_output=True, text=True, timeout=45, check=False,
    )
    assert result.returncode == 0, result.stderr

    harness = (
        "on run argv\n"
        "    set subjectScript to load script (POSIX file (item 1 of argv))\n"
        "    set contactId to item 2 of argv\n"
        "    set fullName to (item 3 of argv) & (character id 0)\n"
        f"    return {expression}\n"
        "end run\n"
    )
    result = subprocess.run(
        ["osascript", "-", str(compiled), CONTACT_ID, CONTACT_NAME],
        input=harness, capture_output=True, text=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize(("script", "status"), [("create_contact", "created"), ("update_contact", "updated")])
def test_contact_mutation_json_round_trips_name_and_id(tmp_path, script, status):
    payload = _run_pure_handler(tmp_path, script, "subjectScript's contact_result_json(contactId, fullName)")

    assert payload == {"contact_id": CONTACT_ID, "name": CONTACT_NAME + "\0", status: True}


@pytest.mark.parametrize("deleted", [True, False])
def test_delete_contact_json_round_trips_id(tmp_path, deleted):
    payload = _run_pure_handler(
        tmp_path, "delete_contact", f"subjectScript's contact_result_json(contactId, {str(deleted).lower()})"
    )

    assert payload == {"contact_id": CONTACT_ID, "deleted": deleted}


@pytest.mark.parametrize("script", ["get_contact", "list_contacts", "search_contacts"])
def test_contact_read_json_round_trips_control_characters(tmp_path, script):
    assert _run_pure_handler(tmp_path, script, "subjectScript's json_string(fullName)") == CONTACT_NAME + "\0"


@pytest.mark.parametrize("script", ["get_contact", "list_contacts", "search_contacts", "create_contact", "update_contact"])
def test_line_breaks_still_come_back_as_newlines(tmp_path, script):
    compiled = tmp_path / f"{script}.scpt"
    subprocess.run(["osacompile", "-o", str(compiled), str(SCRIPTS / f"{script}.applescript")], check=True, timeout=45)
    harness = (
        "on run argv\n"
        "    set subjectScript to load script (POSIX file (item 1 of argv))\n"
        "    return subjectScript's json_string(\"1 Main St\" & return & \"Suite 2\" & linefeed & \"Springfield\")\n"
        "end run\n"
    )
    result = subprocess.run(["osascript", "-", str(compiled)], input=harness, capture_output=True, text=True, timeout=15, check=True)

    assert json.loads(result.stdout) == "1 Main St\nSuite 2\nSpringfield"
