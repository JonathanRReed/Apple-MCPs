import json
import os
import plistlib
import signal
import subprocess
import sys
import threading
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

    def fake_walk(arguments, seconds):
        assert seconds() == 8
        if arguments[-1] == str(docs_root):
            return json.dumps([(1712530000, str(file_path))]), True
        if reason == "timeout":
            return "", False
        raise FilesBridgeError("COMMAND_FAILED", "Permission denied")

    monkeypatch.setattr(bridge, "_walk", fake_walk)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    result = tools.files_recent_files(limit=5)
    assert result.count == 1
    assert result.entries[0].path == str(file_path)
    assert result.model_dump()["skipped_roots"] == [{"path": str(failed_root), "reason": reason}]


@pytest.mark.skipif(sys.platform != "darwin", reason="getattrlistbulk requires macOS")
def test_the_bulk_listing_matches_one_call_per_file(tmp_path) -> None:
    for number in range(700):
        (tmp_path / f"{number}-{'é' * (number % 90)}").touch()
        os.utime(tmp_path / f"{number}-{'é' * (number % 90)}", (number * 1000, number * 1000 + 0.75))
    (tmp_path / "folder").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "folder")

    def listing(read):
        folder = os.open(tmp_path, os.O_RDONLY)
        try:
            return {name: (kind if kind in (1, 2) else 0, modified) for kind, modified, name in read(folder)}
        finally:
            os.close(folder)

    bulk = listing(_recent_files_scan._list_in_bulk)
    assert len(bulk) == 702
    assert bulk == listing(_recent_files_scan._list_one_by_one)


@pytest.mark.parametrize(("count", "expected"), [(10, 10), (11, 1)])
def test_many_unreadable_folders_are_reported_as_their_root(tmp_path, count, expected) -> None:
    folders = [str(tmp_path / f"cloud-{number}") for number in range(count)]
    reported = _recent_files_scan._brief(folders, [tmp_path, tmp_path / "other"])
    assert len(reported) == expected
    assert reported == (folders if count <= 10 else [str(tmp_path)])


def test_a_stopped_walk_answers_with_what_it_has_seen(monkeypatch, tmp_path) -> None:
    (tmp_path / "slow").mkdir()
    (tmp_path / "report.txt").touch()
    read = _recent_files_scan._list_folder
    release = threading.Event()

    def slow(folder):
        if os.path.samestat(os.fstat(folder), (tmp_path / "slow").stat()):
            signal.raise_signal(signal.SIGTERM)
            release.wait(5)
        return read(folder)

    monkeypatch.setattr(_recent_files_scan, "_list_folder", slow)
    previous = signal.signal(signal.SIGTERM, _recent_files_scan._stop)
    try:
        assert [path for _, path in _recent_files_scan._scan(tmp_path)] == [str(tmp_path / "report.txt"), str(tmp_path)]
    finally:
        signal.signal(signal.SIGTERM, previous)
        release.set()


def test_search_finds_names_the_way_the_old_walk_did(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "allowed").resolve()
    for folder in ("Reports", ".reports", "a/b"):
        (root / folder).mkdir(parents=True)
    for name in ("a/b/REPORT \"q1\".txt", ".report", ".reports/report.txt", "other.txt"):
        (root / name).touch()
    (root / "report-link").symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setattr(tools, "_bridge", lambda: FilesBridge((root,)))

    result = tools.files_search_files("report")

    assert {entry.path.removeprefix(f"{root}/") for entry in result.entries} == {"Reports", ".report", "report-link", 'a/b/REPORT "q1".txt'}
    assert result.skipped_roots == []


@pytest.mark.parametrize(("limit", "names", "skipped"), [(2, ["one.txt", "two.txt"], []), (5, ["walked.txt", "one.txt", "two.txt"], ["timeout"])])
def test_search_uses_spotlight_when_the_walk_is_too_slow(monkeypatch, tmp_path, limit, names, skipped) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path.resolve() / "allowed"
    (root / ".cache").mkdir(parents=True)
    for name in ("one.txt", "two.txt", "walked.txt", ".cache/four.txt"):
        (root / name).touch()
    bridge = FilesBridge((root,))
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=f"{root}/one.txt\0{root}/two.txt\0{root}/.cache/four.txt\0{tmp_path}/five.txt\0".encode())

    def walk(arguments, seconds):
        assert seconds() == (0 if limit == 2 else 3)
        return f'{json.dumps(str(root / "walked.txt"))}\n"{root}/half', False

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(bridge, "_walk", walk)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    result = tools.files_search_files(".TXT", limit=limit)

    assert [entry.name for entry in result.entries] == names
    assert [item.reason for item in result.skipped_roots] == skipped
    assert commands[0][:4] == ["/usr/bin/mdfind", "-0", "-onlyin", str(root)]


def test_search_finds_accented_names_as_mac_apps_store_them(monkeypatch, tmp_path) -> None:
    root = tmp_path.resolve()
    stored = "Re\u0301sume\u0301.txt"
    (root / stored).touch()
    bridge = FilesBridge((root,))

    assert [[entry.name for entry in bridge.search_files(query)[0]] for query in ("r\u00e9sum\u00e9", stored)] == [[stored], [stored]]
    monkeypatch.setattr(subprocess, "run", lambda command, **_: subprocess.CompletedProcess(command, 0, stdout=f"{root}/{stored}\0".encode()))
    assert bridge._spotlight_names(root, "r\u00e9sum\u00e9") == [f"{root}/{stored}"]


def test_spotlight_search_text_cannot_change_the_query(monkeypatch, tmp_path) -> None:
    queries = []

    def run(command, **kwargs):
        queries.append(command[-1])
        return subprocess.CompletedProcess(command, 0, stdout=b"")

    monkeypatch.setattr(subprocess, "run", run)
    FilesBridge((tmp_path,))._spotlight_names(tmp_path, '" || kMDItemFSName == "*\\')
    assert queries == [r'''kMDItemFSName == "*\" || kMDItemFSName == \"\*\\*"c''']


@pytest.mark.parametrize("limit", [0, -1])
def test_search_files_returns_nothing_for_a_non_positive_limit(monkeypatch, tmp_path, limit) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "allowed").resolve()
    root.mkdir()
    (root / "report.txt").write_text("test")

    assert FilesBridge((root,)).search_files("report", limit=limit) == ([], [])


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
    state = SimpleNamespace(root=root, indexed=[f"{root}/{name}" for name in paths] + [str(outside / "c.txt")], walk=None, walk_seconds=[])
    bridge = FilesBridge((root,))

    def run(command, **kwargs):
        assert command[:4] == ["/usr/bin/mdfind", "-0", "-onlyin", str(root)]
        return subprocess.CompletedProcess(command, 0, stdout="".join(f"{path}\0" for path in state.indexed).encode())

    def walk(_arguments, seconds):
        state.walk_seconds.append(seconds())
        return json.dumps(state.walk or [(-1, str(root))]), True

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(bridge, "_walk", walk)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    return state


def test_recent_files_uses_spotlight_when_the_walk_is_too_slow(spotlight) -> None:
    result = tools.files_recent_files(limit=2)

    assert [entry.name for entry in result.entries] == ["new.txt", "old.txt"]
    assert spotlight.walk_seconds == [1]
    # Spotlight may not index every folder, so an unfinished walk is always reported.
    assert [(item.path, item.reason) for item in result.skipped_roots] == [(str(spotlight.root), "timeout")]


def test_one_scan_gives_the_same_recent_files_and_locations_as_two(spotlight) -> None:
    apart = (tools.files_recent_resource(), tools.files_recent_locations_resource())
    spotlight.walk_seconds.clear()

    assert tools.recent_files_and_locations() == apart
    assert len(spotlight.walk_seconds) == 1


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
    assert spotlight.walk_seconds == [8]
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


def test_a_stop_outside_the_walk_ends_like_a_timeout_and_not_like_a_failure(tmp_path) -> None:
    # The time limit can hit just before the walk starts or just after it ends.
    source = _recent_files_scan.__file__
    program = (
        "import importlib.util, os, signal, sys\n"
        "spec = importlib.util.spec_from_file_location('scan', sys.argv[1])\n"
        "scan = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(scan)\n"
        "def late(*_):\n"
        "    print('\"found\"', flush=True)\n"
        "    os.kill(os.getpid(), signal.SIGTERM)\n"
        "scan._search = late\n"
        "scan._main(['search', 'x', '1', sys.argv[2]])\n"
    )
    result = subprocess.run([sys.executable, "-c", program, source, str(tmp_path)], capture_output=True, text=True, timeout=30)
    assert (result.returncode, result.stdout, result.stderr) == (-signal.SIGTERM, '"found"\n', "")


@pytest.mark.skipif(sys.platform != "darwin", reason="Finder tags require macOS")
def test_tag_changes_start_no_process_and_xattr_agrees(monkeypatch, tmp_path) -> None:
    target = tmp_path / "Résumé 1.txt"
    target.touch()
    bridge = FilesBridge((tmp_path,))
    name = "com.apple.metadata:_kMDItemUserTags"
    many = [f"Tag {number}" for number in range(400)]
    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "Popen", lambda *args, **kwargs: pytest.fail("started a process"))
        assert bridge.get_tags(str(target))[1] == []
        assert bridge.set_tags(str(target), ["Work", "Été", "Work"])[1] == ["Work", "Été"]
        assert bridge.add_tags(str(target), many)[1] == ["Work", "Été", *many]
        assert bridge.remove_tags(str(target), many)[1] == ["Work", "Été"]
    stored = subprocess.check_output(["/usr/bin/xattr", "-px", name, str(target)], text=True)
    assert plistlib.loads(bytes.fromhex(stored)) == ["Work", "Été"]
    assert bridge.set_tags(str(target), [])[1] == []
    assert bridge.set_tags(str(target), [])[1] == []
    assert name not in subprocess.check_output(["/usr/bin/xattr", str(target)], text=True)


@pytest.mark.skipif(sys.platform != "darwin", reason="Finder tags require macOS")
def test_tag_change_that_macos_refuses_is_an_error(tmp_path) -> None:
    target = tmp_path / "read-only.txt"
    target.touch()
    target.chmod(0o444)
    with pytest.raises(FilesBridgeError) as failure:
        FilesBridge((tmp_path,)).set_tags(str(target), ["Work"])
    assert failure.value.error_code == "COMMAND_FAILED" and "Permission denied" in failure.value.message
