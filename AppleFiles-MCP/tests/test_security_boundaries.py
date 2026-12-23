"""Security boundaries of the Files server, proven against its real tool registration.

Two kinds of test live here. The mode sweep replaces the Files bridge with a
recorder and proves no write reaches it. The containment tests use the real
FilesBridge on folders under tmp_path, with ``subprocess`` replaced by a
refusing stub, so ``open``, ``xattr`` and ``find`` can never run; they prove a
refused path leaves the file system as it was.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from mcp import Client

from apple_files_mcp import tools
from apple_files_mcp.config import load_settings
from apple_files_mcp.files_bridge import FilesBridge
from apple_files_mcp.permissions import FULL_ACCESS_ACTIONS, MANAGE_ACTIONS, READ_ONLY_ACTIONS, SAFETY_ENV_VAR

UNLISTED_READ_ONLY_TOOLS = {"files_permission_guide", "files_list_prompts", "files_get_prompt", "search_tools", "get_tool_info"}
WRITE_METHODS = {"create_folder", "move_path", "open_path", "reveal_in_finder", "set_tags", "add_tags", "remove_tags", "replace_text", "delete_path"}


class BridgeReached(AssertionError):
    pass


class RecordingBridge:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append(name)
            raise BridgeReached(f"Files bridge reached: {name}")

        return method


@pytest.fixture(autouse=True)
def no_processes(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError(f"a test reached a real process: {args!r}")

    start = subprocess.Popen

    def walk_only(command, *args, **kwargs):
        # The file walk only reads folders, so it runs for real.
        return start(command, *args, **kwargs) if command[3].endswith("_recent_files_scan.py") else refuse(command)

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", walk_only)
    load_settings.cache_clear()
    yield
    load_settings.cache_clear()


def _configure(monkeypatch, mode: str) -> None:
    monkeypatch.setenv("APPLE_FILES_MCP_SAFETY_MODE", mode)
    load_settings.cache_clear()


def _mutating(tool) -> bool:
    return tool.annotations is None or tool.annotations.read_only_hint is not True


def _sweep(monkeypatch) -> tuple[RecordingBridge, dict[str, str]]:
    bridge = RecordingBridge()
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)
    outcomes: dict[str, str] = {}

    async def run() -> None:
        async with Client(tools.mcp) as client:
            for tool in (await client.list_tools()).tools:
                if _mutating(tool):
                    required = tool.input_schema.get("required", [])
                    arguments = {name: (["tag"] if name == "tags" else "/x") for name in required}
                    result = await client.call_tool(tool.name, arguments)
                    outcomes[tool.name] = json.dumps(result.structured_content, default=str)

    asyncio.run(run())
    return bridge, outcomes


def test_every_registered_tool_is_classified() -> None:
    registered = {tool.name: tool for tool in asyncio.run(tools.mcp.list_tools())}
    for name, tool in registered.items():
        if _mutating(tool):
            assert name in MANAGE_ACTIONS | FULL_ACCESS_ACTIONS, f"{name} writes but is not gated by apple_files_mcp.permissions"
        else:
            assert name in READ_ONLY_ACTIONS | UNLISTED_READ_ONLY_TOOLS, f"{name} is registered but not classified"
    assert set(registered) >= MANAGE_ACTIONS | FULL_ACCESS_ACTIONS | READ_ONLY_ACTIONS


def test_safe_readonly_reaches_no_files_write(monkeypatch) -> None:
    _configure(monkeypatch, "safe_readonly")
    bridge, outcomes = _sweep(monkeypatch)
    assert set(outcomes) == MANAGE_ACTIONS | FULL_ACCESS_ACTIONS
    assert bridge.calls == []
    for name, text in outcomes.items():
        assert "SAFETY_RESTRICTION" in text and SAFETY_ENV_VAR in text, f"{name}: {text[:300]}"


def test_safe_manage_cannot_delete_or_replace_text(monkeypatch) -> None:
    _configure(monkeypatch, "safe_manage")
    bridge, outcomes = _sweep(monkeypatch)
    for method in ("delete_path", "replace_text"):
        assert method not in bridge.calls
        assert f"{SAFETY_ENV_VAR}=full_access" in outcomes[f"files_{method}"]
    assert set(bridge.calls) >= WRITE_METHODS - {"delete_path", "replace_text"}


def test_full_access_control_reaches_delete_and_replace_text(monkeypatch) -> None:
    _configure(monkeypatch, "full_access")
    bridge, _ = _sweep(monkeypatch)
    assert {"delete_path", "replace_text"} <= set(bridge.calls)


@pytest.fixture
def layout(monkeypatch, tmp_path: Path) -> dict[str, Path]:
    """An allowed root holding links that point out of it, next to a private folder."""
    root = (tmp_path / "root").resolve()
    private = (tmp_path / "private").resolve()
    root.mkdir()
    private.mkdir()
    (private / "secret.txt").write_text("private")
    (root / "inside.txt").write_text("inside")
    (root / "file-link.txt").symlink_to(private / "secret.txt")
    (root / "dir-link").symlink_to(private, target_is_directory=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(tools, "_bridge", lambda: FilesBridge((root,)))
    return {"root": root, "private": private, "secret": private / "secret.txt"}


def _snapshot(*folders: Path) -> dict[str, tuple[bool, str | None]]:
    state: dict[str, tuple[bool, str | None]] = {}
    for folder in folders:
        for path in [folder, *folder.rglob("*")]:
            state[str(path)] = (path.is_symlink(), path.read_text() if path.is_file() and not path.is_symlink() else None)
    return state


OUTSIDE = {
    "absolute": lambda root, private: str(private / "secret.txt"),
    "dotdot": lambda root, private: f"{root}/../private/secret.txt",
    "file-symlink": lambda root, private: str(root / "file-link.txt"),
    "directory-symlink": lambda root, private: str(root / "dir-link" / "secret.txt"),
}
OUTSIDE_FOLDER = {
    "absolute": lambda root, private: str(private),
    "dotdot": lambda root, private: f"{root}/../private",
    "directory-symlink": lambda root, private: str(root / "dir-link"),
}


def _call(name: str, *args: Any) -> Any:
    result = getattr(tools, name)(*args)
    return asyncio.run(result) if asyncio.iscoroutine(result) else result


READS = ["files_read_text_file", "files_get_file_info", "files_get_tags"]
PATH_WRITES = {
    "files_open_path": lambda path: (path,),
    "files_reveal_in_finder": lambda path: (path,),
    "files_set_tags": lambda path: (path, ["Red"]),
    "files_add_tags": lambda path: (path, ["Red"]),
    "files_remove_tags": lambda path: (path, ["Red"]),
}


@pytest.mark.parametrize("spelling", sorted(OUTSIDE))
@pytest.mark.parametrize("operation", READS)
def test_reads_outside_the_root_are_refused(monkeypatch, layout, operation, spelling) -> None:
    _configure(monkeypatch, "full_access")
    result = _call(operation, OUTSIDE[spelling](layout["root"], layout["private"]))
    assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
    assert not hasattr(result, "text") and not hasattr(result, "tags")


@pytest.mark.parametrize("spelling", sorted(OUTSIDE_FOLDER))
def test_listing_and_search_base_outside_the_root_are_refused(monkeypatch, layout, spelling) -> None:
    _configure(monkeypatch, "safe_readonly")
    folder = OUTSIDE_FOLDER[spelling](layout["root"], layout["private"])
    for result in (tools.files_list_directory(folder), tools.files_search_files("secret", base_path=folder)):
        assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"


def test_search_does_not_descend_through_a_link_out_of_the_root(monkeypatch, layout) -> None:
    _configure(monkeypatch, "safe_readonly")
    result = tools.files_search_files("secret")
    assert result.ok is True
    assert all(Path(entry.path).parent == layout["root"] or layout["root"] in Path(entry.path).parents for entry in result.entries)
    assert "secret.txt" not in {entry.name for entry in result.entries}


@pytest.mark.parametrize("spelling", sorted(OUTSIDE))
@pytest.mark.parametrize("operation", sorted(PATH_WRITES))
def test_path_writes_outside_the_root_are_refused(monkeypatch, layout, operation, spelling) -> None:
    _configure(monkeypatch, "full_access")
    before = _snapshot(layout["root"], layout["private"])

    result = _call(operation, *PATH_WRITES[operation](OUTSIDE[spelling](layout["root"], layout["private"])))

    assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
    assert _snapshot(layout["root"], layout["private"]) == before


@pytest.fixture
def open_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(FilesBridge, "_run", lambda self, *command: calls.append(command) or "")
    return calls


@pytest.mark.parametrize(
    ("suffix", "directory", "mode"),
    [
        (suffix, True, 0o755)
        for suffix in (".APP", ".workflow", ".action", ".pkg", ".mpkg", ".osax", ".prefpane", ".scptd",
                       ".saver", ".sysprefex", ".sparsebundle", ".backupbundle")
    ] + [
        (suffix, False, 0o644)
        for suffix in (".command", ".tool", ".terminal", ".jar", ".inetloc", ".fileloc", ".shortcut", ".scpt", ".applescript",
                       ".wflow", ".jnlp", ".py", ".PYW", ".pyc", ".pyo",
                       ".webloc", ".url", ".ftploc", ".afploc", ".atloc", ".nslloc", ".vncloc", ".mailloc", ".newsloc",
                       ".dmg", ".udif", ".dmgpart", ".img", ".iso", ".cdr", ".dvdr", ".toast", ".sparseimage", ".asif",
                       ".mobileconfig", ".configprofile", ".provisionprofile", ".networkconnect", ".internetconnect")
    ] + [
        (suffix, False, mode)
        for suffix, mode in (("", 0o100), (".sh", 0o010), (".zsh", 0o001), (".bash", 0o100), (".csh", 0o100),
                             (".fish", 0o100), (".py", 0o100), (".rb", 0o100), (".pl", 0o100), (".js", 0o100))
    ],
)
def test_open_launchable_path_requires_full_access(monkeypatch, layout, open_calls, suffix, directory, mode) -> None:
    path = layout["root"] / f"download{suffix}"
    if directory:
        path.mkdir()
    else:
        path.touch()
    path.chmod(mode)

    _configure(monkeypatch, "safe_manage")
    denied = tools.files_open_path(str(path))
    assert denied.ok is False and denied.error.error_code == "OPEN_REQUIRES_FULL_ACCESS"
    assert str(path) in denied.error.message
    assert "can run, mount, install or connect to something" in denied.error.message
    assert "files_reveal_in_finder" in denied.error.suggestion
    assert f"{SAFETY_ENV_VAR}=full_access" in denied.error.suggestion
    assert open_calls == []

    _configure(monkeypatch, "full_access")
    assert tools.files_open_path(str(path)).opened is True
    assert open_calls == [("open", str(path))]


def test_open_checks_the_resolved_symlink_target(monkeypatch, layout, open_calls) -> None:
    target = layout["root"] / "download.command"
    target.touch()
    link = layout["root"] / "download.txt"
    link.symlink_to(target)

    _configure(monkeypatch, "safe_manage")
    denied = tools.files_open_path(str(link))
    assert denied.ok is False and denied.error.error_code == "OPEN_REQUIRES_FULL_ACCESS"
    assert str(link) in denied.error.message and str(target) not in denied.error.message
    assert open_calls == []

    _configure(monkeypatch, "full_access")
    assert tools.files_open_path(str(link)).opened is True
    assert open_calls == [("open", str(target))]


@pytest.mark.parametrize(("name", "directory"), [
    ("inside.txt", False), ("page.html", False), ("report.pdf", False), ("letter.docx", False), ("photo.png", False), ("invite.ics", False),
    ("card.vcf", False), ("archive.zip", False), ("script.sh", False), ("folder", True), ("folder.command", True), ("folder.py", True),
])
def test_open_ordinary_paths_in_safe_manage(monkeypatch, layout, open_calls, name, directory) -> None:
    _configure(monkeypatch, "safe_manage")
    path = layout["root"] / name
    if directory:
        path.mkdir()
    else:
        path.touch()
        path.chmod(0o644)

    assert tools.files_open_path(str(path)).opened is True
    assert open_calls == [("open", str(path))]


def test_create_folder_creates_missing_parents(monkeypatch, layout) -> None:
    _configure(monkeypatch, "safe_manage")
    monkeypatch.setattr(tools, "notify_resources_changed", AsyncMock())
    path = layout["root"] / "parent" / "nested" / "child"
    assert _call("files_create_folder", str(path), None).ok is True
    assert path.is_dir()
    assert _call("files_create_folder", str(path), None).ok is True


def test_create_folder_at_existing_file_returns_error(monkeypatch, layout) -> None:
    _configure(monkeypatch, "safe_manage")
    path = layout["root"] / "inside.txt"
    result = _call("files_create_folder", str(path), None)
    assert result.ok is False and result.error.error_code == "PATH_ALREADY_EXISTS"
    assert path.read_text() == "inside"


def test_create_folder_requires_an_existing_ancestor_inside_an_allowed_root(monkeypatch, layout) -> None:
    _configure(monkeypatch, "safe_manage")
    root = layout["private"] / "missing-root"
    monkeypatch.setattr(tools, "_bridge", lambda: FilesBridge((layout["root"], root)))

    result = _call("files_create_folder", str(root / "child"), None)
    assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
    assert not root.exists()


@pytest.mark.parametrize(
    "target",
    [
        lambda root, private: str(private / "new"),
        lambda root, private: f"{root}/../private/new",
        lambda root, private: str(root / "dir-link" / "new"),
        lambda root, private: str(root / "dir-link" / "missing" / "new"),
    ],
    ids=["absolute", "dotdot", "directory-symlink", "directory-symlink-with-missing-parent"],
)
def test_create_folder_outside_the_root_is_refused(monkeypatch, layout, target) -> None:
    _configure(monkeypatch, "full_access")
    before = _snapshot(layout["root"], layout["private"])
    result = _call("files_create_folder", target(layout["root"], layout["private"]), None)
    assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
    assert _snapshot(layout["root"], layout["private"]) == before


@pytest.mark.parametrize(
    ("source", "destination"),
    [
        (lambda root, private: str(private / "secret.txt"), lambda root, private: str(root / "taken.txt")),
        (lambda root, private: f"{root}/../private/secret.txt", lambda root, private: str(root / "taken.txt")),
        (lambda root, private: str(root / "dir-link" / "secret.txt"), lambda root, private: str(root / "taken.txt")),
        (lambda root, private: str(root / "inside.txt"), lambda root, private: str(private / "leaked.txt")),
        (lambda root, private: str(root / "inside.txt"), lambda root, private: f"{root}/../private/leaked.txt"),
        (lambda root, private: str(root / "inside.txt"), lambda root, private: str(root / "dir-link" / "leaked.txt")),
        (lambda root, private: str(root), lambda root, private: str(root.parent / "moved-root")),
        (lambda root, private: f"{root}/", lambda root, private: str(root / "inner")),
    ],
    ids=["source-absolute", "source-dotdot", "source-directory-symlink", "destination-absolute", "destination-dotdot", "destination-directory-symlink", "root-itself", "root-trailing-slash"],
)
def test_moves_that_leave_or_take_the_root_are_refused(monkeypatch, layout, source, destination) -> None:
    _configure(monkeypatch, "full_access")
    before = _snapshot(layout["root"], layout["private"])
    result = _call("files_move_path", source(layout["root"], layout["private"]), destination(layout["root"], layout["private"]), None)
    assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
    assert _snapshot(layout["root"], layout["private"]) == before


@pytest.mark.parametrize(
    "target",
    [
        lambda root, private: str(private / "secret.txt"),
        lambda root, private: f"{root}/../private/secret.txt",
        lambda root, private: str(root / "dir-link" / "secret.txt"),
        lambda root, private: str(root),
        lambda root, private: f"{root}/.",
    ],
    ids=["absolute", "dotdot", "directory-symlink", "root-itself", "root-dot"],
)
def test_deletes_outside_the_root_or_of_the_root_are_refused(monkeypatch, layout, target) -> None:
    _configure(monkeypatch, "full_access")
    before = _snapshot(layout["root"], layout["private"])
    result = _call("files_delete_path", target(layout["root"], layout["private"]), None)
    assert result.ok is False and result.error.error_code == "PATH_NOT_ALLOWED"
    assert _snapshot(layout["root"], layout["private"]) == before


def test_outside_paths_do_not_reveal_whether_they_exist(monkeypatch, layout) -> None:
    _configure(monkeypatch, "safe_readonly")
    existing = tools.files_get_file_info(str(layout["secret"]))
    missing = tools.files_get_file_info(str(layout["private"] / "missing.txt"))
    assert existing.error.error_code == missing.error.error_code == "PATH_NOT_ALLOWED"


def test_refusing_a_link_does_not_disclose_its_target(monkeypatch, layout) -> None:
    _configure(monkeypatch, "safe_readonly")
    result = tools.files_read_text_file(str(layout["root"] / "file-link.txt"))
    assert result.error.error_code == "PATH_NOT_ALLOWED"
    assert str(layout["private"]) not in result.error.message


@pytest.mark.parametrize("spelling", sorted(OUTSIDE))
def test_recent_files_checks_scope_before_reading_candidate_metadata(monkeypatch, layout, spelling) -> None:
    _configure(monkeypatch, "safe_readonly")
    root, private = layout["root"], layout["private"]
    bridge = tools._bridge()
    inside = root / "inside.txt"

    def scan(_arguments, _seconds):
        return json.dumps([(2, OUTSIDE[spelling](root, private)), (1, str(inside))]), True

    entry = bridge._entry

    def checked_entry(path):
        assert path == inside
        return entry(path)

    monkeypatch.setattr(bridge, "_walk", scan)
    monkeypatch.setattr(bridge, "_entry", checked_entry)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    result = tools.files_recent_files()
    assert result.ok is True
    assert [item.path for item in result.entries] == [str(inside)]


@pytest.mark.parametrize("spelling", sorted(OUTSIDE_FOLDER))
def test_recent_locations_checks_scope_before_reading_parent_metadata(monkeypatch, layout, spelling) -> None:
    _configure(monkeypatch, "safe_readonly")
    root, private = layout["root"], layout["private"]
    bridge = tools._bridge()
    inside = bridge.file_info(str(root / "inside.txt"))
    invalid = inside.model_copy(update={"parent": OUTSIDE_FOLDER[spelling](root, private)})
    entry = bridge._entry

    def checked_entry(path):
        assert path == root
        return entry(path)

    monkeypatch.setattr(bridge, "recent_files", lambda limit: ([invalid, inside], []))
    monkeypatch.setattr(bridge, "_entry", checked_entry)
    monkeypatch.setattr(tools, "_bridge", lambda: bridge)

    result = tools.files_list_recent_locations()
    assert result.ok is True
    assert [item.path for item in result.locations] == [str(root)]


def test_listing_order_does_not_depend_on_where_a_link_points(tmp_path) -> None:
    root = tmp_path / "root"
    private = tmp_path / "private"
    (root / "zeta").mkdir(parents=True)
    private.mkdir()
    (root / "notes.txt").write_text("x")
    (root / "alpha-link").symlink_to(private)

    bridge = FilesBridge((root,))
    with_target = [entry.name for entry in bridge.list_directory(str(root))[0]]
    private.rmdir()
    without_target = [entry.name for entry in bridge.list_directory(str(root))[0]]

    assert with_target == without_target == ["zeta", "alpha-link", "notes.txt"]


@pytest.mark.parametrize(("limit", "names"), [(None, ["b", "a.txt", "C.txt"]), (2, ["b", "a.txt"]), (0, []), (-1, []), (9, ["b", "a.txt", "C.txt"])])
def test_listing_limit_keeps_the_order_and_reports_the_total(monkeypatch, tmp_path, limit, names) -> None:
    root = tmp_path.resolve() / "root"
    (root / "b").mkdir(parents=True)
    for name in ("C.txt", "a.txt"):
        (root / name).touch()
    monkeypatch.setattr(tools, "_bridge", lambda: FilesBridge((root,)))

    result = tools.files_list_directory(str(root), limit=limit)

    assert ([entry.name for entry in result.entries], result.count, result.total) == (names, len(names), 3)
