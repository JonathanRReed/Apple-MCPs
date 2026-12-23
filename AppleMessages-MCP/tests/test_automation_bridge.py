import asyncio
import platform
import subprocess
import time
from pathlib import Path

import pytest
from mcp import Client
from mcp.types import ElicitResult

from apple_messages_mcp import messages_automation_bridge, tools
from apple_messages_mcp.config import load_settings
from apple_messages_mcp.messages_automation_bridge import MessagesAutomationBridge, MessagesAutomationBridgeError


@pytest.mark.parametrize('running,code', [('false', 'NOT_PROBED'), ('true', 'AUTHORIZATION_UNKNOWN')])
def test_diagnostic_checks_running_state_without_sending_apple_events(monkeypatch, running, code):
    def run(command, **kwargs):
        assert command[:3] == ['osascript', '-l', 'JavaScript']
        assert 'NSRunningApplication' in command[-1]
        assert 'System Events' not in command[-1]
        assert 'tell application' not in command[-1]
        assert kwargs['timeout'] == 5
        return subprocess.CompletedProcess(command, 0, running, '')

    monkeypatch.setattr(subprocess, 'run', run)
    accessible, error = MessagesAutomationBridge().automation_access_diagnostic()
    assert accessible is False
    assert error.error_code == code


@pytest.mark.parametrize('failure,code', [('timeout', 'AUTOMATION_TIMEOUT'), ('missing', 'OSASCRIPT_UNAVAILABLE'), ('command', 'AUTOMATION_FAILED')])
def test_diagnostic_reports_command_failures(monkeypatch, failure, code):
    def run(command, **kwargs):
        if failure == 'timeout':
            raise subprocess.TimeoutExpired(command, kwargs['timeout'])
        if failure == 'missing':
            raise FileNotFoundError('osascript')
        return subprocess.CompletedProcess(command, 1, '', 'execution failed')

    monkeypatch.setattr(subprocess, 'run', run)
    accessible, error = MessagesAutomationBridge().automation_access_diagnostic()
    assert accessible is False
    assert error.error_code == code


@pytest.mark.parametrize(("stderr", "code", "guidance"), [
    ("31:55: execution error: MessagesにApple Eventsを送信する権限がありません。 (-1743)",
     "PERMISSION_DENIED", "System Settings > Privacy & Security > Automation > "),
    ("31:55: execution error: AppleEventがタイムアウトしました。 (-1712)",
     "AUTOMATION_FAILED", "Check the result in Messages before retrying."),
])
def test_messages_send_has_numbered_error_guidance(monkeypatch, stderr, code, guidance):
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 1, "", stderr))
    with pytest.raises(MessagesAutomationBridgeError) as failure:
        MessagesAutomationBridge().send_message("alice@example.com", "hello")

    assert failure.value.error_code == code
    assert guidance in failure.value.suggestion
    if code == "PERMISSION_DENIED":
        assert " > Messages." in failure.value.suggestion


def test_explicit_send_keeps_automation_and_bounds_execution(monkeypatch):
    def run(command, **kwargs):
        assert 'send "hello" to targetParticipant' in command[-1]
        assert 'service type = iMessage' in command[-1]
        assert 'service type = SMS' not in command[-1]
        assert kwargs['timeout'] == 30
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(subprocess, 'run', run)
    assert MessagesAutomationBridge().send_message('alice@example.com', 'hello')['sent'] is True


@pytest.mark.parametrize('stderr,code', [('Not authorized to send Apple events. (-1743)', 'PERMISSION_DENIED'), ('Automation command failed. (-1728)', 'AUTOMATION_FAILED')])
def test_send_distinguishes_denial_from_command_failure(monkeypatch, stderr, code):
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(command, 1, '', stderr))
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('alice@example.com', 'hello')
    assert raised.value.error_code == code


@pytest.mark.parametrize('code,status', [('NOT_PROBED', 'not_probed'), ('AUTHORIZATION_UNKNOWN', 'unknown'), ('PERMISSION_DENIED', 'denied')])
def test_health_preserves_boolean_and_reports_diagnostic_status(monkeypatch, code, status):
    from apple_messages_mcp import tools
    class DB:
        def history_access_diagnostic(self):
            return False, None
    class Automation:
        def automation_access_diagnostic(self):
            return False, MessagesAutomationBridgeError(code, 'diagnostic')
    monkeypatch.setattr(tools, '_db_bridge', DB)
    monkeypatch.setattr(tools, '_automation_bridge', Automation)
    result = tools.messages_health()
    assert result.automation_access is False
    assert result.automation_access_status == status
    assert result.automation_access_error_code == code
    assert result.capabilities.can_send_messages is False


def test_diagnostic_rejects_unrecognized_running_state(monkeypatch):
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(command, 0, 'unexpected', ''))
    accessible, error = MessagesAutomationBridge().automation_access_diagnostic()
    assert accessible is False
    assert error.error_code == 'AUTOMATION_FAILED'


def test_send_timeout_does_not_retry(monkeypatch):
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        raise subprocess.TimeoutExpired(command, kwargs['timeout'])
    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('alice@example.com', 'hello')
    assert raised.value.error_code == 'AUTOMATION_TIMEOUT'
    assert len(calls) == 1


def test_send_with_sms_service_selects_sms_account_and_reports_it(monkeypatch):
    def run(command, **kwargs):
        assert 'service type = SMS and enabled is true' in command[-1]
        assert 'service type = iMessage' not in command[-1]
        return subprocess.CompletedProcess(command, 0, 'SMS\n', '')

    monkeypatch.setattr(subprocess, 'run', run)
    result = MessagesAutomationBridge().send_message('+61400000000', 'hi', service_name='sms')
    assert result['service_name'] == 'SMS'


def test_send_prefers_services_in_order(monkeypatch):
    def run(command, **kwargs):
        script = command[-1]
        assert script.index('service type = RCS') < script.index('service type = SMS')
        return subprocess.CompletedProcess(command, 0, 'SMS', '')

    monkeypatch.setattr(subprocess, 'run', run)
    assert MessagesAutomationBridge().send_message('+61400000000', 'hi', services=['RCS', 'SMS'])['service_name'] == 'SMS'


def test_send_rejects_unknown_service():
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('+61400000000', 'hi', service_name='fax')
    assert raised.value.error_code == 'INVALID_INPUT'


def test_send_without_matching_account_reports_service_unavailable(monkeypatch):
    stderr = 'execution error: No enabled Messages account for this service (9001)'
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(command, 1, '', stderr))
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('+61400000000', 'hi', service_name='SMS')
    assert raised.value.error_code == 'SERVICE_UNAVAILABLE'
    assert 'Text Message Forwarding' in raised.value.suggestion


class FakeMessages:
    """Stands in for osascript: records sends and reports transfers in the given order."""

    def __init__(self, *statuses, service='iMessage', known='', registers=True):
        self.statuses = list(statuses)
        self.service = service
        self.known = known
        self.registers = registers
        self.calls = []
        self.sent_name = None

    def __call__(self, command, **kwargs):
        script = command[-1]
        if 'every file transfer' in script:
            output = self.known
            if self.sent_name is not None and self.registers:
                status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
                output += f'new-id\t{self.sent_name}\t{status}\n'
            return subprocess.CompletedProcess(command, 0, output, '')
        self.calls.append(script)
        for line in script.split('\n'):
            if 'send POSIX file' in line:
                self.sent_name = line.split('"')[1].rsplit('/', 1)[1]
        return subprocess.CompletedProcess(command, 0, self.service, '')

    def sent_path(self):
        return next(line.split('"')[1] for script in self.calls for line in script.split('\n') if 'send POSIX file' in line)


@pytest.fixture
def messages_home(monkeypatch, tmp_path):
    home = tmp_path / 'home'
    (home / 'Library' / 'Messages' / 'Attachments').mkdir(parents=True)
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr(time, 'sleep', lambda seconds: None)
    file = tmp_path.resolve() / 'files' / 'a.png'
    file.parent.mkdir()
    file.write_text('image')
    return home.resolve(), file


def _send(monkeypatch, fake, file, **kwargs):
    monkeypatch.setattr(subprocess, 'run', fake)
    return MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file), **kwargs)


def test_send_attachment_honours_service(monkeypatch, messages_home):
    _, file = messages_home
    fake = FakeMessages('finished', service='SMS')
    result = _send(monkeypatch, fake, file, service_name='SMS')
    assert 'service type = SMS' in fake.calls[0]
    assert result['service_name'] == 'SMS' and result['file_path'] == str(file)


def test_send_attachment_sends_a_private_copy_from_the_messages_folder(monkeypatch, messages_home):
    home, file = messages_home
    fake = FakeMessages('waiting', 'finished')
    _send(monkeypatch, fake, file)
    staged = fake.sent_path()
    assert staged.startswith(str(home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp'))
    assert staged.endswith('/a.png')
    assert Path(staged).read_text() == 'image'


def test_send_attachment_sends_the_text_only_after_the_file_is_confirmed(monkeypatch, messages_home):
    _, file = messages_home
    fake = FakeMessages('finished')
    _send(monkeypatch, fake, file, text='caption')
    assert len(fake.calls) == 2
    assert 'send POSIX file' in fake.calls[0] and 'send "caption"' in fake.calls[1]


def test_failed_transfer_is_reported_and_sends_no_text(monkeypatch, messages_home):
    home, file = messages_home
    fake = FakeMessages('waiting', 'failed')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        _send(monkeypatch, fake, file, text='caption')
    assert raised.value.error_code == 'ATTACHMENT_NOT_DELIVERED'
    assert len(fake.calls) == 1
    assert not any((home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp').iterdir())


def test_unconfirmed_transfer_says_not_to_retry_and_sends_no_text(monkeypatch, messages_home):
    _, file = messages_home
    monkeypatch.setattr(messages_automation_bridge, '_TRANSFER_WAIT_SECONDS', 0)
    fake = FakeMessages('waiting')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        _send(monkeypatch, fake, file, text='caption')
    assert raised.value.error_code == 'SEND_STATUS_UNKNOWN'
    assert 'before sending again' in raised.value.suggestion
    assert len(fake.calls) == 1


def test_an_older_transfer_of_the_same_name_is_not_taken_as_this_send(monkeypatch, messages_home):
    _, file = messages_home
    monkeypatch.setattr(messages_automation_bridge, '_TRANSFER_WAIT_SECONDS', 0)
    fake = FakeMessages('finished', known='old-id\ta.png\tfinished\n', registers=False)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        _send(monkeypatch, fake, file)
    assert raised.value.error_code == 'SEND_STATUS_UNKNOWN'


def test_a_failed_status_read_while_waiting_does_not_end_the_wait(monkeypatch, messages_home):
    _, file = messages_home
    fake = FakeMessages('finished')
    reads = []

    def run(command, **kwargs):
        if 'every file transfer' in command[-1]:
            reads.append(1)
            if len(reads) == 2:
                return subprocess.CompletedProcess(command, 1, '', 'boom')
        return fake(command, **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    assert MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file))['sent'] is True
    assert len(reads) == 3


def test_the_text_uses_the_service_the_file_went_over(monkeypatch, messages_home):
    _, file = messages_home
    fake = FakeMessages('finished', service='SMS')
    _send(monkeypatch, fake, file, service_name='SMS', text='caption')
    assert 'service type = SMS' in fake.calls[1]


def test_a_nul_character_fails_before_anything_is_sent(monkeypatch, messages_home):
    _, file = messages_home
    fake = FakeMessages('finished')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        _send(monkeypatch, fake, file, text='cap\0tion')
    assert raised.value.error_code == 'INVALID_INPUT'
    assert fake.calls == []


def test_a_timeout_before_sending_says_nothing_was_sent(monkeypatch, messages_home):
    _, file = messages_home

    def run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 30)

    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file))
    assert raised.value.message.startswith('Nothing was sent')
    assert raised.value.suggestion == 'It is safe to retry.'


def test_attachment_preflight_preserves_automation_denial_guidance(monkeypatch, messages_home):
    _, file = messages_home

    def run(command, **kwargs):
        assert 'every file transfer' in command[-1]
        return subprocess.CompletedProcess(command, 1, '', 'execution error: Not authorized to send Apple events to Messages. (-1743)')

    with pytest.raises(MessagesAutomationBridgeError) as failure:
        _send(monkeypatch, run, file)

    assert failure.value.error_code == 'PERMISSION_DENIED'
    assert 'Nothing was sent' in failure.value.message
    assert 'System Settings > Privacy & Security > Automation > ' in failure.value.suggestion
    assert ' > Messages.' in failure.value.suggestion


def test_attachment_apple_event_timeout_keeps_the_staged_file(monkeypatch, messages_home):
    _, file = messages_home
    fake = FakeMessages('finished')

    def run(command, **kwargs):
        result = fake(command, **kwargs)
        if 'send POSIX file' in command[-1]:
            return subprocess.CompletedProcess(command, 1, '', 'execution error: AppleEventがタイムアウトしました。 (-1712)')
        return result

    with pytest.raises(MessagesAutomationBridgeError) as failure:
        _send(monkeypatch, run, file, text='caption')

    assert failure.value.error_code == 'AUTOMATION_FAILED'
    assert 'Check the result in Messages before retrying.' in failure.value.suggestion
    assert Path(fake.sent_path()).is_file()
    assert len(fake.calls) == 1


def test_attachment_confirmation_preserves_automation_denial_guidance(monkeypatch, messages_home):
    _, file = messages_home
    fake = FakeMessages('finished')
    monkeypatch.setattr(messages_automation_bridge, '_TRANSFER_WAIT_SECONDS', 0)

    def run(command, **kwargs):
        if fake.sent_name and 'every file transfer' in command[-1]:
            return subprocess.CompletedProcess(command, 1, '', 'execution error: Not authorized to send Apple events to Messages. (-1743)')
        return fake(command, **kwargs)

    with pytest.raises(MessagesAutomationBridgeError) as failure:
        _send(monkeypatch, run, file)

    assert failure.value.error_code == 'SEND_STATUS_UNKNOWN'
    assert 'Check the conversation in Messages before sending again.' in failure.value.suggestion
    assert 'System Settings > Privacy & Security > Automation > ' in failure.value.suggestion
    assert Path(fake.sent_path()).is_file()


def test_a_text_failure_message_does_not_also_say_nothing_was_sent(monkeypatch, messages_home):
    _, file = messages_home
    fake = FakeMessages('finished')

    def run(command, **kwargs):
        if 'send "caption"' in command[-1]:
            return subprocess.CompletedProcess(command, 1, '', 'execution error: No enabled Messages account for this service (9001)')
        return fake(command, **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file), text='caption')
    assert raised.value.message.startswith('The file was sent')
    assert 'Nothing was sent' not in raised.value.message


def test_a_failed_copy_fails_closed_and_leaves_nothing_behind(monkeypatch, messages_home):
    home, file = messages_home
    monkeypatch.setattr(messages_automation_bridge.shutil, 'copyfileobj', lambda source, target: (_ for _ in ()).throw(OSError('disk full')))
    fake = FakeMessages('finished')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        _send(monkeypatch, fake, file)
    assert raised.value.error_code == 'STAGING_FAILED'
    assert fake.calls == []
    assert not any((home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp').iterdir())


def test_a_file_name_with_a_line_separator_is_still_confirmed(monkeypatch, messages_home):
    _, file = messages_home
    odd = file.with_name('a\u2028b.png')
    odd.write_text('image')
    assert _send(monkeypatch, FakeMessages('finished'), odd)['sent'] is True


def test_two_new_transfers_of_the_same_name_are_treated_as_unknown(monkeypatch, messages_home):
    home, file = messages_home
    fake = FakeMessages('finished')
    real = fake.__call__

    def run(command, **kwargs):
        result = real(command, **kwargs)
        if 'every file transfer' in command[-1] and fake.sent_name is not None:
            result = subprocess.CompletedProcess(command, 0, result.stdout + f'other-id\t{fake.sent_name}\tfailed\n', '')
        return result

    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file), text='caption')
    assert raised.value.error_code == 'SEND_STATUS_UNKNOWN'
    assert len(fake.calls) == 1
    assert any((home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp').iterdir())


def test_a_send_timeout_keeps_the_staged_file(monkeypatch, messages_home):
    home, file = messages_home
    fake = FakeMessages('finished')

    def run(command, **kwargs):
        if 'send POSIX file' in command[-1]:
            raise subprocess.TimeoutExpired(command, 30)
        return fake(command, **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file))
    assert raised.value.error_code == 'AUTOMATION_TIMEOUT'
    assert any((home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp').iterdir())


def test_a_definite_send_failure_removes_the_staged_file(monkeypatch, messages_home):
    home, file = messages_home
    fake = FakeMessages('finished')

    def run(command, **kwargs):
        if 'send POSIX file' in command[-1]:
            return subprocess.CompletedProcess(command, 1, '', 'boom')
        return fake(command, **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(MessagesAutomationBridgeError):
        MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file))
    assert not any((home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp').iterdir())


def test_a_failed_status_read_before_sending_stages_nothing(monkeypatch, messages_home):
    home, file = messages_home
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(command, 1, '', 'boom'))
    with pytest.raises(MessagesAutomationBridgeError):
        MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file))
    assert not (home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp').exists()


def test_without_the_messages_folder_staging_fails_closed(monkeypatch, messages_home, tmp_path):
    _, file = messages_home
    monkeypatch.setenv('HOME', str(tmp_path / 'no-such-home'))
    fake = FakeMessages('finished')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        _send(monkeypatch, fake, file)
    assert fake.calls == []
    assert raised.value.error_code == 'STAGING_FAILED'
    assert 'Full Disk Access' in raised.value.suggestion and 'disk space' in raised.value.suggestion
    assert file.exists()


@pytest.mark.parametrize(('timeout_kind', 'expected_code'), [
    ('subprocess', 'AUTOMATION_TIMEOUT'),
    ('apple_event', 'AUTOMATION_FAILED'),
])
def test_a_text_timeout_after_the_file_says_to_check_before_resending_the_text(monkeypatch, messages_home, timeout_kind, expected_code):
    _, file = messages_home
    fake = FakeMessages('finished')

    def run(command, **kwargs):
        if 'send "caption"' in command[-1]:
            if timeout_kind == 'subprocess':
                raise subprocess.TimeoutExpired(command, 30)
            return subprocess.CompletedProcess(command, 1, '', 'execution error: AppleEventがタイムアウトしました。 (-1712)')
        return fake(command, **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file), text='caption')
    assert raised.value.error_code == expected_code
    assert 'did not confirm the text' in raised.value.message
    assert 'the text was not' not in raised.value.message
    assert 'Check the conversation before sending the text again' in raised.value.suggestion
    assert 'Do not send the file again' in raised.value.suggestion


def test_a_text_failure_after_the_file_says_not_to_resend_the_file(monkeypatch, messages_home):
    _, file = messages_home
    fake = FakeMessages('finished')

    def run(command, **kwargs):
        if 'send "caption"' in command[-1]:
            return subprocess.CompletedProcess(command, 1, '', 'boom')
        return fake(command, **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((file.parent,)).send_attachment('+61400000000', str(file), text='caption')
    assert 'The file was sent' in raised.value.message
    assert 'Do not send the file again' in raised.value.suggestion


@pytest.fixture
def attachment_folders(monkeypatch, tmp_path):
    def must_not_run(command, **kwargs):
        raise AssertionError('Messages must not be reached for a refused attachment')

    monkeypatch.setattr(subprocess, 'run', must_not_run)
    root = (tmp_path / 'root').resolve()
    outside = (tmp_path / 'outside').resolve()
    root.mkdir()
    outside.mkdir()
    (outside / 'secret.txt').write_text('private')
    (root / 'link.txt').symlink_to(outside / 'secret.txt')
    (root / 'folder').mkdir()
    return root, outside


@pytest.mark.parametrize('spelling', ('{outside}/secret.txt', '{root}/../outside/secret.txt', '{root}/link.txt', '{root}'))
def test_attachment_outside_the_allowed_folders_is_refused(attachment_folders, spelling):
    root, outside = attachment_folders
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((root,)).send_attachment('+61400000000', spelling.format(root=root, outside=outside))
    assert raised.value.error_code == 'PATH_NOT_ALLOWED'
    assert str(root) in raised.value.suggestion and 'APPLE_MESSAGES_MCP_ALLOWED_ROOTS' in raised.value.suggestion


def test_refusing_a_link_does_not_say_where_it_points(attachment_folders):
    root, outside = attachment_folders
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((root,)).send_attachment('+61400000000', str(root / 'link.txt'))
    assert str(root / 'link.txt') in raised.value.message
    assert str(outside) not in raised.value.message


def test_an_unusable_attachment_path_is_an_input_error(attachment_folders):
    root, _ = attachment_folders
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((root,)).send_attachment('+61400000000', str(root / 'a\x00b'))
    assert raised.value.error_code == 'INVALID_INPUT'


def test_attachment_is_refused_when_no_folders_are_allowed(attachment_folders):
    _, outside = attachment_folders
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_attachment('+61400000000', str(outside / 'secret.txt'))
    assert raised.value.error_code == 'PATH_NOT_ALLOWED'
    assert 'APPLE_MESSAGES_MCP_ALLOWED_ROOTS' in raised.value.message
    assert 'Folders Messages may send files from' in raised.value.suggestion


@pytest.mark.parametrize('bad_root', [Path('/'), Path('relative/folder'), Path('/nonexistent/apple-messages-root')])
def test_invalid_allowed_roots_fail_closed(attachment_folders, bad_root):
    root, _ = attachment_folders
    ok = root / 'ok.txt'
    ok.write_text('ok')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((bad_root,)).send_attachment('+61400000000', str(ok))
    assert raised.value.error_code == 'PATH_NOT_ALLOWED'
    assert 'APPLE_MESSAGES_MCP_ALLOWED_ROOTS' in raised.value.message


def test_file_configured_as_allowed_root_fails_closed(attachment_folders):
    root, _ = attachment_folders
    ok = root / 'ok.txt'
    ok.write_text('ok')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((ok,)).send_attachment('+61400000000', str(ok))
    assert raised.value.error_code == 'PATH_NOT_ALLOWED'


def test_dangling_symlink_outside_root_is_path_not_allowed_without_leaking_target(attachment_folders):
    root, outside = attachment_folders
    dangling = root / 'dangling.txt'
    dangling.symlink_to(outside / 'missing-secret.txt')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((root,)).send_attachment('+61400000000', str(dangling))
    assert raised.value.error_code == 'PATH_NOT_ALLOWED'
    assert str(dangling) in raised.value.message
    assert str(outside) not in raised.value.message


@pytest.mark.parametrize('name', ('missing.txt', 'folder'))
def test_attachment_must_be_an_existing_file(attachment_folders, name):
    root, _ = attachment_folders
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((root,)).send_attachment('+61400000000', str(root / name))
    assert raised.value.error_code == 'FILE_NOT_FOUND'


def test_an_unknown_home_folder_is_a_coded_error(attachment_folders):
    root, _ = attachment_folders
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((root,)).send_attachment('+61400000000', '~no_such_user_here/a.txt')
    assert raised.value.error_code == 'INVALID_INPUT'


def test_a_file_that_cannot_be_checked_is_a_coded_error(monkeypatch, attachment_folders):
    import os

    root, _ = attachment_folders
    locked = root / 'locked.txt'
    locked.write_text('secret')
    real_lstat = os.lstat

    def locked_lstat(path, *args, **kwargs):
        if Path(path) == locked:
            raise PermissionError(13, 'Permission denied')
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, 'lstat', locked_lstat)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((root,)).send_attachment('+61400000000', str(locked))
    assert raised.value.error_code == 'FILE_NOT_FOUND'


def test_attachment_under_a_root_reached_by_a_link_is_sent(monkeypatch, messages_home, tmp_path):
    real = tmp_path.resolve() / 'real'
    real.mkdir()
    (real / 'a.png').write_text('image')
    link = tmp_path / 'link'
    link.symlink_to(real)
    monkeypatch.setattr(subprocess, 'run', FakeMessages('finished'))
    assert MessagesAutomationBridge((link,)).send_attachment('+61400000000', str(link / 'a.png'))['file_path'] == str(real / 'a.png')


_NO_ACCOUNT = 'execution error: No enabled Messages account for this service (9001)'


def _fail_with(monkeypatch, stderr):
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(command, 1, '', stderr))


def test_inferred_sms_without_account_names_the_thread_and_the_retry(monkeypatch):
    _fail_with(monkeypatch, _NO_ACCOUNT)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('+61400000000', 'hi', services=['SMS'])
    error = raised.value
    assert error.error_code == 'SERVICE_UNAVAILABLE'
    assert "This thread's last message used SMS" in error.message
    assert 'Text Message Forwarding is off' in error.message
    assert "Retry with service_name='iMessage'" in error.suggestion
    assert 'Text Message Forwarding' in error.suggestion


def test_inferred_rcs_without_account_lists_the_fallback_it_tried(monkeypatch):
    _fail_with(monkeypatch, _NO_ACCOUNT)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('+61400000000', 'hi', services=['RCS', 'SMS'])
    assert "This thread's last message used RCS" in raised.value.message
    assert 'no enabled RCS or SMS account' in raised.value.message


def test_explicit_sms_without_account_says_it_was_requested(monkeypatch):
    _fail_with(monkeypatch, _NO_ACCOUNT)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('+61400000000', 'hi', service_name='SMS', services=['RCS'])
    assert "service_name='SMS' was requested" in raised.value.message
    assert 'thread' not in raised.value.message
    assert "Retry with service_name='iMessage'" in raised.value.suggestion


def test_default_imessage_without_account_suggests_signing_in(monkeypatch):
    _fail_with(monkeypatch, _NO_ACCOUNT)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('alice@example.com', 'hi')
    assert raised.value.message.startswith('This Mac has no enabled iMessage account')
    assert 'Sign in to iMessage' in raised.value.suggestion


@pytest.mark.parametrize('kwargs', [{'service_name': 'RCS'}, {'services': ['RCS']}])
def test_rcs_on_pre_sequoia_mac_is_refused_before_running_applescript(monkeypatch, kwargs):
    monkeypatch.setattr(platform, 'mac_ver', lambda: ('14.6.1', ('', '', ''), 'arm64'))
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kw: pytest.fail('osascript must not run'))
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('+61400000000', 'hi', **kwargs)
    assert raised.value.error_code == 'SERVICE_UNAVAILABLE'
    assert 'macOS 15 or later' in raised.value.message
    assert '14.6.1' in raised.value.message
    assert "service_name='SMS'" in raised.value.suggestion


def test_inferred_rcs_on_pre_sequoia_mac_falls_back_to_sms_only(monkeypatch):
    monkeypatch.setattr(platform, 'mac_ver', lambda: ('14.6.1', ('', '', ''), 'arm64'))

    def run(command, **kwargs):
        assert 'RCS' not in command[-1]
        assert 'service type = SMS' in command[-1]
        return subprocess.CompletedProcess(command, 0, 'SMS', '')

    monkeypatch.setattr(subprocess, 'run', run)
    assert MessagesAutomationBridge().send_message('+61400000000', 'hi', services=['RCS', 'SMS'])['service_name'] == 'SMS'


@pytest.mark.parametrize('release', ['15.0', '26.6.2', '10.16', ''])
def test_rcs_is_kept_on_sequoia_or_when_the_version_is_unknown(monkeypatch, release):
    monkeypatch.setattr(platform, 'mac_ver', lambda: (release, ('', '', ''), 'arm64'))

    def run(command, **kwargs):
        assert 'service type = RCS' in command[-1]
        return subprocess.CompletedProcess(command, 0, 'RCS', '')

    monkeypatch.setattr(subprocess, 'run', run)
    assert MessagesAutomationBridge().send_message('+61400000000', 'hi', service_name='RCS')['service_name'] == 'RCS'


def test_undefined_rcs_enumerator_maps_to_service_unavailable(monkeypatch):
    monkeypatch.setattr(platform, 'mac_ver', lambda: ('10.16', ('', '', ''), 'x86_64'))
    _fail_with(monkeypatch, 'execution error: The variable RCS is not defined. (-2753)')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge().send_message('+61400000000', 'hi', service_name='RCS')
    assert raised.value.error_code == 'SERVICE_UNAVAILABLE'
    assert 'no RCS service' in raised.value.message
    assert "service_name='SMS'" in raised.value.suggestion


def test_attachment_rejects_fifo_special_file(attachment_folders):
    import os

    root, _ = attachment_folders
    fifo = root / 'pipe.txt'
    os.mkfifo(fifo)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((root,)).send_attachment('+61400000000', str(fifo))
    assert raised.value.error_code == 'FILE_NOT_FOUND'


def test_attachment_rejects_relative_path_even_when_cwd_is_allowed(monkeypatch, attachment_folders):
    root, _ = attachment_folders
    (root / 'local.txt').write_text('ok')
    monkeypatch.chdir(root)
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        MessagesAutomationBridge((root,)).send_attachment('+61400000000', 'local.txt')
    assert raised.value.error_code == 'INVALID_INPUT'


def test_stage_attachment_enforces_private_permissions(monkeypatch, messages_home):
    import stat

    home, file = messages_home
    fake = FakeMessages('finished')
    _send(monkeypatch, fake, file)
    staged = Path(fake.sent_path())
    staging_root = home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp'
    assert stat.S_IMODE(staging_root.stat().st_mode) == 0o700
    assert stat.S_IMODE(staged.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(staged.stat().st_mode) == 0o600


def test_stage_attachment_refuses_symlinked_staging_directory(monkeypatch, messages_home, tmp_path):
    home, file = messages_home
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    staging_root = home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp'
    staging_root.symlink_to(outside, target_is_directory=True)
    fake = FakeMessages('finished')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        _send(monkeypatch, fake, file)
    assert raised.value.error_code == 'STAGING_FAILED'
    assert fake.calls == []
    assert list(outside.iterdir()) == []


def test_stage_attachment_refuses_non_regular_file_before_copy(monkeypatch, messages_home):
    import os

    _, file = messages_home
    fifo = file.parent / 'swapped'
    os.mkfifo(fifo)
    bridge = MessagesAutomationBridge((file.parent,))
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        bridge._stage_attachment(fifo)
    assert raised.value.error_code == 'FILE_NOT_FOUND'


def test_stage_attachment_refuses_symlinked_attachments_parent(monkeypatch, messages_home, tmp_path):
    home, file = messages_home
    outside = tmp_path / 'elsewhere'
    outside.mkdir()
    attachments_dir = home / 'Library' / 'Messages' / 'Attachments'
    attachments_dir.rmdir()
    attachments_dir.symlink_to(outside, target_is_directory=True)
    fake = FakeMessages('finished')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        _send(monkeypatch, fake, file)
    assert raised.value.error_code == 'STAGING_FAILED'
    assert fake.calls == []
    assert list(outside.iterdir()) == []


def test_stage_attachment_refuses_non_directory_staging_path(monkeypatch, messages_home):
    home, file = messages_home
    staging_root = home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp'
    staging_root.write_text('not a directory')
    fake = FakeMessages('finished')
    with pytest.raises(MessagesAutomationBridgeError) as raised:
        _send(monkeypatch, fake, file)
    assert raised.value.error_code == 'STAGING_FAILED'
    assert fake.calls == []


def test_stage_attachment_copies_exact_bytes_and_text_send_stays_unaffected_without_roots(monkeypatch, messages_home):
    _, file = messages_home
    payload = b'\x00\x01\x02binary-payload\xff'
    file.write_bytes(payload)
    fake = FakeMessages('finished')
    _send(monkeypatch, fake, file)
    staged = Path(fake.sent_path())
    assert staged != file
    assert staged.read_bytes() == payload

    # Plain text sends still succeed with no attachment roots configured.
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(command, 0, 'iMessage', ''))
    assert MessagesAutomationBridge().send_message('+61400000000', 'plain text')['sent'] is True


@pytest.mark.parametrize('mode', ['auto', 'legacy'])
@pytest.mark.parametrize('swap', ['none', 'replaced', 'rewritten'])
def test_a_confirmed_attachment_is_sent_only_with_the_contents_that_were_shown(monkeypatch, messages_home, mode, swap):
    home, file = messages_home
    fake = FakeMessages('finished')
    monkeypatch.setattr(subprocess, 'run', fake)
    monkeypatch.setenv('APPLE_MESSAGES_MCP_CONFIRM_SENDS', '1')
    monkeypatch.setattr(tools, '_automation_bridge', lambda: MessagesAutomationBridge((file.parent,)))
    questions = []

    async def answer(context, params):
        questions.append(params.message)
        if swap == 'replaced':
            other = file.with_name('private.txt')
            other.write_text('IMAGE')
            other.replace(file)
        elif swap == 'rewritten':
            file.write_text('IMAGE')
        return ElicitResult(action='accept', content={'confirm': True})

    async def run():
        async with Client(tools.mcp, mode=mode, elicitation_callback=answer) as client:
            return await client.call_tool('messages_send_attachment', {'recipient': '+61400000000', 'file_path': str(file)})

    load_settings.cache_clear()
    try:
        result = asyncio.run(run())
    finally:
        load_settings.cache_clear()

    assert questions == [f'Send this Messages attachment?\nTo: "+61400000000"\nAttachments: "5 bytes, {file}"']
    staging = home / 'Library' / 'Messages' / 'Attachments' / 'apple-mcp'
    if swap == 'none':
        assert not result.is_error, result
        assert Path(fake.sent_path()).read_text() == 'image'
    else:
        assert result.structured_content['result']['error']['error_code'] == 'CONFIRMATION_CHANGED'
        assert not any('send POSIX file' in call for call in fake.calls)
        assert not staging.exists() or not list(staging.iterdir())
