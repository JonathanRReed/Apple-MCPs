import json
import os
import subprocess

import pytest

from apple_files_mcp.files_bridge import FilesBridge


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

    bridge = FilesBridge((root,))
    assert bridge.recent_files() == [bridge.file_info(str(path)) for path in (multiline, ordinary, padded)]


@pytest.mark.parametrize("failure", [subprocess.TimeoutExpired, subprocess.CalledProcessError])
def test_recent_files_skips_failed_roots(monkeypatch, tmp_path, failure) -> None:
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
            if failure is subprocess.TimeoutExpired:
                raise subprocess.TimeoutExpired(command, timeout)
            raise subprocess.CalledProcessError(1, command, output="", stderr="Permission denied")
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps([(1712530000, str(file_path))]))

    monkeypatch.setattr(subprocess, "run", fake_run)

    entries = bridge.recent_files(limit=5)

    assert len(entries) == 1
    assert entries[0].path == str(file_path)


@pytest.mark.parametrize("limit", [0, -1])
def test_search_files_returns_nothing_for_a_non_positive_limit(monkeypatch, tmp_path, limit) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "allowed").resolve()
    root.mkdir()
    (root / "report.txt").write_text("test")

    assert FilesBridge((root,)).search_files("report", limit=limit) == []
