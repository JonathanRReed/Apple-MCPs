import json
import os
import subprocess
from pathlib import Path

import pytest

from apple_files_mcp import _recent_files_scan, tools
from apple_files_mcp.files_bridge import FilesBridge, FilesBridgeError


def test_recent_files_preserves_names_and_order_in_the_allowed_tree(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "allowed").resolve()
    root.mkdir()
    ordinary = root / 'project "café" notes.txt'
    padded = root / ' "draft" '
    multiline_folder = root / "draft\n2026\tApril"
    multiline_folder.mkdir()
    multiline = multiline_folder / "meeting\nnotes\tfinal.txt"
    hidden_folder = root / ".cache"
    hidden_folder.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    for path, modified in (
        (ordinary, 1_700_000_001.25),
        (padded, 1_700_000_001.75),
        (multiline, 1_700_000_002),
        (root / ".hidden.txt", 1_700_000_003),
        (hidden_folder / "visible.txt", 1_700_000_004),
        (outside / "private.txt", 1_700_000_005),
    ):
        path.write_text("test")
        os.utime(path, (modified, modified))
    (root / "dir-link").symlink_to(outside, target_is_directory=True)
    (root / "file-link").symlink_to(outside / "private.txt")

    bridge = FilesBridge((root, multiline_folder))
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    result = tools.files_recent_files(limit=3)
    assert result.entries == [bridge.file_info(str(path)) for path in (multiline, ordinary, padded)]
    assert result.skipped_roots == []


@pytest.mark.parametrize("reason", ["timeout", "error"])
def test_recent_files_reports_skipped_roots(monkeypatch, tmp_path, reason) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    tmp_path = tmp_path.resolve()
    failed_root = tmp_path / "Downloads"
    failed_root.mkdir()
    docs_root = tmp_path / "Documents"
    docs_root.mkdir()
    file_path = docs_root / "a.txt"
    file_path.write_text("hello")

    bridge = FilesBridge((failed_root, docs_root))

    def fake_run(command, capture_output, text, check, timeout):
        assert timeout == 8
        if command[-1] == str(failed_root):
            if reason == "timeout":
                raise subprocess.TimeoutExpired(command, timeout)
            raise subprocess.CalledProcessError(1, command, output="", stderr="Permission denied")
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps([(1712530000, str(file_path))]))

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    result = tools.files_recent_files(limit=5)
    assert result.count == 1
    assert result.entries[0].path == str(file_path)
    assert result.model_dump()["skipped_roots"] == [{"path": str(failed_root), "reason": reason}]


@pytest.mark.parametrize("problem", ["unreadable-directory", "vanished-file"])
def test_recent_scan_skips_unreadable_entries(monkeypatch, tmp_path, problem) -> None:
    visible = tmp_path / "visible.txt"
    visible.touch()
    stat = os.stat

    def fake_stat(path, **kwargs):
        if path == "vanished.txt":
            raise FileNotFoundError(path)
        return stat(path, **kwargs)

    def fake_fwalk(root, *, onerror=None, follow_symlinks):
        assert not follow_symlinks
        if problem == "unreadable-directory" and onerror is not None:
            onerror(PermissionError("unreadable folder"))
        names = ["vanished.txt", visible.name] if problem == "vanished-file" else [visible.name]
        fd = os.open(root, os.O_RDONLY)
        try:
            yield root, [], names, fd
        finally:
            os.close(fd)

    monkeypatch.setattr(os, "fwalk", fake_fwalk)
    monkeypatch.setattr(os, "stat", fake_stat)
    assert [Path(path) for _, path in _recent_files_scan._scan(tmp_path)] == [visible]


@pytest.mark.parametrize("limit", [0, -1])
def test_search_files_returns_nothing_for_a_non_positive_limit(monkeypatch, tmp_path, limit) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "allowed").resolve()
    root.mkdir()
    (root / "report.txt").write_text("test")

    assert FilesBridge((root,)).search_files("report", limit=limit) == []


def test_replace_text_edits_in_place_and_refuses_ambiguity(tmp_path) -> None:
    bridge = FilesBridge((tmp_path,))
    target = tmp_path / "a.txt"
    target.write_text("uno dos uno\n", encoding="utf-8")
    target.chmod(0o640)

    for old_text, code in (("uno", "TEXT_NOT_UNIQUE"), ("cuatro", "TEXT_NOT_FOUND"), ("", "INVALID_INPUT")):
        with pytest.raises(FilesBridgeError) as excinfo:
            bridge.replace_text(str(target), old_text, "x")
        assert excinfo.value.error_code == code
    assert target.read_text(encoding="utf-8") == "uno dos uno\n"

    assert bridge.replace_text(str(target), "dos", "DOS") == (str(target.resolve()), 1)
    assert bridge.replace_text(str(target), "uno", "1", replace_all=True) == (str(target.resolve()), 2)
    assert target.read_text(encoding="utf-8") == "1 DOS 1\n"
    assert target.stat().st_mode & 0o777 == 0o640
    assert [item.name for item in tmp_path.iterdir()] == ["a.txt"]


def test_replace_text_refuses_folders_binary_and_outside_roots(tmp_path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    bridge = FilesBridge((root,))
    (root / "b.bin").write_bytes(b"\xff\xfe\x00")
    (tmp_path / "outside.txt").write_text("x")

    for path, code in ((root, "NOT_A_FILE"), (root / "b.bin", "READ_FAILED"), (tmp_path / "outside.txt", "PATH_NOT_ALLOWED")):
        with pytest.raises(FilesBridgeError) as excinfo:
            bridge.replace_text(str(path), "x", "y")
        assert excinfo.value.error_code == code
    assert (tmp_path / "outside.txt").read_text() == "x"


def test_replace_text_needs_safe_manage(monkeypatch, tmp_path) -> None:
    from apple_files_mcp.config import load_settings
    from apple_files_mcp.permissions import SafetyError, ensure_action_allowed

    try:
        monkeypatch.setenv("APPLE_FILES_MCP_SAFETY_MODE", "safe_readonly")
        load_settings.cache_clear()
        with pytest.raises(SafetyError):
            ensure_action_allowed("files_replace_text")
        monkeypatch.setenv("APPLE_FILES_MCP_SAFETY_MODE", "safe_manage")
        load_settings.cache_clear()
        ensure_action_allowed("files_replace_text")
    finally:
        load_settings.cache_clear()
