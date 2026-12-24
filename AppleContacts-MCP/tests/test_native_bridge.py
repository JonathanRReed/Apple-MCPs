import subprocess
from pathlib import Path

import pytest

from apple_contacts_mcp.config import load_settings
from apple_contacts_mcp.contacts_bridge import CONTACTS_HELPER_BUNDLE, AppleContactsBridge, ContactsBridgeError, build_bridge
from apple_mcp_common.native import CODESIGN


def _signed(command):
    return subprocess.CompletedProcess(command, 0, '', '')


def test_native_is_default_and_applescript_is_explicit(monkeypatch):
    monkeypatch.delenv('APPLE_CONTACTS_MCP_BACKEND', raising=False)
    load_settings.cache_clear()
    assert build_bridge().helper_source.name == 'contacts_bridge.swift'
    monkeypatch.setenv('APPLE_CONTACTS_MCP_BACKEND', 'applescript')
    load_settings.cache_clear()
    assert build_bridge().helper_source is None
    load_settings.cache_clear()


def test_entitlement_failure_has_specific_code():
    bridge = AppleContactsBridge(Path('/tmp/scripts'))
    assert bridge._map_script_error('Notes cannot be written: special entitlement').error_code == 'CONTACT_NOTE_UNAVAILABLE'


@pytest.mark.parametrize("stderr", [
    "list_contacts.applescript: execution error: Not authorized to send Apple events to Contacts. (-1743)",
    "list_contacts.applescript: execution error: Keine Berechtigung zum Senden von Apple-Events an Contacts. (-1743)",
])
def test_contacts_automation_denial_names_the_settings_switch(tmp_path, stderr):
    failure = AppleContactsBridge(tmp_path)._map_script_error(stderr)

    assert failure.error_code == "PERMISSION_DENIED"
    assert "System Settings > Privacy & Security > Automation > " in failure.suggestion
    assert " > Contacts." in failure.suggestion


@pytest.mark.parametrize('restore_source', [False, True])
def test_compiles_hashed_snapshot_when_source_changes_during_compile(tmp_path, monkeypatch, restore_source):
    source = tmp_path / 'bridge.swift'
    source.write_bytes(b'old source')
    build = tmp_path / 'build'
    bridge = AppleContactsBridge(tmp_path, helper_source=source, helper_build_dir=build)

    def compile(command, **kwargs):
        if command[0] == CODESIGN:
            return _signed(command)
        snapshot = Path(command[-3])
        assert snapshot != source
        source.write_bytes(b'new source')
        Path(command[-1]).write_bytes(snapshot.read_bytes())
        if restore_source:
            source.write_bytes(b'old source')
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(subprocess, 'run', compile)
    if restore_source:
        binary = bridge._ensure_native_helper()
        assert binary.read_bytes() == b'old source'
        assert binary.parent.parent.parent.name == 'Apple Contacts MCP Helper.app'
    else:
        with pytest.raises(ContactsBridgeError) as error:
            bridge._ensure_native_helper()
        assert error.value.error_code == 'HELPER_SOURCE_CHANGED'
        assert list(build.iterdir()) == []


def test_native_build_is_a_signed_bundle_with_contacts_usage_description(tmp_path, monkeypatch):
    import plistlib

    source = tmp_path / 'bridge.swift'
    source.write_text('source')
    bridge = AppleContactsBridge(tmp_path, helper_source=source, helper_build_dir=tmp_path / 'build')
    signed = []

    def run(command, **kwargs):
        if command[0] == CODESIGN:
            signed.append(command)
            return _signed(command)
        Path(command[-1]).write_bytes(b'executable')
        return subprocess.CompletedProcess(command, 0, '', '')

    monkeypatch.setattr(subprocess, 'run', run)
    binary = bridge._ensure_native_helper()
    app = binary.parent.parent.parent
    info = plistlib.loads((app / 'Contents' / 'Info.plist').read_bytes())
    assert info['CFBundleIdentifier'] == CONTACTS_HELPER_BUNDLE.bundle_identifier == 'io.github.jonathanrreed.apple-mcps.contacts-bridge'
    assert info['NSContactsUsageDescription'].strip()
    assert len(signed) == 1
    assert signed[0][:-1] == [CODESIGN, '--force', '--sign', '-', '--identifier', 'io.github.jonathanrreed.apple-mcps.contacts-bridge']
    assert signed[0][-1].endswith('/' + app.parent.name + '/Apple Contacts MCP Helper.app')


def _slow_bridge(tmp_path, monkeypatch, *, native):
    from apple_contacts_mcp import contacts_bridge

    monkeypatch.setattr(contacts_bridge, 'SCRIPT_TIMEOUT_SECONDS', 0)
    script = tmp_path / 'slow.applescript'
    script.write_text('')
    bridge = AppleContactsBridge(tmp_path, helper_source=tmp_path / 'bridge.swift' if native else None, helper_build_dir=tmp_path)
    monkeypatch.setattr(bridge, '_ensure_native_helper', lambda: Path('/bin/sleep'))

    class SlowProcess:
        returncode = None

        def __init__(self, command, **kwargs):
            self.command = command

        def poll(self):
            return None

        def wait(self, timeout=None):
            return 0

        def terminate(self):
            pass

    monkeypatch.setattr(subprocess, 'Popen', SlowProcess)
    return bridge


def test_native_helper_timeout_is_not_labelled_applescript(tmp_path, monkeypatch):
    bridge = _slow_bridge(tmp_path, monkeypatch, native=True)
    with pytest.raises(ContactsBridgeError) as error:
        bridge._run_script('slow.applescript')
    assert error.value.error_code == 'HELPER_TIMEOUT'
    assert 'AppleScript' not in error.value.message
    assert 'permission prompt' in error.value.suggestion


def test_applescript_backend_timeout_keeps_its_label(tmp_path, monkeypatch):
    bridge = _slow_bridge(tmp_path, monkeypatch, native=False)
    with pytest.raises(ContactsBridgeError) as error:
        bridge._run_script('slow.applescript')
    assert error.value.error_code == 'APPLESCRIPT_TIMEOUT'


def test_native_permission_error_keeps_helper_guidance():
    bridge = AppleContactsBridge(Path('/tmp/scripts'), helper_source=Path('/tmp/bridge.swift'), helper_build_dir=Path('/tmp/build'))
    error = bridge._map_script_error(
        '{"error_code":"PERMISSION_DENIED","message":"macOS denied Contacts access to \'Apple Contacts MCP Helper\'.",'
        '"ok":false,"suggestion":"Open System Settings > Privacy & Security > Contacts and turn on \'Apple Contacts MCP Helper\'."}'
    )
    assert error.error_code == 'PERMISSION_DENIED'
    assert 'Apple Contacts MCP Helper' in error.message
    assert error.suggestion.startswith('Open System Settings > Privacy & Security > Contacts')


def test_permission_diagnostic_reports_checked_app_and_guidance(tmp_path, monkeypatch):
    bridge = AppleContactsBridge(tmp_path, helper_source=tmp_path / 'bridge.swift', helper_build_dir=tmp_path)
    payload = {'ok': True, 'accessible': False, 'status': 'denied', 'tcc_client': 'Apple Contacts MCP Helper', 'suggestion': 'Turn it on.'}
    monkeypatch.setattr(bridge, '_run_script', lambda name: payload)
    accessible, error = bridge.permission_diagnostic()
    assert accessible is False
    assert error.error_code == 'PERMISSION_DENIED'
    assert "'Apple Contacts MCP Helper'" in error.message
    assert error.suggestion == 'Turn it on.'
    assert bridge.permission_client == 'Apple Contacts MCP Helper'


def test_health_names_the_app_macos_checks(monkeypatch):
    from apple_contacts_mcp import tools

    class Bridge:
        permission_client = 'Apple Contacts MCP Helper'

        def permission_diagnostic(self):
            return False, ContactsBridgeError('AUTHORIZATION_UNKNOWN', 'Contacts authorization has not been granted.', 'Choose Allow.')

    monkeypatch.setattr(tools, '_bridge', lambda: Bridge())
    health = tools.contacts_health()
    assert health.permission_status == 'unknown'
    assert health.permission_client == 'Apple Contacts MCP Helper'


def test_permission_guide_matches_applescript_backend(monkeypatch):
    from apple_contacts_mcp import tools
    from apple_contacts_mcp.config import load_settings

    monkeypatch.setenv('APPLE_CONTACTS_MCP_BACKEND', 'applescript')
    load_settings.cache_clear()
    try:
        guide = tools.contacts_permission_guide()
    finally:
        monkeypatch.delenv('APPLE_CONTACTS_MCP_BACKEND')
        load_settings.cache_clear()
    assert guide['backend'] == 'applescript'
    assert 'helper_name' not in guide
    assert 'Automation' in ' '.join(guide['steps'])


@pytest.mark.parametrize("script", ["create_contact.applescript", "update_contact.applescript", "delete_contact.applescript"])
def test_a_write_that_timed_out_is_never_called_safe_to_retry(tmp_path, monkeypatch, script):
    bridge = _slow_bridge(tmp_path, monkeypatch, native=True)
    with pytest.raises(ContactsBridgeError) as error:
        bridge._run_script(script)
    assert error.value.error_code == "HELPER_TIMEOUT"
    assert "outcome is unknown" in error.value.message
    assert "Look the contact up before retrying" in error.value.suggestion
