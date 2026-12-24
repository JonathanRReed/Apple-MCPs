"""Saving attachments, with Mail replaced by a bridge that writes made-up files."""

import ctypes
import os
import stat
import sys
from pathlib import Path

import pytest

from apple_mail_mcp import mail_bridge
from apple_mail_mcp.config import Settings
from apple_mail_mcp.mail_bridge import AppleMailBridge, MailScriptTimeoutError, encode_message_id, safe_file_name
from apple_mail_mcp.models import SafetyProfile
from apple_mail_mcp.tools import mail_save_attachments

MESSAGE_ID = encode_message_id("Work", "INBOX", "42")


@pytest.fixture
def root(tmp_path) -> Path:
    folder = tmp_path.resolve() / "allowed"
    folder.mkdir()
    return folder


def settings(root: Path | None, profile: SafetyProfile = SafetyProfile.SAFE_MANAGE) -> Settings:
    return Settings(safety_profile=profile, allowed_attachment_root=root)


def bridge_with(monkeypatch, *files: tuple[str, bytes | None]) -> AppleMailBridge:
    """A bridge whose message holds these attachments. Mail fails to save one that has no content."""
    bridge = AppleMailBridge()
    names = "\x1d".join(name.replace("\\", "\\\\") for name, _ in files)

    def run_script(script: str, args: list[str]) -> str:
        if script == "get_message.applescript":
            return "\x1f".join(["Work", "INBOX", "42", "Hi", "a@example.com", "", "", "date", "true", "Body", names, "100", "false", "", ""])
        assert (script, args[:3]) == ("save_attachments.applescript", ["Work", "INBOX", "42"])
        rows = []
        for index in args[4:]:
            content = files[int(index) - 1][1]
            if content is None:
                rows.append(f"{index}\x1fNot downloaded.")
                continue
            Path(args[3], index, "attachment").write_bytes(content)
            rows.append(f"{index}\x1f")
        return "\x1e".join(rows)

    monkeypatch.setattr(bridge, "_run_script", run_script)
    return bridge


def test_attachments_are_saved_with_name_path_and_size(monkeypatch, root) -> None:
    result = mail_save_attachments(MESSAGE_ID, bridge=bridge_with(monkeypatch, ("a.pdf", b"one"), ("b.txt", b"three")), settings=settings(root))

    assert [(item.name, item.path, item.size_bytes) for item in result.saved] == [("a.pdf", str(root / "a.pdf"), 3), ("b.txt", str(root / "b.txt"), 5)]
    assert (root / "b.txt").read_bytes() == b"three"
    assert (result.count, result.failed) == (2, [])
    assert sorted(path.name for path in root.iterdir()) == ["a.pdf", "b.txt"]


def test_only_the_named_attachments_are_saved_into_the_chosen_subfolder(monkeypatch, root) -> None:
    (root / "sub").mkdir()
    bridge = bridge_with(monkeypatch, ("a.pdf", b"one"), ("b.txt", b"two"))

    result = mail_save_attachments(MESSAGE_ID, names=["b.txt"], folder=str(root / "sub"), bridge=bridge, settings=settings(root))
    assert [item.path for item in result.saved] == [str(root / "sub" / "b.txt")]

    unknown = mail_save_attachments(MESSAGE_ID, names=["c.txt"], bridge=bridge, settings=settings(root))
    assert unknown.error_code == "INVALID_INPUT" and "a.pdf" in unknown.suggestion


def test_an_existing_file_or_symlink_is_never_written(monkeypatch, root, tmp_path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    (root / "report.tar.gz").write_text("keep")
    (root / "link.txt").symlink_to(outside)
    (root / "dangling.txt").symlink_to(tmp_path / "missing.txt")
    bridge = bridge_with(monkeypatch, ("report.tar.gz", b"new"), ("link.txt", b"new"), ("dangling.txt", b"new"))

    result = mail_save_attachments(MESSAGE_ID, bridge=bridge, settings=settings(root))

    assert [Path(item.path).name for item in result.saved] == ["report.tar (2).gz", "link (2).txt", "dangling (2).txt"]
    assert (root / "report.tar.gz").read_text() == outside.read_text() == "keep"
    assert not (tmp_path / "missing.txt").exists()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "_.._etc_passwd"),
        ("/etc/hosts", "_etc_hosts"),
        ("..", "attachment"),
        (".zshrc", "zshrc"),
        ("a\x00b\nc.txt", "abc.txt"),
        ("C:\\new.txt", "C__new.txt"),
        ("invoice\u202efdp.command", "invoicefdp.command"),
        ("invoice.pdf" + " " * 80 + ".command", "invoice.pdf .command"),
        ("invoice.pdf.command\u200b", "invoice.pdf.command"),
        ("photo\uff0ejpg.app", "photo\uff0ejpg.app"),
        ("caf\u00e9 \U0001f600.png", "caf\u00e9 \U0001f600.png"),
        ("", "attachment"),
    ],
)
def test_names_are_made_safe_and_keep_their_real_extension(name, expected) -> None:
    assert safe_file_name(name) == expected


def test_a_long_name_is_shortened_before_its_extension() -> None:
    name = safe_file_name("\u00e9" * 400 + ".pdf.command")

    assert len(name.encode()) <= 200 and name.endswith(".command")


def test_a_saved_file_is_quarantined_and_cannot_be_run(monkeypatch, root) -> None:
    result = mail_save_attachments(MESSAGE_ID, bridge=bridge_with(monkeypatch, ("run.command", b"#!/bin/sh")), settings=settings(root))

    path = result.saved[0].path
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    if sys.platform == "darwin":
        size = ctypes.CDLL(None).getxattr(os.fsencode(path), b"com.apple.quarantine", None, 0, 0, 0)
        assert size > 0


def test_what_mail_could_not_save_is_reported(monkeypatch, root) -> None:
    result = mail_save_attachments(MESSAGE_ID, bridge=bridge_with(monkeypatch, ("a.pdf", None), ("b.txt", b"two")), settings=settings(root))
    assert [item.name for item in result.saved] == ["b.txt"]
    assert [(item.name, item.reason) for item in result.failed] == [("a.pdf", "Not downloaded.")]

    nothing = mail_save_attachments(MESSAGE_ID, bridge=bridge_with(monkeypatch, ("a.pdf", None)), settings=settings(root))
    assert nothing.error_code == "ATTACHMENT_SAVE_FAILED" and "Not downloaded." in nothing.message


def test_a_timeout_saves_nothing(monkeypatch, root) -> None:
    bridge = bridge_with(monkeypatch, ("a.pdf", b"one"))
    run_script = bridge._run_script

    def timing_out(script: str, args: list[str]) -> str:
        if script == "save_attachments.applescript":
            raise MailScriptTimeoutError("timed out")
        return run_script(script, args)

    monkeypatch.setattr(bridge, "_run_script", timing_out)

    assert mail_save_attachments(MESSAGE_ID, bridge=bridge, settings=settings(root)).error_code == "ATTACHMENT_SAVE_FAILED"
    assert list(root.iterdir()) == []


def test_a_failed_write_leaves_no_partial_file(monkeypatch, root) -> None:
    def full_disk(*args) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(mail_bridge, "copyfileobj", full_disk)
    result = mail_save_attachments(MESSAGE_ID, bridge=bridge_with(monkeypatch, ("a.pdf", b"one")), settings=settings(root))

    assert "No space left" in result.message
    assert list(root.iterdir()) == []


@pytest.mark.parametrize("escape", ["../private", "link", "missing", "file.txt", "relative"])
def test_a_folder_outside_the_allowed_one_is_refused_before_mail(monkeypatch, root, escape) -> None:
    (root.parent / "private").mkdir()
    (root / "link").symlink_to(root.parent / "private")
    (root / "file.txt").touch()
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda *args: pytest.fail("Mail was reached"))

    result = mail_save_attachments(MESSAGE_ID, folder=escape if escape == "relative" else f"{root}/{escape}", bridge=bridge, settings=settings(root))

    assert result.error_code == "INVALID_INPUT" and str(root) in result.suggestion


@pytest.mark.parametrize(("chosen", "folder", "allowed"), [
    ("", ".ssh", False),
    ("", "Documents/.git/hooks", False),
    ("", "Library/LaunchAgents", False),
    ("", "library/launchagents", False),
    ("Library", "Library/LaunchAgents", False),
    ("", "Downloads", True),
    ("", "Library/Mobile Documents/com~apple~CloudDocs/Mail", True),
    (".mail-files", ".mail-files/2026", True),
    ("Library/Mail Files", "Library/Mail Files/2026", True),
])
def test_a_broad_root_does_not_open_hidden_folders_or_library(monkeypatch, root, chosen, folder, allowed) -> None:
    monkeypatch.setenv("HOME", str(root))
    (root / folder).mkdir(parents=True, exist_ok=True)
    bridge = bridge_with(monkeypatch, ("authorized_keys", b"key"))

    result = mail_save_attachments(MESSAGE_ID, folder=str(root / folder), bridge=bridge, settings=settings(root / chosen))

    assert [path.name for path in (root / folder).iterdir()] == (["authorized_keys"] if allowed else [])
    assert allowed or (result.error_code == "INVALID_INPUT" and "Downloads" in result.suggestion)


@pytest.mark.parametrize("configured", [None, Path("/"), Path("/nonexistent-folder")])
def test_without_a_usable_allowed_folder_the_setting_is_named(monkeypatch, configured) -> None:
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda *args: pytest.fail("Mail was reached"))

    result = mail_save_attachments(MESSAGE_ID, bridge=bridge, settings=settings(configured))

    assert result.ok is False
    assert "APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT" in result.suggestion and "Mail attachment folder" in result.suggestion


def test_read_only_mode_saves_nothing(monkeypatch, root) -> None:
    bridge = AppleMailBridge()
    monkeypatch.setattr(bridge, "_run_script", lambda *args: pytest.fail("Mail was reached"))

    result = mail_save_attachments(MESSAGE_ID, bridge=bridge, settings=settings(root, SafetyProfile.SAFE_READONLY))

    assert result.error_code == "SAFETY_POLICY_BLOCK"
