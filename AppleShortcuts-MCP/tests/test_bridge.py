import os
import subprocess
from pathlib import Path
from threading import Barrier

import pytest

from apple_shortcuts_mcp.shortcuts_bridge import ShortcutsBridge, ShortcutsBridgeError


class Completed:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_parse_shortcuts_and_folders(monkeypatch) -> None:
    bridge = ShortcutsBridge(shortcuts_command="shortcuts", timeout_seconds=5)

    def fake_run_cli(args):
        key = tuple(args)
        if key == ("list", "--show-identifiers"):
            return Completed(
                0,
                "Open Trunk (9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D)\nStart Car (29B15189-C4FC-4823-89AE-45617D461CBA)\n",
            )
        if key == ("list", "--folders"):
            return Completed(0, "Home\nCar\n")
        if key == ("list", "--show-identifiers", "--folder-name=Home"):
            return Completed(0, "Open Trunk (9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D)\n")
        if key == ("list", "--show-identifiers", "--folder-name=Car"):
            return Completed(0, "Start Car (29B15189-C4FC-4823-89AE-45617D461CBA)\n")
        raise AssertionError(f"Unexpected args: {args}")

    monkeypatch.setattr(bridge, "_run_cli", fake_run_cli)

    shortcuts = bridge.list_shortcuts()
    folders = bridge.list_folders()

    assert shortcuts[0].name == "Open Trunk"
    assert shortcuts[0].identifier == "9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D"
    assert folders[0].folder_name == "Home"
    assert folders[0].shortcut_count == 1


def test_list_folders_counts_folders_at_the_same_time_and_in_order(monkeypatch) -> None:
    bridge = ShortcutsBridge(shortcuts_command="shortcuts", timeout_seconds=5)
    # Each count waits for the other two, so counting one after another breaks the barrier.
    together = Barrier(3, timeout=5)

    def fake_run_cli(args):
        if args == ["list", "--folders"]:
            return Completed(0, "One\nTwo\nNone\n")
        together.wait()
        return Completed(0, {"One": "a\n", "Two": "a\nb\n", "None": ""}[args[-1].removeprefix("--folder-name=")])

    monkeypatch.setattr(bridge, "_run_cli", fake_run_cli)

    assert [(item.folder_name, item.shortcut_count) for item in bridge.list_folders()] == [("One", 1), ("Two", 2), ("None", 0)]


def test_run_shortcut_maps_failure(monkeypatch, tmp_path) -> None:
    bridge = ShortcutsBridge(shortcuts_command="shortcuts", timeout_seconds=5, allowed_roots=(tmp_path,))
    input_file = tmp_path / "input.txt"
    input_file.write_text("x")

    monkeypatch.setattr(
        bridge,
        "resolve_shortcut",
        lambda value: __import__("apple_shortcuts_mcp.models", fromlist=["ShortcutInfo"]).ShortcutInfo(
            name=value, identifier="9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D"
        ),
    )
    monkeypatch.setattr(bridge, "cli_available", lambda: True)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: Completed(1, "", "Error: The input of the shortcut could not be processed."))

    try:
        bridge.run_shortcut("Open Trunk", input_paths=[str(input_file)])
    except ShortcutsBridgeError as exc:
        assert exc.error_code == "SHORTCUT_INPUT_FAILED"
    else:
        raise AssertionError("Expected ShortcutsBridgeError")


def test_run_shortcut_passes_input_text(monkeypatch) -> None:
    bridge = ShortcutsBridge(shortcuts_command="shortcuts", timeout_seconds=5)
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        bridge,
        "resolve_shortcut",
        lambda value: __import__("apple_shortcuts_mcp.models", fromlist=["ShortcutInfo"]).ShortcutInfo(
            name=value, identifier="9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D"
        ),
    )

    def fake_run_cli(args, input_data=None):
        captured["args"] = args
        captured["input_data"] = input_data
        return Completed(0, "done", "")

    monkeypatch.setattr(bridge, "_run_cli", fake_run_cli)

    result = bridge.run_shortcut("Open Trunk", input_text="hello from stdin")

    assert result.exit_code == 0
    assert captured["args"] == ["run", "--", "9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D"]
    assert captured["input_data"] == "hello from stdin"


def test_run_shortcut_confines_paths(monkeypatch, tmp_path) -> None:
    bridge = ShortcutsBridge(shortcuts_command="shortcuts", timeout_seconds=5, allowed_roots=(tmp_path,))
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        bridge,
        "resolve_shortcut",
        lambda value: __import__("apple_shortcuts_mcp.models", fromlist=["ShortcutInfo"]).ShortcutInfo(name=value),
    )

    def fake_run_cli(args, input_data=None):
        captured["args"] = args
        return Completed(0, "", "")

    monkeypatch.setattr(bridge, "_run_cli", fake_run_cli)
    existing = tmp_path / "existing.txt"
    existing.write_text("keep")
    escape = tmp_path / "escape"
    escape.symlink_to("/etc")
    hidden = tmp_path / ".hidden"
    hidden.mkdir()

    refused = [
        {"input_paths": ["/etc/hosts"]},
        {"input_paths": [str(escape / "hosts")]},
        {"input_paths": [str(hidden / "file.txt")]},
        {"input_paths": ["~/Library/Preferences/x.plist"]},
        {"output_path": "~/.zshrc"},
        {"output_path": str(existing)},
    ]
    for kwargs in refused:
        try:
            bridge.run_shortcut("-x", **kwargs)
        except ShortcutsBridgeError as exc:
            assert exc.error_code in {"PATH_NOT_ALLOWED", "OUTPUT_PATH_EXISTS"}
        else:
            raise AssertionError(f"Expected refusal for {kwargs}")
    assert "args" not in captured

    output = tmp_path / "out.txt"
    bridge.run_shortcut("-x", input_paths=[str(existing)], output_path=str(output))
    assert captured["args"][-2:] == ["--", "-x"]
    assert str(output.resolve()) in captured["args"]


def test_option_values_cannot_become_options(monkeypatch) -> None:
    bridge = ShortcutsBridge(shortcuts_command="shortcuts", timeout_seconds=5)
    calls: list[list[str]] = []
    monkeypatch.setattr(bridge, "_run_cli", lambda args, input_data=None: calls.append(args) or Completed(0, "", ""))
    monkeypatch.setattr(
        bridge,
        "resolve_shortcut",
        lambda value: __import__("apple_shortcuts_mcp.models", fromlist=["ShortcutInfo"]).ShortcutInfo(name=value),
    )

    bridge.list_shortcuts(folder_name="--folders")
    bridge.run_shortcut("Open Trunk", output_type="--input-path")

    assert calls[0] == ["list", "--show-identifiers", "--folder-name=--folders"]
    assert calls[1] == ["run", "--output-type=--input-path", "--", "Open Trunk"]


def test_library_rule_ignores_case_and_yields_to_library_roots(monkeypatch, tmp_path) -> None:
    home = Path(os.path.realpath(tmp_path))
    monkeypatch.setenv("HOME", str(home))
    workflows = home / "Library" / "Mobile Documents" / "iCloud~is~workflow~my~workflows" / "Documents"
    workflows.mkdir(parents=True)
    (home / "Library" / "Keychains").mkdir()
    bridge = ShortcutsBridge(shortcuts_command="shortcuts", timeout_seconds=5)
    bridge.allowed_roots = (home, workflows)

    for typed in ("~/LIBRARY/Keychains/login.keychain-db", "~/library/LaunchAgents/x.plist", "~/Library/Keychains/x"):
        try:
            bridge._confine_path(typed)
        except ShortcutsBridgeError as exc:
            assert exc.error_code == "PATH_NOT_ALLOWED"
        else:
            raise AssertionError(f"Expected refusal for {typed}")
    assert bridge._confine_path(str(workflows / "in.txt")) == str(workflows / "in.txt")
    try:
        bridge._confine_path(str(workflows / ".secret"))
    except ShortcutsBridgeError as exc:
        assert exc.error_code == "PATH_NOT_ALLOWED"
    else:
        raise AssertionError("Expected refusal for a hidden segment under a Library root")


def test_home_root_still_reaches_icloud_drive(monkeypatch, tmp_path) -> None:
    home = Path(os.path.realpath(tmp_path))
    monkeypatch.setenv("HOME", str(home))
    icloud = home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    icloud.mkdir(parents=True)
    bridge = ShortcutsBridge(shortcuts_command="shortcuts", timeout_seconds=5)
    bridge.allowed_roots = (home,)

    assert bridge._confine_path(str(icloud / "in.txt")) == str(icloud / "in.txt")
    try:
        bridge._confine_path("~/Library/Keychains/x")
    except ShortcutsBridgeError as exc:
        assert exc.error_code == "PATH_NOT_ALLOWED"
    else:
        raise AssertionError("Expected refusal for ~/Library outside iCloud Drive")


def _bridge_with_root(monkeypatch, root, captured):
    bridge = ShortcutsBridge(shortcuts_command="shortcuts", timeout_seconds=5, allowed_roots=(root,))
    monkeypatch.setattr(
        bridge,
        "resolve_shortcut",
        lambda value: __import__("apple_shortcuts_mcp.models", fromlist=["ShortcutInfo"]).ShortcutInfo(
            name=value, identifier="9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D"
        ),
    )

    def fake_run_cli(args, input_data=None):
        captured.append(args)
        return Completed(0, "", "")

    monkeypatch.setattr(bridge, "_run_cli", fake_run_cli)
    return bridge


def test_run_shortcut_passes_input_from_inside_an_allowed_folder(monkeypatch, tmp_path) -> None:
    root = tmp_path / "allowed"
    (root / "sub").mkdir(parents=True)
    captured: list[list[str]] = []
    bridge = _bridge_with_root(monkeypatch, root, captured)

    bridge.run_shortcut("Open Trunk", input_paths=[str(root / "sub" / ".." / "in.txt"), str(root)])

    assert captured == [["run", "--input-path", str((root / "in.txt").resolve()), "--input-path", str(root.resolve()), "--", "9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D"]]


@pytest.mark.parametrize("escape", ["outside", "dotdot", "link", "home"])
def test_run_shortcut_refuses_input_outside_allowed_folders(monkeypatch, tmp_path, escape) -> None:
    root = tmp_path / "allowed"
    private = tmp_path / "private"
    root.mkdir()
    private.mkdir()
    (private / "key").write_text("secret")
    (root / "link").symlink_to(private / "key")
    path = {
        "outside": str(private / "key"),
        "dotdot": str(root / ".." / "private" / "key"),
        "link": str(root / "link"),
        "home": "~/.ssh/id_ed25519",
    }[escape]
    captured: list[list[str]] = []
    bridge = _bridge_with_root(monkeypatch, root, captured)

    with pytest.raises(ShortcutsBridgeError) as error:
        bridge.run_shortcut("Open Trunk", input_paths=[str(root / "ok.txt"), path])

    assert error.value.error_code == "PATH_NOT_ALLOWED"
    assert "APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS" in error.value.suggestion
    assert path in error.value.message
    if escape == "link":
        assert str(private) not in error.value.message
    assert captured == []


def test_refused_output_link_does_not_say_where_it_points(monkeypatch, tmp_path) -> None:
    root = tmp_path / "allowed"
    private = tmp_path / "private"
    root.mkdir()
    private.mkdir()
    (root / "link").symlink_to(private)
    captured: list[list[str]] = []
    bridge = _bridge_with_root(monkeypatch, root, captured)

    with pytest.raises(ShortcutsBridgeError) as error:
        bridge.run_shortcut("Open Trunk", output_path=str(root / "link" / "out.txt"))

    assert error.value.error_code == "PATH_NOT_ALLOWED"
    assert str(private) not in error.value.message
    assert captured == []


@pytest.mark.parametrize("argument", ["input_paths", "output_path"])
def test_an_unusable_path_is_an_input_error_before_the_cli(monkeypatch, tmp_path, argument) -> None:
    captured: list[list[str]] = []
    bridge = _bridge_with_root(monkeypatch, tmp_path, captured)
    bad = str(tmp_path / "a\x00b")

    with pytest.raises(ShortcutsBridgeError) as error:
        bridge.run_shortcut("Open Trunk", **{argument: [bad] if argument == "input_paths" else bad})

    assert error.value.error_code == "INVALID_INPUT"
    assert captured == []


def test_run_shortcut_writes_output_inside_allowed_folder(monkeypatch, tmp_path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    captured: list[list[str]] = []
    bridge = _bridge_with_root(monkeypatch, root, captured)

    result = bridge.run_shortcut("Open Trunk", output_path=str(root / "sub" / ".." / "out.txt"))

    expected = str(root.resolve() / "out.txt")
    assert captured == [["run", "--output-path", expected, "--", "9A2D4AFE-D4B5-418E-814A-DB97BAB3BE4D"]]
    assert result.artifacts[0].path == expected


def test_run_shortcut_refuses_output_outside_allowed_folders(monkeypatch, tmp_path) -> None:
    root = tmp_path / "allowed"
    root.mkdir()
    captured: list[list[str]] = []
    bridge = _bridge_with_root(monkeypatch, root, captured)

    for path in (
        str(root) + "/",
        str(tmp_path / "allowed-extra" / "out.txt"),
    ):
        try:
            bridge.run_shortcut("Open Trunk", output_path=path)
        except ShortcutsBridgeError as exc:
            assert exc.error_code == "PATH_NOT_ALLOWED", path
        else:
            raise AssertionError(f"Expected PATH_NOT_ALLOWED for {path}")
    assert captured == []
