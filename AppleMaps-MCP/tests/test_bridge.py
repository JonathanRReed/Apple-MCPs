import subprocess
from pathlib import Path

import pytest

from apple_maps_mcp.maps_bridge import AppleMapsBridge, MapsBridgeError
from apple_mcp_common.native import swift_helper_path


def test_maps_builds_and_reuses_the_versioned_helper(monkeypatch, tmp_path):
    source = tmp_path / "apple_maps_bridge.swift"
    source.write_text("maps source")
    binary = tmp_path / "build" / "apple-maps-bridge"
    bridge = AppleMapsBridge(source, binary)
    executable = swift_helper_path(source, binary)
    calls = []

    def run(command, **kwargs):
        if command[0] == "swiftc":
            assert kwargs["timeout"] == 300
            assert Path(command[-1]) != executable
            assert Path(command[-3]).read_text() == "maps source"
            Path(command[-1]).write_text("compiled helper")
            calls.append("compile")
            return subprocess.CompletedProcess(command, 0, "", "")
        assert command[0] == str(executable)
        assert kwargs["timeout"] == 20
        assert executable.read_text() == "compiled helper"
        calls.append("run")
        return subprocess.CompletedProcess(command, 0, "{}", "")

    monkeypatch.setattr(subprocess, "run", run)

    assert bridge.helper_available() == (True, False)
    assert bridge.search_places("coffee") == {}
    assert bridge.helper_available() == (True, True)
    assert bridge.search_places("coffee") == {}
    assert calls == ["compile", "run", "run"]


def test_run_helper_maps_timeout_to_structured_error(monkeypatch) -> None:
    bridge = AppleMapsBridge(Path("/tmp/apple_maps_bridge.swift"), Path("/tmp/apple-maps-bridge"))

    monkeypatch.setattr(bridge, "_ensure_helper", lambda: bridge.helper_binary)

    def fake_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="apple-maps-bridge", timeout=20)

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(MapsBridgeError) as exc_info:
        bridge.search_places("coffee")

    assert exc_info.value.error_code == "HELPER_TIMEOUT"
