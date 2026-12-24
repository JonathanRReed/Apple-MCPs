from apple_notes_mcp import tools
from apple_notes_mcp.config import load_settings
from apple_notes_mcp.models import FolderInfo, NoteCapabilities, NoteDetail


class FakeBridge:
    def list_folders(self, account_name: str | None = None):
        return [
            FolderInfo(
                folder_id="folder-1",
                name="Personal",
                account_id="acc-1",
                account_name=account_name or "iCloud",
                parent_folder_id=None,
                parent_folder_name=None,
                shared=False,
            )
        ]

    def list_notes(self, account_name: str | None = None, folder_id: str | None = None):
        return [
            NoteDetail(
                note_id="note-1",
                title="Dallas trip",
                account_id="acc-1",
                account_name="iCloud",
                folder_id=folder_id or "folder-1",
                folder_name="Personal",
                created_epoch=10,
                modified_epoch=20,
                password_protected=False,
                shared=False,
                tags=["travel"],
                plaintext="Places to visit",
                preview="Places to visit",
                attachment_count=0,
                capabilities=NoteCapabilities(),
                body_html="<div>Places to visit</div>",
                attachments=[],
            )
        ]

    def get_note(self, note_id: str) -> NoteDetail:
        return self.list_notes()[0]

    def create_note(self, *, title: str, folder_id: str, body_html: str | None = None, tags: list[str] | None = None) -> NoteDetail:
        note = self.list_notes(folder_id=folder_id)[0]
        note.title = title
        return note


def test_create_note_returns_structured_note(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_NOTES_MCP_SAFETY_MODE", "full_access")
    load_settings.cache_clear()
    monkeypatch.setattr(tools, "_bridge", lambda: FakeBridge())

    result = tools.notes_create_note(title="Dallas trip", folder_id="folder-1", body_html="<div>Places to visit</div>", tags=["travel"])

    assert result.ok is True
    assert result.note.title == "Dallas trip"


def test_search_notes_rejects_invalid_limit(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_NOTES_MCP_SAFETY_MODE", "full_access")
    load_settings.cache_clear()
    monkeypatch.setattr(tools, "_bridge", lambda: FakeBridge())

    result = tools.notes_search_notes(query="travel", limit=0)

    assert result.ok is False
    assert result.error.error_code == "INVALID_INPUT"


def test_list_folders_accepts_string_limit_and_offset(monkeypatch) -> None:
    monkeypatch.setenv("APPLE_NOTES_MCP_SAFETY_MODE", "full_access")
    load_settings.cache_clear()
    monkeypatch.setattr(tools, "_bridge", lambda: FakeBridge())

    result = tools.notes_list_folders(limit="1", offset="0")

    assert result.ok is True
    assert result.count == 1


def teardown_function() -> None:
    load_settings.cache_clear()


def test_note_text_and_pictures_can_be_left_out(monkeypatch) -> None:
    class LongNote(FakeBridge):
        def list_notes(self, account_name=None, folder_id=None):
            note = super().list_notes(account_name, folder_id)[0]
            note.body_html = '<div>Map <img alt="a" src="data:image/png;base64,AAAA"> and <a href="https://example.com">link</a></div>'
            return [note]

        def search_notes(self, **kwargs):
            return self.list_notes()

    monkeypatch.setattr(tools, "_bridge", LongNote)
    for call in (tools.notes_list_notes, lambda **kwargs: tools.notes_search_notes("visit", **kwargs)):
        assert [call(text_limit=limit).notes[0].plaintext for limit in (None, 6, 0)] == ["Places to visit", "Places", ""]
        assert call(text_limit=0).notes[0].preview == "Places to visit"
    assert "base64,AAAA" in tools.notes_get_note("note-1").note.body_html
    assert tools.notes_get_note("note-1", include_images=False).note.body_html == (
        '<div>Map <img alt="a" src="omitted"> and <a href="https://example.com">link</a></div>'
    )
