import json
from pathlib import Path

import pytest

from apple_notes_mcp import tools
from apple_notes_mcp.config import load_settings
from apple_notes_mcp.models import AccountInfo, AttachmentInfo, FolderInfo, NoteDetail
from apple_notes_mcp.notes_bridge import AppleNotesBridge, NotesBridgeError
from apple_notes_mcp.permissions import SafetyError, ensure_action_allowed


def note(folder, account='iCloud', **extra):
    return NoteDetail(
        note_id=folder,
        title='Title',
        account_id=account.lower(),
        account_name=account,
        folder_id=folder,
        folder_name=folder,
        body_html='<div>Title</div>',
        **extra,
    )


class Bridge:
    def __init__(self):
        self.writes = []
        self.reads = []

    def list_accounts(self):
        return [
            AccountInfo(account_id='icloud', name='iCloud'),
            AccountInfo(account_id='gmail', name='Gmail'),
        ]

    def list_folders(self, **kwargs):
        return [
            FolderInfo(folder_id='Work', name='Work', account_id='icloud', account_name='iCloud'),
            FolderInfo(folder_id='Private', name='Private', account_id='icloud', account_name='iCloud'),
            FolderInfo(folder_id='gmail-work', name='Work', account_id='gmail', account_name='Gmail'),
        ]

    def list_notes(self, **kwargs):
        self.reads.append(('list_notes', kwargs))
        return [note('Private'), note('Work'), note('Work', account='Gmail')]

    def search_notes(self, **kwargs):
        self.reads.append(('search_notes', kwargs))
        return self.list_notes() if kwargs.get('limit') is None else self.list_notes()[:kwargs['limit']]

    def get_note(self, note_id):
        if note_id == 'gmail-work':
            return note('Work', account='Gmail')
        return note(note_id)

    def create_note(self, *args, **kwargs):
        self.writes.append(('create_note', args, kwargs))
        return note('Work')

    def update_note(self, *args, **kwargs):
        self.writes.append(('update_note', args, kwargs))
        return note('Work')

    def append_to_note(self, *args, **kwargs):
        self.writes.append(('append_to_note', args, kwargs))
        return note('Work')

    def move_note(self, *args, **kwargs):
        self.writes.append(('move_note', args, kwargs))
        return note('Work')

    def create_folder(self, *args, **kwargs):
        self.writes.append(('create_folder', args, kwargs))
        return FolderInfo(
            folder_id='new-folder',
            name=kwargs['folder_name'],
            account_id=kwargs['account_name'].lower(),
            account_name=kwargs['account_name'],
            parent_folder_id=kwargs.get('parent_folder_id'),
        )

    def rename_folder(self, folder_id, folder_name):
        self.writes.append(('rename_folder', (folder_id, folder_name), {}))
        return FolderInfo(folder_id=folder_id, name=folder_name, account_id='icloud', account_name='iCloud')

    def delete_folder(self, folder_id):
        self.writes.append(('delete_folder', (folder_id,), {}))
        return True


@pytest.fixture
def scoped(monkeypatch):
    monkeypatch.setenv('APPLE_NOTES_MCP_SAFETY_MODE', 'full_access')
    monkeypatch.setenv('APPLE_NOTES_MCP_ALLOWED_FOLDERS', 'Work')
    monkeypatch.setenv('APPLE_NOTES_MCP_ALLOWED_ACCOUNTS', 'iCloud')
    load_settings.cache_clear()
    bridge = Bridge()
    monkeypatch.setattr(tools, '_bridge', lambda: bridge)
    yield bridge
    load_settings.cache_clear()


def test_resource_and_unscoped_tool_reads_obey_scope(scoped, monkeypatch):
    authorized_actions = []
    real_ensure = tools.ensure_action_allowed

    def spy_ensure(action, *args, **kwargs):
        authorized_actions.append(action)
        return real_ensure(action, *args, **kwargs)

    monkeypatch.setattr(tools, 'ensure_action_allowed', spy_ensure)

    assert [a.name for a in tools.notes_list_accounts().accounts] == ['iCloud']
    assert [(n.account_name, n.folder_name) for n in tools.notes_list_notes(limit=1).notes] == [('iCloud', 'Work')]
    assert [(n.account_name, n.folder_name) for n in tools.notes_search_notes('Title', limit=1).notes] == [('iCloud', 'Work')]
    assert [(n['account_name'], n['folder_name']) for n in json.loads(tools.notes_recent_resource())['notes']] == [('iCloud', 'Work')]
    assert [(f['account_name'], f['name']) for f in json.loads(tools.notes_folders_resource())['folders']] == [('iCloud', 'Work')]
    assert [(f.account_name, f.name) for f in tools.notes_list_folders().folders] == [('iCloud', 'Work')]
    assert json.loads(tools.notes_note_resource('Work'))['folder_name'] == 'Work'
    assert {'notes_list_folders', 'notes_list_notes', 'notes_get_note'} <= set(authorized_actions)
    with pytest.raises(tools.SafetyError, match='allowed folder'):
        tools.notes_note_resource('Private')
    with pytest.raises(tools.SafetyError, match='allowed account'):
        tools.notes_note_resource('gmail-work')


def test_list_and_search_block_cross_account_folder_filter(scoped):
    listed = tools.notes_list_notes(account_name='iCloud', folder_id='gmail-work')
    searched = tools.notes_search_notes('Title', account_name='iCloud', folder_id='gmail-work')
    assert listed.ok is False and listed.error.error_code == 'ACCOUNT_BLOCKED'
    assert searched.ok is False and searched.error.error_code == 'ACCOUNT_BLOCKED'
    assert scoped.reads == []


@pytest.mark.parametrize('action', ['notes_get_note', 'notes_delete_note'])
def test_folder_allowlist_refuses_missing_metadata(scoped, action):
    with pytest.raises(SafetyError) as failure:
        ensure_action_allowed(action, 'iCloud', None)

    assert failure.value.error_code == 'FOLDER_BLOCKED'


@pytest.mark.parametrize(
    'action',
    ['notes_get_note', 'notes_list_attachments', 'notes_list_notes', 'notes_delete_note', 'notes_update_note', 'notes_create_folder'],
)
def test_account_allowlist_refuses_missing_metadata(scoped, action):
    with pytest.raises(SafetyError) as failure:
        ensure_action_allowed(action, None, 'Work')

    assert failure.value.error_code == 'ACCOUNT_BLOCKED'


def test_account_allowlist_allows_explicit_post_filtered_read(scoped):
    ensure_action_allowed('notes_list_accounts', None, None, filter_accounts=True, filter_folders=True)
    with pytest.raises(SafetyError) as failure:
        ensure_action_allowed('notes_delete_note', None, 'Work', filter_accounts=True)
    assert failure.value.error_code == 'ACCOUNT_BLOCKED'


@pytest.mark.parametrize('operation', [tools.notes_update_note, tools.notes_move_note])
@pytest.mark.parametrize('source,destination', [('Private', 'Work'), ('Work', 'Private')])
def test_move_checks_source_and_destination(scoped, operation, source, destination):
    result = operation(source, folder_id=destination)
    assert result.error.error_code == 'FOLDER_BLOCKED'
    assert scoped.writes == []


def test_create_folder_rejects_parent_from_another_account(scoped, monkeypatch):
    blocked = tools.notes_create_folder('Work', 'iCloud', parent_folder_id='gmail-work')
    assert blocked.ok is False and blocked.error.error_code == 'ACCOUNT_BLOCKED'
    assert scoped.writes == []

    monkeypatch.setenv('APPLE_NOTES_MCP_ALLOWED_ACCOUNTS', 'iCloud,Gmail')
    load_settings.cache_clear()
    mismatched = tools.notes_create_folder('Work', 'iCloud', parent_folder_id='gmail-work')
    assert mismatched.ok is False and mismatched.error.error_code == 'INVALID_INPUT'
    assert scoped.writes == []

    allowed = tools.notes_create_folder('Work', 'iCloud', parent_folder_id='Work')
    assert allowed.ok is True
    assert allowed.folder.account_name == 'iCloud'
    assert allowed.folder.parent_folder_id == 'Work'


@pytest.mark.parametrize(
    ('method_name', 'call'),
    [
        ('create_note', lambda: tools.notes_create_note('T', 'Work')),
        ('update_note', lambda: tools.notes_update_note('Work', title='New')),
        ('append_to_note', lambda: tools.notes_append_to_note('Work', body_text='more')),
        ('move_note', lambda: tools.notes_move_note('Work', 'Work')),
    ],
)
def test_note_mutations_verify_returned_ownership(scoped, monkeypatch, method_name, call):
    monkeypatch.setattr(scoped, method_name, lambda *args, **kwargs: note('Private'))
    result = call()
    assert result.ok is False and result.error.error_code == 'FOLDER_BLOCKED'


def test_folder_mutations_verify_returned_ownership(scoped, monkeypatch):
    monkeypatch.setattr(
        scoped,
        'create_folder',
        lambda **kwargs: FolderInfo(folder_id='f', name='Work', account_id='gmail', account_name='Gmail'),
    )
    created = tools.notes_create_folder('Work', 'iCloud')
    assert created.ok is False and created.error.error_code == 'ACCOUNT_BLOCKED'
    assert "created" in created.error.message.lower()
    assert "Gmail" not in created.error.message
    assert "retry" in (created.error.suggestion or "").lower()

    monkeypatch.setattr(
        scoped,
        'rename_folder',
        lambda *args: FolderInfo(folder_id='Work', name='Private', account_id='icloud', account_name='iCloud'),
    )
    renamed = tools.notes_rename_folder('Work', 'Work')
    assert renamed.ok is False and renamed.error.error_code == 'FOLDER_BLOCKED'


def test_allowed_notes_mutations_succeed_for_in_scope_targets(scoped):
    assert tools.notes_create_note('T', 'Work').ok is True
    assert tools.notes_update_note('Work', title='New', folder_id='Work').ok is True
    assert tools.notes_append_to_note('Work', body_text='more').ok is True
    assert tools.notes_move_note('Work', 'Work').ok is True
    assert tools.notes_rename_folder('Work', 'Work').ok is True


@pytest.mark.parametrize('operation', [tools.notes_delete_folder, tools.notes_rename_folder])
def test_unknown_folder_never_reaches_write(scoped, operation):
    kwargs = {'folder_name': 'Work'} if operation is tools.notes_rename_folder else {}
    assert operation('unknown', **kwargs).error.error_code == 'FOLDER_NOT_FOUND'
    assert scoped.writes == []


def test_delete_folder_checks_descendants(scoped, monkeypatch):
    child = FolderInfo(folder_id='child', name='Private', account_id='a', account_name='iCloud', parent_folder_id='Work')
    original = scoped.list_folders()
    monkeypatch.setattr(scoped, 'list_folders', lambda: [*original, child])
    assert tools.notes_delete_folder('Work').error.error_code == 'FOLDER_BLOCKED'
    assert scoped.writes == []


@pytest.mark.parametrize('change', [{'title': 'New'}, {'body_html': '<div>New</div>'}, {'tags': ['new']}])
def test_attachment_notes_refuse_content_rewrite(monkeypatch, change):
    bridge = AppleNotesBridge(Path('/tmp/unused'))
    monkeypatch.setattr(bridge, 'get_note', lambda _: note('Work', attachments=[AttachmentInfo(name='fixture.pdf')]))
    monkeypatch.setattr(bridge, '_run_script', lambda *args: pytest.fail('write reached Notes'))
    with pytest.raises(NotesBridgeError) as failure:
        bridge.update_note('Work', **change)
    assert failure.value.error_code == 'NOTE_HAS_ATTACHMENTS'


@pytest.mark.parametrize('created', [None, 0, 995, 1000, 1001, 1100, 4600])
def test_timeout_never_adopts_same_title_note(monkeypatch, created):
    bridge = AppleNotesBridge(Path('/tmp/unused'))
    monkeypatch.setattr(bridge, 'list_notes', lambda **kwargs: [note('Work', created_epoch=created)])
    monkeypatch.setattr(bridge, 'get_note', lambda _: pytest.fail('unverified note adopted'))
    monkeypatch.setattr(bridge, 'update_note', lambda *args, **kwargs: pytest.fail('unrelated note overwritten'))
    def timeout(script, *args):
        assert script == 'create_note.applescript'
        raise NotesBridgeError('APPLESCRIPT_TIMEOUT', 'timed out')
    monkeypatch.setattr(bridge, '_run_script', timeout)
    with pytest.raises(NotesBridgeError) as failure:
        bridge.create_note(title='Title', folder_id='Work', body_html='<p>request body</p>', tags=['requesttag'])
    assert failure.value.error_code == 'NOTE_CREATE_STATUS_UNKNOWN'
