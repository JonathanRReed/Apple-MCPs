import subprocess
from pathlib import Path

import pytest

from apple_notes_mcp import tools
from apple_notes_mcp.models import NoteDetail
from apple_notes_mcp.notes_bridge import AppleNotesBridge, NotesBridgeError


@pytest.mark.parametrize("stderr", [
    "list_accounts.applescript: execution error: Not authorized to send Apple events to Notes. (-1743)",
    "list_accounts.applescript: execution error: NotesにApple Eventsを送信する権限がありません。 (-1743)",
])
def test_notes_automation_denial_names_the_settings_switch(monkeypatch, tmp_path, stderr):
    (tmp_path / "list_accounts.applescript").touch()
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 1, "", stderr))
    with pytest.raises(NotesBridgeError) as failure:
        AppleNotesBridge(tmp_path).list_accounts()

    assert failure.value.error_code == "PERMISSION_DENIED"
    assert "System Settings > Privacy & Security > Automation > " in failure.value.suggestion
    assert " > Notes." in failure.value.suggestion


def test_notes_does_not_mistake_an_unrelated_automation_error_for_denial(tmp_path):
    failure = AppleNotesBridge(tmp_path)._map_script_error("Notes automation returned malformed data")

    assert failure.error_code == "APPLESCRIPT_EXECUTION_FAILED"


def _note_payload(note_id: str, title: str, created_epoch: int = 0) -> dict[str, object]:
    return {
        "note_id": note_id,
        "title": title,
        "account_id": "acc-1",
        "account_name": "iCloud",
        "folder_id": "folder-1",
        "folder_name": "Personal",
        "created_epoch": created_epoch,
        "modified_epoch": created_epoch,
        "password_protected": False,
        "shared": False,
        "attachment_count": 0,
        "plaintext": "",
        "body_html": "",
        "attachments": [],
    }


@pytest.mark.parametrize("denied", [True, False])
def test_notes_delete_reports_script_result(monkeypatch, tmp_path, denied) -> None:
    (tmp_path / "delete_note.applescript").touch()
    bridge = AppleNotesBridge(tmp_path)

    def run(command, **kwargs):
        assert command == ["osascript", str(tmp_path / "delete_note.applescript"), "note-1"]
        if denied:
            return subprocess.CompletedProcess(command, 1, "", "Not authorized to send Apple events to Notes. (-1743)")
        return subprocess.CompletedProcess(command, 0, '{"deleted":false,"note_id":"note-1"}', "")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(bridge, "get_note", lambda note_id: NoteDetail.model_validate(_note_payload(note_id, "Title")))
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    if denied:
        with pytest.raises(NotesBridgeError) as failure:
            bridge.delete_note("note-1")
        assert failure.value.error_code == "PERMISSION_DENIED"
        result = tools.notes_delete_note("note-1")
        assert result.ok is False
        assert result.error.error_code == "PERMISSION_DENIED"
    else:
        assert bridge.delete_note("note-1") is False
        result = tools.notes_delete_note("note-1")
        assert result.ok is True
        assert result.deleted is False


def _folder(folder_id: str = "folder-1") -> dict[str, object]:
    return {
        "folder_id": folder_id,
        "name": "Personal",
        "account_id": "acc-1",
        "account_name": "iCloud",
        "parent_folder_id": None,
        "parent_folder_name": None,
        "shared": False,
    }


def test_search_notes_derives_tags(monkeypatch) -> None:
    bridge = AppleNotesBridge(Path("/tmp/scripts"))
    answers = {
        "list_notes.applescript": {"items": [_note_payload("note-1", "Dallas trip") | {"plaintext": "Places to visit #travel #ideas"}]},
        "list_folders.applescript": {"items": [_folder()]},
    }
    monkeypatch.setattr(bridge, "_run_script", lambda script_name, *args: answers[script_name])

    notes = bridge.search_notes("travel")

    assert len(notes) == 1
    assert notes[0].tags == ["travel", "ideas"]


def test_get_note_raises_when_missing(monkeypatch) -> None:
    bridge = AppleNotesBridge(Path("/tmp/scripts"))
    monkeypatch.setattr(bridge, "_run_script", lambda script_name, *args: {"get_note.applescript": {"found": False}}[script_name])

    with pytest.raises(NotesBridgeError) as failure:
        bridge.get_note("note-1")

    assert failure.value.error_code == "NOTE_NOT_FOUND"


def test_get_note_uses_cached_body_when_notes_returns_empty(monkeypatch) -> None:
    bridge = AppleNotesBridge(Path("/tmp/scripts"))
    bridge._body_html_cache["note-1"] = "<div>Dallas trip</div><div><br></div><div>Places to visit</div>"
    bridge._folder_by_id = lambda folder_id: None  # type: ignore[method-assign]
    monkeypatch.setattr(bridge, "list_attachments", lambda note_id: [])

    monkeypatch.setattr(bridge, "_run_script", lambda *args: {"found": True, "note": _note_payload("note-1", "Dallas trip")})

    detail = bridge.get_note("note-1")

    assert detail.body_html == "<div>Dallas trip</div><div><br></div><div>Places to visit</div>"


def test_tags_keep_letters_outside_a_to_z() -> None:
    text = "Plan #Einkäufe #niño,#工作 #काम #عمل #a-b_1 #Einkäufe x#no # #!"
    assert AppleNotesBridge(Path("/tmp/scripts"))._derive_tags(text) == ["Einkäufe", "niño", "工作", "काम", "عمل", "a-b_1"]


def test_create_note_uses_update_path_when_body_or_tags_present(monkeypatch) -> None:
    bridge = AppleNotesBridge(Path("/tmp/scripts"))

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        if script_name == "create_note.applescript":
            assert args[2] == ""
            assert args[3] == ""
            return {"note": _note_payload("note-1", "Draft title")}
        if script_name == "list_folders.applescript":
            return {"items": [_folder()]}
        raise AssertionError(f"Unexpected script: {script_name}")

    def fake_update_note(note_id: str, **kwargs):
        assert note_id == "note-1"
        assert kwargs["title"] == "Dallas trip"
        assert kwargs["body_html"] == "<div>Dallas trip</div><div><br></div><div>Places to visit</div>"
        assert kwargs["tags"] == ["travel"]
        return bridge._normalize_detail(_note_payload("note-1", "Dallas trip") | {"body_html": "<div>Places to visit</div>"})

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    monkeypatch.setattr(bridge, "update_note", fake_update_note)

    detail = bridge.create_note(
        title="Dallas trip",
        folder_id="folder-1",
        body_html="<div>Places to visit</div>",
        tags=["travel"],
    )

    assert detail.title == "Dallas trip"
    assert detail.body_html == "<div>Places to visit</div>"


def test_run_script_times_out_with_structured_error(monkeypatch, tmp_path) -> None:
    (tmp_path / "list_accounts.applescript").write_text("on run argv\nend run\n")
    bridge = AppleNotesBridge(tmp_path, script_timeout_seconds=5)

    def fake_run(*args, **kwargs):
        assert kwargs["timeout"] == 5
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=5)

    monkeypatch.setattr("apple_notes_mcp.notes_bridge.subprocess.run", fake_run)

    try:
        bridge._run_script("list_accounts.applescript")
    except NotesBridgeError as exc:
        assert exc.error_code == "APPLESCRIPT_TIMEOUT"
    else:
        raise AssertionError("Expected NotesBridgeError")


def test_create_note_raises_status_unknown_when_recovery_finds_nothing(monkeypatch) -> None:
    bridge = AppleNotesBridge(Path("/tmp/scripts"))
    bridge._folder_by_id = lambda folder_id: None  # type: ignore[method-assign]

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        if script_name == "create_note.applescript":
            raise NotesBridgeError("APPLESCRIPT_TIMEOUT", "timed out")
        if script_name == "list_notes.applescript":
            return {"items": []}
        raise AssertionError(f"Unexpected script: {script_name}")

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    try:
        bridge.create_note(title="Disposable title", folder_id="folder-1")
    except NotesBridgeError as exc:
        assert exc.error_code == "NOTE_CREATE_STATUS_UNKNOWN"
        assert "Do not retry blindly" in (exc.suggestion or "")
    else:
        raise AssertionError("Expected NotesBridgeError")


def test_create_note_reports_note_id_when_post_create_update_fails(monkeypatch) -> None:
    bridge = AppleNotesBridge(Path("/tmp/scripts"))
    bridge._folder_by_id = lambda folder_id: None  # type: ignore[method-assign]

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        assert script_name == "create_note.applescript"
        return {"note": _note_payload("note-1", "Dallas trip")}

    def fake_update_note(note_id: str, **kwargs):
        raise NotesBridgeError("APPLESCRIPT_TIMEOUT", "timed out")

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    monkeypatch.setattr(bridge, "update_note", fake_update_note)
    monkeypatch.setattr("apple_notes_mcp.notes_bridge.time.sleep", lambda _seconds: None)

    try:
        bridge.create_note(title="Dallas trip", folder_id="folder-1", body_html="<div>Places to visit</div>")
    except NotesBridgeError as exc:
        assert "note-1" in exc.message
        assert "note-1" in (exc.suggestion or "")
    else:
        raise AssertionError("Expected NotesBridgeError")


def test_update_note_sets_title_after_body_update() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    source = (repo_root / "src" / "apple_notes_mcp" / "applescripts" / "update_note.applescript").read_text()

    assert source.index("set body of noteRef to my compose_note_body(noteBody, tagsCsv)") < source.index('if titleText is not "" then set name of noteRef to titleText')


def test_create_folder_script_scopes_parent_lookup_to_target_account() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    source = (repo_root / "src" / "apple_notes_mcp" / "applescripts" / "create_folder.applescript").read_text()

    assert "repeat with fld in folders of targetAccount" in source
    assert "folder id parentFolderId" not in source


def _bridge_with_note(monkeypatch, **fields) -> tuple[AppleNotesBridge, list[tuple[str, ...]]]:
    bridge = AppleNotesBridge(Path("/tmp/scripts"))
    writes: list[tuple[str, ...]] = []

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        if script_name == "get_note.applescript":
            return {"found": True, "note": _note_payload("note-1", "Packing list") | fields}
        if script_name == "list_attachments.applescript":
            return {"items": []}
        assert script_name == "update_note.applescript"
        writes.append(args)
        return {"note": _note_payload("note-1", "Packing list") | {"body_html": args[2]}}

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    monkeypatch.setattr(bridge, "_folder_by_id", lambda folder_id: None)
    return bridge, writes


UNREAD_BODIES = [
    {"body_read_failed": True},
    {"body_read_failed": True, "plaintext": "Packing list\nsocks"},
    {"body_read_failed": False, "plaintext": "Packing list\nsocks"},
]


@pytest.mark.parametrize("fields", UNREAD_BODIES)
@pytest.mark.parametrize("cached", [None, "<div>Older text</div>"])
@pytest.mark.parametrize(
    "change",
    [
        lambda bridge: bridge.append_to_note("note-1", "<div>new</div>"),
        lambda bridge: bridge.update_note("note-1", title="Renamed"),
        lambda bridge: bridge.update_note("note-1", tags=["travel"]),
    ],
    ids=["append", "rename", "tag"],
)
def test_changes_that_keep_the_body_refuse_when_it_could_not_be_read(monkeypatch, fields, cached, change) -> None:
    bridge, writes = _bridge_with_note(monkeypatch, **fields)
    if cached:
        bridge._body_html_cache["note-1"] = cached

    with pytest.raises(NotesBridgeError) as failure:
        change(bridge)

    assert failure.value.error_code == "NOTE_BODY_UNREADABLE"
    assert writes == []


def test_append_still_works_on_a_readable_or_empty_note(monkeypatch) -> None:
    bridge, writes = _bridge_with_note(monkeypatch, body_html="<div>Packing list</div><div>socks</div>", plaintext="Packing list\nsocks", body_read_failed=False)
    bridge.append_to_note("note-1", "<div>new</div>")
    assert writes[0][2] == "<div>Packing list</div><div>socks</div><div>new</div>"

    bridge, writes = _bridge_with_note(monkeypatch, body_read_failed=False)
    bridge.append_to_note("note-1", "<div>new</div>")
    assert writes[0][2] == "<div>Packing list</div><div><br></div><div>new</div>"


def test_get_note_reports_an_unread_body(monkeypatch) -> None:
    bridge, _ = _bridge_with_note(monkeypatch, body_read_failed=True)
    assert bridge.get_note("note-1").body_read_failed is True
    bridge, _ = _bridge_with_note(monkeypatch, body_read_failed=False)
    assert bridge.get_note("note-1").body_read_failed is False


@pytest.mark.parametrize(("in_note", "launches"), [([{"name": "scan.pdf"}], 1), (None, 2)])
def test_a_note_with_attachments_is_not_rewritten_however_they_were_read(monkeypatch, in_note, launches) -> None:
    bridge = AppleNotesBridge(Path("/tmp/scripts"))
    scripts: list[str] = []

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        scripts.append(script_name)
        if script_name == "get_note.applescript":
            return {"found": True, "note": _note_payload("note-1", "Packing list") | {"body_html": "<div>x</div>", "attachments": in_note}}
        return {"items": [{"name": "scan.pdf"}]}

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    assert bridge.get_note("note-1").attachment_count == 1
    assert len(scripts) == launches
    with pytest.raises(NotesBridgeError) as refused:
        bridge.update_note("note-1", title="Renamed")
    assert refused.value.error_code == "NOTE_HAS_ATTACHMENTS"
    assert "update_note.applescript" not in scripts


def test_append_stops_when_the_note_was_edited_in_between(monkeypatch) -> None:
    bridge = AppleNotesBridge(Path("/tmp/scripts"))
    bodies = iter(["<div>Packing list</div><div>socks</div>", "<div>Packing list</div><div>socks</div><div>typed just now</div>"])
    writes: list[str] = []

    def fake_run_script(script_name: str, *args: str) -> dict[str, object]:
        if script_name == "update_note.applescript":
            writes.append(script_name)
        return {"found": True, "note": _note_payload("note-1", "Packing list") | {"body_html": next(bodies), "attachments": []}}

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)
    with pytest.raises(NotesBridgeError) as error:
        bridge.append_to_note("note-1", "<div>new</div>")

    assert error.value.error_code == "NOTE_CHANGED"
    assert writes == []


def test_a_title_with_an_ampersand_is_not_added_again(monkeypatch) -> None:
    body = "<div>AT&amp;T bill</div><div>socks</div>"
    bridge, writes = _bridge_with_note(monkeypatch, title="AT&T bill", body_html=body, plaintext="AT&T bill\nsocks", body_read_failed=False)

    bridge.append_to_note("note-1", "<div>new</div>")

    assert writes[0][2] == body + "<div>new</div>"


def test_update_script_climbs_nested_folders_to_the_account() -> None:
    source = (Path(__file__).resolve().parents[1] / "src/apple_notes_mcp/applescripts/update_note.applescript").read_text()

    assert "repeat while class of holder is folder" in source
    assert source.count("my owning_account(") == 2
