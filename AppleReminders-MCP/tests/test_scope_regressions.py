import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from apple_reminders_mcp import tools
from apple_reminders_mcp.config import load_settings
from apple_reminders_mcp.models import ReminderDetail, ReminderListInfo, ReminderListMutationResponse
from apple_reminders_mcp.permissions import SafetyError, ensure_action_allowed


class Bridge:
    def __init__(self):
        self.writes = []
        self.reads = []

    def list_lists(self):
        return [ReminderListInfo(list_id=name, title=name, allows_content_modifications=True) for name in ['Work', 'Private']]

    def get_reminder(self, reminder_id):
        return ReminderDetail(reminder_id=reminder_id, title='Task', list_id=reminder_id, list_name=reminder_id)

    def list_reminders(self, *, list_id=None, **kwargs):
        self.reads.append(list_id)
        return [self.get_reminder(name) for name in ['Private', 'Work'] if list_id is None or list_id == name]

    def create_list(self, title):
        self.writes.append(('create_list', title))
        return ReminderListMutationResponse(list_id=title, title=title, created=True)

    def delete_list(self, list_id):
        self.writes.append(list_id)
        return tools.DeleteReminderListResponse(list_id=list_id, deleted=True)

    def update_reminder(self, reminder_id, **kwargs):
        self.writes.append(kwargs)
        return self.get_reminder(reminder_id)

    def create_reminder(self, **kwargs):
        self.writes.append(kwargs)
        return self.get_reminder(kwargs['list_id'])

    def set_completed(self, reminder_id, completed):
        self.writes.append(('set_completed', reminder_id, completed))
        detail = self.get_reminder(reminder_id)
        detail.completed = completed
        return detail


@pytest.fixture
def scoped(monkeypatch):
    monkeypatch.setenv('APPLE_REMINDERS_MCP_SAFETY_MODE', 'full_access')
    monkeypatch.setenv('APPLE_REMINDERS_MCP_ALLOWED_LISTS', 'Work')
    load_settings.cache_clear()
    bridge = Bridge()
    monkeypatch.setattr(tools, '_bridge', lambda: bridge)
    yield bridge
    load_settings.cache_clear()


def test_delete_only_resolved_allowed_lists(scoped):
    assert tools.reminders_delete_list('Private').error.error_code == 'LIST_BLOCKED'
    assert tools.reminders_delete_list('event-calendar-id').deleted is False
    assert scoped.writes == []
    assert tools.reminders_delete_list('Work').deleted is True
    assert scoped.writes == ['Work']


@pytest.mark.parametrize('destination,code', [('Private', 'LIST_BLOCKED'), ('unknown', 'LIST_NOT_FOUND')])
def test_update_checks_destination_before_write(scoped, destination, code):
    assert tools.reminders_update_reminder('Work', list_id=destination).error.error_code == code
    assert scoped.writes == []


def test_update_also_checks_source(scoped):
    assert tools.reminders_update_reminder('Private', list_id='Work').error.error_code == 'LIST_BLOCKED'
    assert scoped.writes == []


def test_create_rejects_unresolved_list(scoped):
    assert tools.reminders_create_reminder('Task', 'unknown').error.error_code == 'LIST_NOT_FOUND'
    assert scoped.writes == []


def test_unscoped_read_filters_before_limit(scoped, monkeypatch):
    authorized_actions = []
    real_ensure = tools.ensure_action_allowed

    def spy_ensure(action, *args, **kwargs):
        authorized_actions.append(action)
        return real_ensure(action, *args, **kwargs)

    monkeypatch.setattr(tools, 'ensure_action_allowed', spy_ensure)

    result = tools.reminders_list_reminders(limit=1)
    assert [r.list_name for r in result.reminders] == ['Work']
    assert scoped.reads == ['Work']
    assert [r['list_name'] for r in json.loads(tools.reminders_today_resource())['reminders']] == ['Work']
    assert [r['title'] for r in json.loads(tools.reminders_lists_resource())['lists']] == ['Work']
    assert [r.title for r in tools.reminders_list_lists().lists] == ['Work']
    assert {'reminders_list_reminders', 'reminders_list_lists'} <= set(authorized_actions)


@pytest.mark.parametrize(
    'action',
    [
        'reminders_list_lists',
        'reminders_list_reminders',
        'reminders_get_reminder',
        'reminders_create_reminder',
        'reminders_update_reminder',
        'reminders_complete_reminder',
        'reminders_uncomplete_reminder',
        'reminders_create_list',
        'reminders_delete_reminder',
        'reminders_delete_list',
    ],
)
def test_list_allowlist_refuses_missing_list_context(scoped, action):
    with pytest.raises(SafetyError) as failure:
        ensure_action_allowed(action, None)
    assert failure.value.error_code == 'LIST_BLOCKED'


def test_list_allowlist_allows_explicit_post_filtered_reads_only(scoped):
    ensure_action_allowed('reminders_list_lists', None, filter_lists=True)
    ensure_action_allowed('reminders_list_reminders', None, filter_lists=True)
    for write_action in ('reminders_update_reminder', 'reminders_delete_list'):
        with pytest.raises(SafetyError) as failure:
            ensure_action_allowed(write_action, None, filter_lists=True)
        assert failure.value.error_code == 'LIST_BLOCKED'


def test_unmatched_allowlist_makes_no_reminder_queries(scoped, monkeypatch):
    monkeypatch.setenv('APPLE_REMINDERS_MCP_ALLOWED_LISTS', 'Nonexistent')
    load_settings.cache_clear()
    listed = tools.reminders_list_reminders(limit=10)
    assert listed.ok is True and listed.reminders == []
    assert json.loads(tools.reminders_today_resource())['reminders'] == []
    assert scoped.reads == []


def test_create_list_enforces_allowlist_and_permits_listed_name(scoped):
    blocked = tools.reminders_create_list('Private')
    assert blocked.ok is False and blocked.error.error_code == 'LIST_BLOCKED'
    assert scoped.writes == []

    allowed = tools.reminders_create_list('Work')
    assert allowed.ok is True and allowed.title == 'Work'
    assert scoped.writes == [('create_list', 'Work')]


def test_allowed_reminder_mutations_succeed_and_verify_returned_owner(scoped, monkeypatch):
    assert tools.reminders_create_reminder('Task', 'Work').ok is True
    assert tools.reminders_update_reminder('Work', list_id='Work', title='Renamed').ok is True
    assert tools.reminders_complete_reminder('Work').ok is True

    monkeypatch.setattr(
        scoped,
        'update_reminder',
        lambda reminder_id, **kwargs: ReminderDetail(reminder_id=reminder_id, title='Task', list_id='Private', list_name='Private'),
    )
    leaked = tools.reminders_update_reminder('Work', title='Renamed')
    assert leaked.ok is False and leaked.error.error_code == 'LIST_BLOCKED'

    monkeypatch.setattr(
        scoped,
        'create_list',
        lambda title: ReminderListMutationResponse(list_id='Private', title='Private', created=True),
    )
    leaked_list = tools.reminders_create_list('Work')
    assert leaked_list.ok is False and leaked_list.error.error_code == 'LIST_BLOCKED'


@pytest.mark.skipif(sys.platform != "darwin", reason="EventKit requires macOS")
def test_native_deletion_guard_without_opening_event_store(tmp_path):
    compiler = shutil.which('swiftc')
    if compiler is None:
        pytest.skip('Swift toolchain unavailable')
    source = (Path(__file__).parents[1] / 'src/apple_reminders_mcp/apple_pim_bridge.swift').read_text()
    function = source.split('    static func validateReminderListDeletion(', 1)[1].split('    static func deleteReminderList(', 1)[0]
    program = '''import EventKit
struct BridgeFailure: Error { let errorCode: String; let message: String; let suggestion: String }
struct Probe {
    static func validateReminderListDeletion(''' + function + '''}
func expect(_ mask: EKEntityMask, _ writable: Bool, _ expected: String?) {
    do { try Probe.validateReminderListDeletion(entityTypes: mask, allowsModifications: writable); precondition(expected == nil) }
    catch let failure as BridgeFailure { precondition(failure.errorCode == expected) }
    catch { fatalError("unexpected error") }
}
expect(.event, true, "LIST_NOT_FOUND")
expect([.event, .reminder], true, "LIST_NOT_FOUND")
expect([], true, "LIST_NOT_FOUND")
expect(.reminder, false, "LIST_READ_ONLY")
expect(.reminder, true, nil)
'''
    path = tmp_path / 'guard.swift'
    path.write_text(program)
    binary = tmp_path / 'guard'
    compiled = subprocess.run([compiler, str(path), '-o', str(binary)], capture_output=True, text=True)
    assert compiled.returncode == 0, compiled.stderr
    checked = subprocess.run([str(binary)], capture_output=True, text=True)
    assert checked.returncode == 0, checked.stderr


def test_a_list_can_be_named_but_never_guessed(scoped, monkeypatch):
    lists = [('id-1', 'Work', 'iCloud'), ('id-2', 'Private', 'iCloud')]
    monkeypatch.setattr(scoped, 'list_lists', lambda: [
        ReminderListInfo(list_id=list_id, title=title, source_title=source, allows_content_modifications=True) for list_id, title, source in lists
    ])
    monkeypatch.setattr(scoped, 'create_reminder', lambda **kwargs: scoped.writes.append(kwargs['list_id']) or scoped.get_reminder('Work'))

    assert tools.reminders_create_reminder('Task', 'work ').ok and scoped.writes == ['id-1']
    assert tools.reminders_list_reminders('Work').ok and scoped.reads == ['id-1']
    # A hidden list looks the same as one that does not exist, and deleting still takes an ID.
    assert tools.reminders_create_reminder('Task', 'Private').error.error_code == 'LIST_NOT_FOUND'
    assert tools.reminders_delete_list('Work').deleted is False

    lists.append(('id-3', 'Work', 'Exchange'))
    error = tools.reminders_create_reminder('Task', 'Work').error
    assert error.error_code == 'AMBIGUOUS_LIST'
    assert all(text in error.message for text in ('id-1', 'iCloud', 'id-3', 'Exchange'))
    assert scoped.writes == ['id-1']
