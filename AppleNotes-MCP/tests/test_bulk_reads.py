"""Notes read scripts read properties in bulk, and the bulk path builds the same JSON."""

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[1] / "src" / "apple_notes_mcp" / "applescripts"
on_macos = pytest.mark.skipif(sys.platform != "darwin" or shutil.which("osascript") is None, reason="AppleScript requires macOS")


def _source(script: str) -> str:
    return (SCRIPTS / f"{script}.applescript").read_text()


def _handlers(script: str, *names: str) -> str:
    source = _source(script)
    blocks = []
    for name in names:
        match = re.search(rf"^on {name}\(.*?^end {name}$", source, flags=re.MULTILINE | re.DOTALL)
        assert match, f"{script} has no handler {name}"
        blocks.append(match.group(0))
    return "\n\n".join(blocks)


def _run_probe(tmp_path: Path, run_body: str, handlers: str) -> dict:
    probe = tmp_path / "probe.applescript"
    probe.write_text(f'use framework "Foundation"\nuse scripting additions\n\non run argv\n{run_body}\nend run\n\n{handlers}\n')
    result = subprocess.run([shutil.which("osascript") or "osascript", str(probe)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout, strict=False)


@on_macos
@pytest.mark.parametrize("error_number", [-1728, -1743, -10000])
def test_delete_note_only_suppresses_missing_object(tmp_path, error_number) -> None:
    source = _source("delete_note").replace('tell application "Notes"', "tell current application")
    source = source.replace("delete note id targetNoteId", f'error "Simulated deletion failure" number {error_number}')
    probe = tmp_path / "delete_probe.applescript"
    probe.write_text(source)
    result = subprocess.run(["osascript", str(probe), "note-1"], capture_output=True, text=True, timeout=30)

    if error_number == -1728:
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {"deleted": False, "note_id": "note-1"}
    else:
        assert result.returncode != 0
        assert f"({error_number})" in result.stderr


@on_macos
def test_bulk_note_values_build_the_same_json_as_before(tmp_path) -> None:
    run_body = """
	set createdDate to (current application's NSDate's dateWithTimeIntervalSince1970:1710055800) as date
	set modifiedDate to (current application's NSDate's dateWithTimeIntervalSince1970:4102444800) as date
	set titleText to "Say " & quote & "hi" & quote & " \\\\ there"
	set bodyText to "line 1" & linefeed & "line 2" & return & "#tag"
	set noteA to my note_json_from_values("acc-1", "iCloud", "fld-1", "Notes", "note-1", titleText, bodyText, createdDate, modifiedDate, true, {"att-1", "att-2"})
	set noteB to my note_json_from_values("acc-1", "iCloud", "fld-1", "Notes", "note-2", missing value, "", "not a date", "not a date", false, {})
	return "{" & quote & "items" & quote & ":[" & noteA & "," & noteB & "]}"
"""
    handlers = _handlers(
        "list_notes",
        "note_json_from_values",
        "note_record_json",
        "local_iso_date",
        "safe_text",
        "json_boolean",
        "json_string",
        "replace_text",
    )
    first, second = _run_probe(tmp_path, run_body, handlers)["items"]
    assert list(first) == [
        "note_id",
        "title",
        "account_id",
        "account_name",
        "folder_id",
        "folder_name",
        "created_local",
        "modified_local",
        "shared",
        "attachment_count",
        "plaintext",
    ]
    assert first == {
        "note_id": "note-1",
        "title": 'Say "hi" \\ there',
        "account_id": "acc-1",
        "account_name": "iCloud",
        "folder_id": "fld-1",
        "folder_name": "Notes",
        "created_local": datetime.fromtimestamp(1710055800).isoformat(),
        "modified_local": datetime.fromtimestamp(4102444800).isoformat(),
        "shared": True,
        "attachment_count": 2,
        "plaintext": "line 1\nline 2\n#tag",
    }
    assert second["title"] == "missing value"
    assert (second["created_local"], second["modified_local"], second["shared"], second["attachment_count"]) == ("", "", False, 0)


@on_macos
def test_store_columns_split_into_folders_and_uneven_ones_are_refused(tmp_path) -> None:
    run_body = """
	set d to current date
	set columns to {{{{"n1", "n2"}, {}}, {{"n3"}}}, {{{"A", "B"}, {}}, {{"C"}}}, {{{"a", "b"}, {}}, {{"c"}}}, {{{d, d}, {}}, {{d}}}, {{{d, d}, {}}, {{d}}}, {{{true, false}, {}}, {{false}}}, {{{{"x"}, {}}, {}}, {{{}}}}}
	set found to {}
	repeat with place in {{1, 1}, {1, 2}, {2, 1}}
		set found to found & my note_records("acc", "iCloud", "fld", "Notes", my pick(my pick(columns, item 1 of place), item 2 of place))
	end repeat
	set item 2 of columns to {{{"A"}, {}}, {{"C"}}}
	set uneven to my note_records("acc", "iCloud", "fld", "Notes", my pick(my pick(columns, 1), 1)) is missing value
	set absent to my pick(columns, 3) is missing value and my pick(missing value, 1) is missing value
	return "{" & quote & "items" & quote & ":[" & my join_list(found, ",") & "], " & quote & "refused" & quote & ":" & my json_boolean(uneven and absent) & "}"
"""
    handlers = _handlers(
        "list_notes",
        "pick",
        "note_records",
        "note_json_from_values",
        "note_record_json",
        "local_iso_date",
        "safe_text",
        "json_boolean",
        "json_string",
        "replace_text",
        "join_list",
    )
    result = _run_probe(tmp_path, run_body, handlers)
    assert [(note["note_id"], note["title"], note["plaintext"], note["shared"], note["attachment_count"]) for note in result["items"]] == [
        ("n1", "A", "a", True, 1),
        ("n2", "B", "b", False, 0),
        ("n3", "C", "c", False, 0),
    ]
    assert result["refused"] is True


@on_macos
def test_notes_of_several_folders_and_accounts_arrive_in_order(tmp_path) -> None:
    source = (SCRIPTS / "list_notes.applescript").read_text()
    loop = source[source.index("\trepeat with a from 1 to count of accountIds") : source.index("end run")]
    # The first folder of account 2 lost a title, so it is read on its own.
    single_read = 'tell application "Notes" to set fld to folder id (item f of item a of folderIds) of account id (item a of accountIds)'
    assert loop.count(single_read) == 1
    run_body = """
	set d to current date
	set {accountFilter, folderFilter, jsonItems} to {"", "", {}}
	set {accountIds, accountNames} to {{"acc-1", "acc-2"}, {"Same", "Same"}}
	set folderIds to {{"empty", "two", "none"}, {"uneven", "one"}}
	set folderNames to folderIds
	set storeColumns to {{{{}, {"n1", "n2"}, {}}, {{"n3"}, {"n4"}}}, {{{}, {"A", "B"}, {}}, {{}, {"D"}}}, {{{}, {"a", "b"}, {}}, {{"c"}, {"d"}}}, {{{}, {d, d}, {}}, {{d}, {d}}}, {{{}, {d, d}, {}}, {{d}, {d}}}, {{{}, {true, false}, {}}, {{false}, {false}}}, {{{}, {{}, {}}, {}}, {{{}}, {{}}}}}
""" + loop.replace(single_read, 'set fld to "alone"')
    handlers = _handlers(
        "list_notes", "pick", "note_records", "note_json_from_values", "note_record_json", "local_iso_date",
        "safe_text", "json_boolean", "json_string", "replace_text", "join_list",
    ) + """
on folder_notes_json(accountId, accountName, folderId, folderName, fld)
	return {my note_record_json(accountId, accountName, folderId, folderName, "n3 " & fld, "", "", "", "", false, 0)}
end folder_notes_json
"""
    items = _run_probe(tmp_path, run_body, handlers)["items"]
    assert [(note["note_id"], note["account_id"], note["folder_id"]) for note in items] == [
        ("n1", "acc-1", "two"), ("n2", "acc-1", "two"), ("n3 alone", "acc-2", "uneven"), ("n4", "acc-2", "one"),
    ]


@on_macos
def test_the_time_for_a_folder_grows_with_its_notes_and_not_with_their_square(tmp_path) -> None:
    run_body = """
	set laps to {}
	repeat with noteCount in {400, 3200}
		set {ids, noteDates, flags, attachments} to {{}, {}, {}, {}}
		set d to current date
		repeat with i from 1 to noteCount
			set end of ids to "note " & i
			set end of noteDates to d
			set end of flags to false
			set end of attachments to {}
		end repeat
		set startTime to current application's NSProcessInfo's processInfo()'s systemUptime()
		set madeCount to count of my note_records("acc", "iCloud", "fld", "Notes", {ids, ids, ids, noteDates, noteDates, flags, attachments})
		set end of laps to ((current application's NSProcessInfo's processInfo()'s systemUptime()) - startTime) * 1000000 div 1
		if madeCount is not (contents of noteCount) then error "notes are missing"
	end repeat
	return "{" & quote & "items" & quote & ":[" & my join_list(laps, ",") & "]}"
"""
    handlers = _handlers(
        "list_notes", "note_records", "note_json_from_values", "note_record_json", "local_iso_date",
        "safe_text", "json_boolean", "json_string", "replace_text", "join_list",
    )
    small, large = _run_probe(tmp_path, run_body, handlers)["items"]
    # Eight times the notes. The square would be 64 times the work.
    assert large < 25 * small


@on_macos
def test_bulk_folder_values_build_the_same_json_as_before(tmp_path) -> None:
    run_body = """
	set item1 to my folder_json_from_values("acc-1", "iCloud", "fld-1", "Work " & quote & "A" & quote, true, false, "acc-1", "iCloud")
	set item2 to my folder_json_from_values("acc-1", "iCloud", "fld-2", "Child", false, true, "fld-1", "Work")
	return "{" & quote & "items" & quote & ":[" & item1 & "," & item2 & "]}"
"""
    handlers = _handlers(
        "list_folders",
        "folder_json_from_values",
        "folder_record_json",
        "safe_text",
        "nullable_json_string",
        "json_boolean",
        "json_string",
        "replace_text",
    )
    item, child = _run_probe(tmp_path, run_body, handlers)["items"]
    assert (child["parent_folder_id"], child["parent_folder_name"]) == ("fld-1", "Work")
    assert item == {
        "folder_id": "fld-1",
        "name": 'Work "A"',
        "account_id": "acc-1",
        "account_name": "iCloud",
        "parent_folder_id": None,
        "parent_folder_name": None,
        "shared": True,
    }


def test_list_folders_compares_parent_class_inside_notes_context() -> None:
    # `class of container ... is folder` evaluated outside `tell application "Notes"`
    # never matched, so parent_folder_id was always null and the subfolder
    # allowlist check in notes_delete_folder never fired.
    script = (SCRIPTS / "list_folders.applescript").read_text()
    bulk = script[script.index('tell application "Notes"', script.index("on account_folders_json")) :]
    bulk = bulk[: bulk.index("end tell")]
    assert "is folder" in bulk
    assert "parentIsFolderFlags" in bulk
    fallback = script[script.index("on folder_json(") :]
    fallback = fallback[: fallback.index("end folder_json")]
    assert 'tell application "Notes"' in fallback and "is folder" in fallback


def _get_note_probe(fields: str, attachment_names: str) -> tuple[str, str]:
    names = ("note_json", "local_iso_date", "safe_text", "json_boolean", "json_string", "replace_text", "join_list")
    handlers = _handlers("get_note", *names).replace('tell application "Notes"', "tell current application")
    # `attachment` is a word only Notes knows, so the probe supplies the names itself.
    handlers = handlers.replace("name of every attachment of noteRef", attachment_names)
    return f'return my note_json("acc-1", "iCloud", "fld-1", "Notes", {{id:"note-1", name:"Title", {fields}}}, true)', handlers


@on_macos
@pytest.mark.parametrize(
    ("names", "attachments"),
    [("{}", []), ('{"a \\"b\\".pdf", missing value}', [{"name": 'a "b".pdf'}, {"name": "missing value"}]), ("item 1 of {}", None)],
)
def test_get_note_gives_attachment_names_or_null_when_they_could_not_be_read(tmp_path, names, attachments) -> None:
    assert _run_probe(tmp_path, *_get_note_probe('body:"", plaintext:""', names))["attachments"] == attachments


@on_macos
@pytest.mark.parametrize(
    ("fields", "body_html", "plaintext", "failed"),
    [
        ('body:"<div>Kept</div>", plaintext:"Kept"', "<div>Kept</div>", "Kept", False),
        ('body:"", plaintext:""', "", "", False),
        ('plaintext:"Kept"', "", "Kept", True),
        ("shared:false", "", "", True),
        ('body:missing value, plaintext:"Kept"', "", "Kept", True),
    ],
)
def test_get_note_says_when_the_body_could_not_be_read(tmp_path, fields, body_html, plaintext, failed) -> None:
    note = _run_probe(tmp_path, *_get_note_probe(fields, "{}"))

    assert (note["body_html"], note["plaintext"], note["body_read_failed"]) == (body_html, plaintext, failed)


def test_note_scripts_avoid_calls_that_dominate_their_run_time() -> None:
    # The first Objective-C call cost about 360 ms of CPU per script, and `ASCII character` about 50 us per string.
    for script in SCRIPTS.glob("*.applescript"):
        source = script.read_text()
        assert "current application" not in source and "ASCII character" not in source, script.name
