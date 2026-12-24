import plistlib
import subprocess
import sys
from datetime import datetime

import pytest

from apple_system_mcp import system_bridge, tools
from apple_system_mcp.preferences import copy_domain
from apple_system_mcp.system_bridge import SystemBridge, SystemBridgeError


@pytest.mark.parametrize("domain", ["/tmp/fixture", "../fixture", "~/Library/test", "-currentHost", "com.apple/finder", "", "com.apple finder", r"C:\fixture"])
def test_preference_domain_rejects_paths_and_options_before_subprocess(monkeypatch, domain):
    def unexpected(*a, **kw):
        raise AssertionError("invalid domain reached defaults")
    monkeypatch.setattr(subprocess, "run", unexpected)
    with pytest.raises(SystemBridgeError) as error:
        SystemBridge().read_preference_domain(domain)
    assert error.value.error_code == "INVALID_INPUT"


@pytest.mark.parametrize("domain,normalized", [("com.apple.finder", "com.apple.finder"), ("custom-domain", "custom-domain"), ("-g", "NSGlobalDomain"), ("-globalDomain", "NSGlobalDomain")])
def test_named_preference_domains_and_global_aliases_remain_supported(monkeypatch, domain, normalized):
    def run(command, **kw):
        assert command == ["defaults", "-currentHost", "export", normalized, "-"]
        return subprocess.CompletedProcess(command, 0, stdout=plistlib.dumps({"fixture": True}))
    monkeypatch.setattr(subprocess, "run", run)
    assert SystemBridge().read_preference_domain(domain, current_host=True) == {"fixture": True}


def _read(monkeypatch, values):
    monkeypatch.setattr(subprocess, "run", lambda command, **kw: subprocess.CompletedProcess(command, 0, stdout=plistlib.dumps(values)))
    return tools.system_read_preference_domain("com.example.app")


def test_secret_looking_and_binary_values_are_redacted_at_any_depth(monkeypatch):
    response = _read(monkeypatch, {
        "accessToken": "fake-secret-1",
        "accounts": [{"name": "Work", "API_KEY": "fake-secret-2", "login": {"user-password": 987654}}],
        "SessionCookies": {"site": "fake-secret-3"},
        "clientsecret": "fake-secret-4",
        "windowState": b"fake-secret-5",
        "theme": "dark",
    })

    assert response.ok is True
    dumped = response.model_dump_json()
    assert "fake-secret" not in dumped and b"fake-secret-5".hex() not in dumped and "987654" not in dumped
    assert response.values["theme"] == "dark"
    assert response.values["accounts"][0]["name"] == "Work"
    assert response.values["accessToken"] == "[redacted: the key name looks like a secret]"
    assert response.values["windowState"] == "[redacted: 13 bytes of binary data]"
    assert response.redacted_count == 6


def test_ordinary_preferences_are_returned_unchanged(monkeypatch):
    values = {
        "FXPreferredViewStyle": "Nlsv", "ShowPathbar": True, "AppleKeyboardUIMode": 2, "NSUserKeyEquivalents": {"Zoom": "@z"},
        "closeViewZoomHotkey": {"keyCode": 28}, "stickyKey": False, "AppleLanguages": ["en-US"], "author": "Example", "tilesize": 48.5,
        "PrivateBrowsingRequiresPassword": True,
    }
    response = _read(monkeypatch, {**values, "lastPasswordWarningUpdate": datetime(2026, 1, 2, 3, 4, 5)})

    assert response.values == {**values, "lastPasswordWarningUpdate": "2026-01-02T03:04:05"}
    assert response.redacted_count == 0


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS preferences")
def test_in_process_read_matches_defaults_and_sees_later_writes(tmp_path):
    # `defaults` and CFPreferences take a file path as a domain, so no real preferences change.
    domain = str(tmp_path / "fixture.plist")
    for count in range(3):
        subprocess.run(["defaults", "write", domain, "entry", f'{{ count = {count}; name = "caf\u00e9"; }}'], check=True)
        exported = plistlib.loads(subprocess.run(["defaults", "export", domain, "-"], capture_output=True, check=True).stdout)
        assert exported["entry"]["count"] == str(count)
        assert copy_domain(domain) == exported


def test_settings_and_focus_start_no_process(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("started a process")

    monkeypatch.setattr(subprocess, "Popen", unexpected)
    monkeypatch.setattr(system_bridge, "copy_domain", lambda domain: {"autohide": True, "AppleInterfaceStyle": "Dark"})
    bridge = SystemBridge()
    assert bridge.settings_snapshot()["dock"]["autohide"] is True
    assert bridge.appearance_settings()["mode"] == "dark"
    assert bridge.focus_status()["focus_supported"] is False


@pytest.mark.parametrize("unanswered", [None, {}])
def test_defaults_answers_when_the_in_process_read_finds_nothing(monkeypatch, unanswered):
    monkeypatch.setattr(system_bridge, "copy_domain", lambda domain: unanswered)
    monkeypatch.setattr(SystemBridge, "read_preference_domain", lambda self, domain: {"autohide": True})
    assert SystemBridge().dock_settings()["autohide"] is True
