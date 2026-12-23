import json
import os
import plistlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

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
    monkeypatch.setattr(bridge, "_spotlight_files", lambda _root, _limit: [])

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


def test_replace_text_preserves_unmatched_bytes_and_requires_an_exact_match(tmp_path) -> None:
    target = tmp_path / "mixed.txt"
    data = "\ufefffirst\r\ncafé\r\nlast\rplain\n".encode()
    target.write_bytes(data)
    bridge = FilesBridge((tmp_path,))

    with pytest.raises(FilesBridgeError, match="TEXT_NOT_FOUND"):
        bridge.replace_text(str(target), "first\ncafé", "no")
    bridge.replace_text(str(target), "café", "tea")
    assert target.read_bytes() == data.replace("café".encode(), b"tea")


def test_replace_text_limits_input_and_result_in_bytes(tmp_path, monkeypatch) -> None:
    target = tmp_path / "tiny.txt"
    bridge = FilesBridge((tmp_path,))
    monkeypatch.setattr(bridge, "_MAX_EDIT_BYTES", 4)
    for original in (b"aaaaa", b"aaaa"):
        target.write_bytes(original)
        with pytest.raises(FilesBridgeError, match="TOO_LARGE"):
            bridge.replace_text(str(target), "a", "é", replace_all=True)
        assert target.read_bytes() == original
    assert bridge.replace_text(str(target), "aa", "é", replace_all=True)[1] == 2


def test_replace_text_does_not_split_links_or_change_link_targets(tmp_path) -> None:
    target = tmp_path / "data.txt"
    target.write_text("original")
    bridge = FilesBridge((tmp_path,))
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(FilesBridgeError, match="NOT_A_FILE"):
        bridge.replace_text(str(link), "original", "new")
    (tmp_path / "another-name").hardlink_to(target)
    with pytest.raises(FilesBridgeError, match="MULTIPLE_LINKS"):
        bridge.replace_text(str(target), "original", "new")
    assert target.read_text() == "original"


def test_replace_text_stops_if_another_writer_saved_the_file(tmp_path, monkeypatch) -> None:
    target = tmp_path / "data.txt"
    target.write_text("original")
    bridge = FilesBridge((tmp_path,))
    copy_metadata = bridge._copy_edit_metadata

    def save_other_edit(*args):
        copy_metadata(*args)
        other = tmp_path / "other.txt"
        other.write_text("newer")
        other.replace(target)

    monkeypatch.setattr(bridge, "_copy_edit_metadata", save_other_edit)
    with pytest.raises(FilesBridgeError, match="FILE_CHANGED"):
        bridge.replace_text(str(target), "original", "mine")
    assert target.read_text() == "newer"
    assert list(tmp_path.iterdir()) == [target]


def test_replace_text_failed_rename_keeps_original_and_removes_only_its_own_tempfile(tmp_path, monkeypatch) -> None:
    target = tmp_path / "data.txt"
    target.write_text("original")
    other = tmp_path / f".{target.name}.{os.getpid()}.tmp"
    other.write_text("unrelated")

    def fail(*args):
        raise OSError("could not rename")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="could not rename"):
        FilesBridge((tmp_path,)).replace_text(str(target), "original", "new")
    assert target.read_text() == "original"
    assert other.read_text() == "unrelated"
    assert set(tmp_path.iterdir()) == {target, other}


@pytest.mark.skipif(sys.platform != "darwin", reason="Finder metadata requires macOS")
def test_replace_text_keeps_finder_tags(tmp_path) -> None:
    target = tmp_path / "report.txt"
    target.write_text("before")
    tags = plistlib.dumps(["Work\n4"], fmt=plistlib.FMT_BINARY)
    name = "com.apple.metadata:_kMDItemUserTags"
    subprocess.run(["/usr/bin/xattr", "-wx", name, tags.hex(), str(target)], check=True)
    FilesBridge((tmp_path,)).replace_text(str(target), "before", "after")
    actual = subprocess.check_output(["/usr/bin/xattr", "-px", name, str(target)], text=True)
    assert bytes.fromhex(actual) == tags


@pytest.mark.skipif(sys.platform != "darwin", reason="Finder tags require macOS")
def test_listings_show_finder_tags(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "allowed").resolve()
    root.mkdir()
    outside = tmp_path / "outside.txt"
    name = "com.apple.metadata:_kMDItemUserTags"
    for path, tags in ((root / "tagged.txt", ["Work\n4", "Été"]), (root / "plain.txt", None), (outside, ["Private"])):
        path.touch()
        if tags:
            subprocess.run(["/usr/bin/xattr", "-wx", name, plistlib.dumps(tags, fmt=plistlib.FMT_BINARY).hex(), str(path)], check=True)
    (root / "broken.txt").touch()
    subprocess.run(["/usr/bin/xattr", "-w", name, "not a plist", str(root / "broken.txt")], check=True)
    # A link must not reveal the tags of a file outside the allowed roots.
    (root / "link.txt").symlink_to(outside)
    monkeypatch.setattr(tools, "_bridge", lambda: FilesBridge((root,)))

    result = tools.files_list_directory(str(root))

    assert {entry.name: entry.tags for entry in result.entries} == {
        "broken.txt": None,
        "link.txt": [],
        "plain.txt": [],
        "tagged.txt": ["Work", "Été"],
    }


@pytest.fixture
def spotlight(monkeypatch, tmp_path):
    """A root whose index and walk are both faked, with links and hidden files the index must not leak."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    tmp_path = tmp_path.resolve()
    root, outside = tmp_path / "allowed", tmp_path / "allowed-not"
    for folder in (root / ".cache", outside):
        folder.mkdir(parents=True)
    (root / "dir-link").symlink_to(outside, target_is_directory=True)
    for path in (root / "new.txt", root / "old.txt", root / ".cache" / "a.txt", root / ".b.txt", outside / "c.txt"):
        path.touch()
    os.utime(root / "old.txt", (1_700_000_000, 1_700_000_000))
    (root / "file-link").symlink_to(outside / "c.txt")
    paths = ["old.txt", "new.txt", "file-link", "dir-link", "dir-link/c.txt", ".cache/a.txt", ".b.txt", "deleted.txt", "../allowed-not/c.txt"]
    state = SimpleNamespace(root=root, indexed=[f"{root}/{name}" for name in paths] + [str(outside / "c.txt")], walk=None, walk_timeouts=[])

    def run(command, **kwargs):
        if command[0] == "/usr/bin/mdfind":
            assert command[1:4] == ["-0", "-onlyin", str(root)]
            return subprocess.CompletedProcess(command, 0, stdout="".join(f"{path}\0" for path in state.indexed).encode())
        state.walk_timeouts.append(kwargs["timeout"])
        if state.walk is None:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(state.walk))

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(tools, "_bridge", lambda: FilesBridge((root,)))
    return state


def test_recent_files_uses_spotlight_when_the_walk_is_too_slow(spotlight) -> None:
    result = tools.files_recent_files(limit=2)

    assert [entry.name for entry in result.entries] == ["new.txt", "old.txt"]
    assert spotlight.walk_timeouts == [2]
    # Spotlight may not index every folder, so an unfinished walk is always reported.
    assert [(item.path, item.reason) for item in result.skipped_roots] == [(str(spotlight.root), "timeout")]


def test_recent_files_prefers_a_finished_walk_to_spotlight(spotlight) -> None:
    unindexed = spotlight.root / "unindexed.txt"
    unindexed.touch()
    spotlight.walk = [(1_800_000_000, str(unindexed))]

    result = tools.files_recent_files(limit=2)

    assert [entry.name for entry in result.entries] == ["unindexed.txt"]
    assert result.skipped_roots == []


def test_recent_files_gives_the_walk_its_full_time_without_an_index(spotlight) -> None:
    spotlight.indexed = []

    result = tools.files_recent_files(limit=2)

    assert result.entries == []
    assert spotlight.walk_timeouts == [8]
    assert [(item.path, item.reason) for item in result.skipped_roots] == [(str(spotlight.root), "timeout")]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read every folder")
def test_recent_files_reports_unreadable_subfolders(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "allowed").resolve()
    locked = root / "a" / "locked"
    locked.mkdir(parents=True)
    (locked / "hidden-from-us.txt").touch()
    (root / "visible.txt").touch()
    (root / "link").symlink_to(root / "a", target_is_directory=True)
    monkeypatch.setattr(tools, "_bridge", lambda: FilesBridge((root,)))
    locked.chmod(0)
    try:
        result = tools.files_recent_files()
    finally:
        locked.chmod(0o700)

    assert [entry.name for entry in result.entries] == ["visible.txt"]
    assert [(item.path, item.reason) for item in result.skipped_roots] == [(str(locked), "error")]
