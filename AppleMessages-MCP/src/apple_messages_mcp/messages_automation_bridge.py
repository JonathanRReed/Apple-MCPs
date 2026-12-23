from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Required, TypedDict

from apple_mcp_common.apple_events import AppleEventFailure, classify_apple_event_error
from apple_mcp_common.safety import how_to_set
from apple_messages_mcp.config import ALLOWED_ROOTS_ENV_VAR

_ALLOWED_ROOTS_TITLE = "Folders Messages may send files from"


class SendResult(TypedDict, total=False):
    """Fields a send reports back; validated into models.SendResponse."""

    sent: Required[bool]
    recipient: str
    chat_id: str
    file_path: str
    text: str | None
    service_name: str | None


class MessagesAutomationBridgeError(Exception):
    def __init__(
        self, error_code: str, message: str, suggestion: str | None = None, *, apple_event_failure: AppleEventFailure | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.suggestion = suggestion
        self.apple_event_failure = apple_event_failure

    @property
    def send_outcome_unknown(self) -> bool:
        return self.error_code in _UNCERTAIN_SEND_CODES or (
            self.apple_event_failure is not None and self.apple_event_failure.kind == "timeout"
        )


# Messages' AppleScript "service type" enumerators on macOS 15+ (sdef: SMS, iMessage, RCS).
SERVICE_NAMES = {"imessage": "iMessage", "sms": "SMS", "rcs": "RCS"}
DEFAULT_SERVICE = "iMessage"
_NO_ACCOUNT_ERROR_NUMBER = 9001
# `send` returns before a file is transferred, so a send waits this long for
# Messages to report how the transfer ended.
_TRANSFER_WAIT_SECONDS = 20
_TRANSFER_POLL_SECONDS = 1
_UNCERTAIN_SEND_CODES = frozenset({"SEND_STATUS_UNKNOWN", "AUTOMATION_TIMEOUT"})
# Messages' scripting dictionary gained the RCS service type in macOS 15.
_RCS_MIN_MACOS = 15
_ENABLE_FORWARDING = (
    "turn on Text Message Forwarding for this Mac on the iPhone (Settings > Apps > Messages > Text Message Forwarding)"
)


def normalize_service_name(service_name: str | None) -> str | None:
    """Return the canonical service name, None when unset, or raise for unknown values."""
    if service_name is None or not service_name.strip():
        return None
    canonical = SERVICE_NAMES.get(service_name.strip().lower())
    if canonical is None:
        raise MessagesAutomationBridgeError(
            "INVALID_INPUT",
            f"Unsupported service_name '{service_name}'.",
            "Use iMessage, SMS or RCS, or omit service_name to send as iMessage.",
        )
    return canonical


def _macos_major_version() -> int | None:
    """Major macOS version, or None when unknown (non-macOS, or the 10.16 compatibility shim)."""
    release = platform.mac_ver()[0]
    try:
        parts = [int(part) for part in release.split(".")[:2]]
    except ValueError:
        return None
    if not parts or parts[:2] == [10, 16]:
        return None
    return parts[0]


def _rcs_scriptable() -> bool:
    """False only when this Mac is known to predate RCS in Messages' scripting dictionary."""
    major = _macos_major_version()
    return major is None or major >= _RCS_MIN_MACOS


class MessagesAutomationBridge:
    def __init__(self, allowed_roots: tuple[Path, ...] = ()) -> None:
        self.allowed_roots = allowed_roots

    def automation_access_diagnostic(self) -> tuple[bool, MessagesAutomationBridgeError | None]:
        try:
            # NSRunningApplication queries Launch Services without Apple Events.
            running = self._run_command([
                "osascript", "-l", "JavaScript", "-e",
                'ObjC.import("AppKit"); $.NSRunningApplication.runningApplicationsWithBundleIdentifier("com.apple.MobileSMS").count > 0',
            ], timeout=5)
            if running == "false":
                return False, MessagesAutomationBridgeError(
                    "NOT_PROBED", "Messages is not running; automation access was not probed.",
                    "Use an explicit Messages operation when needed.",
                )
            if running != "true":
                raise MessagesAutomationBridgeError("AUTOMATION_FAILED", "Could not determine whether Messages is running.")
            return False, MessagesAutomationBridgeError(
                "AUTHORIZATION_UNKNOWN", "Messages is running; automation authorization has not been checked.",
                "An explicit send or reply checks authorization and may show the macOS Automation prompt.",
            )
        except MessagesAutomationBridgeError as exc:
            return False, exc

    def send_message(
        self, recipient: str, text: str, service_name: str | None = None, *, services: list[str] | None = None
    ) -> SendResult:
        """Send to one recipient over the first available of ``services``.

        ``service_name`` picks one service explicitly (iMessage, SMS or RCS);
        ``services`` is an ordered preference list for callers that infer the
        service (e.g. replying in an SMS/RCS thread). Neither keeps the
        previous behaviour: iMessage.
        """
        if not recipient.strip():
            raise MessagesAutomationBridgeError("INVALID_INPUT", "recipient must not be empty", "Provide an explicit iMessage address or phone number.")
        if not text.strip():
            raise MessagesAutomationBridgeError("INVALID_INPUT", "text must not be empty", "Provide a non-empty message body.")
        wanted, thread_service = self._service_preference(service_name, services)
        script = f'''
        tell application "Messages"
{self._account_selection(wanted)}
            set targetParticipant to participant "{self._escape(recipient)}" of targetAccount
            send "{self._escape(text)}" to targetParticipant
            return usedService
        end tell
        '''
        used = self._run_send_script(script, wanted, thread_service)
        return {
            "sent": True,
            "recipient": recipient,
            "text": text,
            "service_name": used,
        }

    def send_to_group(self, chat_id: str, text: str) -> SendResult:
        if not chat_id.strip():
            raise MessagesAutomationBridgeError("INVALID_INPUT", "chat_id must not be empty", "Provide a valid chat_id from conversation history.")
        if not text.strip():
            raise MessagesAutomationBridgeError("INVALID_INPUT", "text must not be empty", "Provide a non-empty message body.")

        script = f'''
        tell application "Messages"
            set targetChat to chat id "{self._escape(chat_id)}"
            send "{self._escape(text)}" to targetChat
        end tell
        '''
        self._run_script(script)
        return {
            "sent": True,
            "chat_id": chat_id,
            "text": text,
        }

    def send_attachment(
        self, recipient: str, file_path: str, text: str | None = None, service_name: str | None = None, *, approved_sha256: str | None = None
    ) -> SendResult:
        if not recipient.strip():
            raise MessagesAutomationBridgeError("INVALID_INPUT", "recipient must not be empty", "Provide an explicit iMessage address or phone number.")
        if not file_path.strip():
            raise MessagesAutomationBridgeError("INVALID_INPUT", "file_path must not be empty", "Provide a valid file path.")
        # osascript can't take a NUL, and the text goes out after the file, so
        # this has to fail before anything is sent.
        if "\0" in f"{recipient}{file_path}{text or ''}":
            raise MessagesAutomationBridgeError("INVALID_INPUT", "recipient, file_path and text must not contain a NUL character", "Remove the character and retry.")

        attachment = self.resolve_attachment(file_path)
        wanted, _ = self._service_preference(service_name, None)
        try:
            known_transfers = set(self._outgoing_transfers())
        except MessagesAutomationBridgeError as exc:
            suggestion = exc.apple_event_failure.suggestion if exc.apple_event_failure else "It is safe to retry."
            raise MessagesAutomationBridgeError(exc.error_code, f"Nothing was sent: {exc.message}", suggestion) from exc
        staged = self._stage_attachment(attachment)
        if approved_sha256 is not None:
            try:
                changed = self.attachment_fingerprint(staged)[1] != approved_sha256
            except MessagesAutomationBridgeError:
                shutil.rmtree(staged.parent, ignore_errors=True)
                raise
            if changed:
                shutil.rmtree(staged.parent, ignore_errors=True)
                raise MessagesAutomationBridgeError(
                    "CONFIRMATION_CHANGED",
                    f"The file changed after it was approved: {attachment}. Nothing was sent.",
                    "Ask for a new confirmation.",
                )
        script = f'''
        tell application "Messages"
{self._account_selection(wanted)}
            set targetParticipant to participant "{self._escape(recipient)}" of targetAccount
            send POSIX file "{self._escape(str(staged))}" to targetParticipant
            return usedService
        end tell
        '''
        try:
            used = self._run_send_script(script, wanted, None)
            self._confirm_transfer(staged, attachment, known_transfers)
        except MessagesAutomationBridgeError as exc:
            # A send that may still be in progress may need its file, so that one stays.
            if not exc.send_outcome_unknown:
                shutil.rmtree(staged.parent, ignore_errors=True)
            raise
        if text and text.strip():
            try:
                self.send_message(recipient, text, service_name=used)
            except MessagesAutomationBridgeError as exc:
                uncertain = exc.send_outcome_unknown
                reason = exc.message.replace(" Nothing was sent.", "")
                if uncertain:
                    suggestion = "Check the conversation before sending the text again. Do not send the file again."
                elif exc.apple_event_failure:
                    suggestion = f"{exc.apple_event_failure.suggestion} Do not send the file again."
                else:
                    suggestion = "Send only the text. Do not send the file again."
                raise MessagesAutomationBridgeError(
                    exc.error_code,
                    f"The file was sent, but {'Messages did not confirm the text' if uncertain else 'the text was not'}: {reason}",
                    suggestion,
                ) from exc
        return {
            "sent": True,
            "recipient": recipient,
            "file_path": str(attachment),
            "text": text,
            "service_name": used,
        }

    def _stage_attachment(self, attachment: Path) -> Path:
        # Messages is sandboxed and can fail to read a file in a user folder,
        # so verified regular-file bytes are copied privately inside Messages'
        # own attachments folder before Messages consumes them. Each copy has
        # its own private folder to keep its file name. Staging fails closed.
        roots = self._resolved_allowed_roots()
        try:
            canonical = attachment.resolve(strict=True)
        except FileNotFoundError as exc:
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"No file at: {attachment}", "Check the path; only a single file can be sent.") from exc
        except (OSError, RuntimeError, ValueError) as exc:
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"Could not read: {attachment}", "Check the path and its folder's permissions.") from exc
        if not self._is_under_roots(canonical, roots):
            raise self._outside_roots_error(str(attachment), roots)
        try:
            attachment_stat = os.lstat(attachment)
        except OSError as exc:
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"Could not read: {attachment}", "Check the path and its folder's permissions.") from exc
        if not stat.S_ISREG(attachment_stat.st_mode):
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"No file at: {attachment}", "Check the path; only a single file can be sent.")
        if canonical != attachment:
            raise self._outside_roots_error(str(attachment), roots)

        src_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            src_fd = os.open(attachment, src_flags)
        except OSError as exc:
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"Could not read: {attachment}", "Check the path and its folder's permissions.") from exc

        folder: Path | None = None
        try:
            with os.fdopen(src_fd, "rb") as src_file:
                src_fd = -1
                src_stat = os.fstat(src_file.fileno())
                if not stat.S_ISREG(src_stat.st_mode):
                    raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"No file at: {attachment}", "Check the path; only a single file can be sent.")
                if (src_stat.st_dev, src_stat.st_ino) != (attachment_stat.st_dev, attachment_stat.st_ino):
                    raise MessagesAutomationBridgeError(
                        "STAGING_FAILED",
                        f"The attachment changed while being staged: {attachment}. Nothing was sent.",
                        "Ensure the file is not replaced during send and retry.",
                    )
                try:
                    if attachment.resolve(strict=True) != canonical:
                        raise MessagesAutomationBridgeError(
                            "STAGING_FAILED",
                            f"The attachment path changed while being staged: {attachment}. Nothing was sent.",
                            "Ensure the file and its parent folders are not modified during send and retry.",
                        )
                except OSError as exc:
                    raise MessagesAutomationBridgeError(
                        "STAGING_FAILED",
                        f"Could not verify the attachment while staging: {attachment}. Nothing was sent.",
                        "Check the file and retry.",
                    ) from exc

                home = Path.home()
                attachments_dir = home / "Library" / "Messages" / "Attachments"
                staging = attachments_dir / "apple-mcp"
                for candidate in (home / "Library", home / "Library" / "Messages", attachments_dir, staging):
                    if candidate.is_symlink():
                        raise MessagesAutomationBridgeError(
                            "STAGING_FAILED",
                            "The Messages attachment staging path is a symbolic link.",
                            "Remove the symbolic link under ~/Library/Messages/Attachments and retry.",
                        )
                try:
                    staging.mkdir(mode=0o700, exist_ok=True)
                    staging_stat = os.lstat(staging)
                    if not stat.S_ISDIR(staging_stat.st_mode):
                        raise MessagesAutomationBridgeError(
                            "STAGING_FAILED",
                            "The Messages attachment staging path is not a directory.",
                            "Remove the conflicting entry under ~/Library/Messages/Attachments and retry.",
                        )
                    os.chmod(staging, 0o700)
                    folder = Path(tempfile.mkdtemp(dir=staging))
                    os.chmod(folder, 0o700)
                except MessagesAutomationBridgeError:
                    if folder is not None:
                        shutil.rmtree(folder, ignore_errors=True)
                    raise
                except OSError as exc:
                    if folder is not None:
                        shutil.rmtree(folder, ignore_errors=True)
                    raise MessagesAutomationBridgeError(
                        "STAGING_FAILED",
                        f"Could not prepare private staging for the attachment: {attachment}. Nothing was sent.",
                        "Turn on Full Disk Access for the app running this server if it is off, verify ~/Library/Messages/Attachments exists and is writable, check free disk space, then retry.",
                    ) from exc

                name = attachment.name
                if not name or name in {".", ".."} or "/" in name or "\0" in name:
                    shutil.rmtree(folder, ignore_errors=True)
                    raise MessagesAutomationBridgeError("INVALID_INPUT", f"Unsupported attachment filename: {name!r}", "Provide a path to a regular file.")

                staged = folder / name
                dst_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                dst_fd = -1
                try:
                    dst_fd = os.open(staged, dst_flags, 0o600)
                    os.fchmod(dst_fd, 0o600)
                    with os.fdopen(dst_fd, "wb") as dst_file:
                        dst_fd = -1
                        shutil.copyfileobj(src_file, dst_file)
                    return staged
                except OSError as exc:
                    if dst_fd >= 0:
                        os.close(dst_fd)
                    shutil.rmtree(folder, ignore_errors=True)
                    raise MessagesAutomationBridgeError(
                        "STAGING_FAILED",
                        f"Could not copy the attachment into private staging: {attachment}. Nothing was sent.",
                        "Turn on Full Disk Access for the app running this server if it is off, check free disk space, then retry.",
                    ) from exc
        finally:
            if src_fd >= 0:
                os.close(src_fd)

    def _outgoing_transfers(self) -> dict[str, tuple[str, str]]:
        """Return each outgoing file transfer's name and status by id."""
        output = self._run_script('''
        tell application "Messages"
            set transferIds to id of every file transfer
            set transferNames to name of every file transfer
            set transferStates to transfer status of every file transfer
            set transferDirections to direction of every file transfer
        end tell
        set output to ""
        repeat with i from 1 to count of transferIds
            if ((item i of transferDirections) as text) is "outgoing" then
                set output to output & (item i of transferIds) & tab & (item i of transferNames) & tab & ((item i of transferStates) as text) & linefeed
            end if
        end repeat
        return output
        ''')
        transfers = {}
        # Only a linefeed ends a row; a file name can hold other line separators.
        for line in output.split("\n"):
            transfer_id, _, rest = line.partition("\t")
            name, _, status = rest.rpartition("\t")
            transfers[transfer_id] = (name, status)
        return transfers

    def _confirm_transfer(self, staged: Path, attachment: Path, known_transfers: set[str]) -> None:
        deadline = time.monotonic() + _TRANSFER_WAIT_SECONDS
        while True:
            failure = None
            try:
                transfers = self._outgoing_transfers()
            except MessagesAutomationBridgeError as exc:
                failure = exc.apple_event_failure
                transfers = {}
            # Messages exposes no path or recipient to tie a transfer to this
            # send, so a second new transfer of this name is treated as unknown.
            statuses = [status for transfer_id, (name, status) in transfers.items() if transfer_id not in known_transfers and name == staged.name]
            if statuses == ["failed"]:
                raise MessagesAutomationBridgeError(
                    "ATTACHMENT_NOT_DELIVERED",
                    f"Messages could not send the file: {attachment}. No text was sent.",
                    "Check that the file opens and that Messages is signed in, then retry.",
                )
            if statuses == ["finished"]:
                return
            if len(statuses) > 1 or time.monotonic() >= deadline:
                suggestion = "Check the conversation in Messages before sending again."
                if failure:
                    suggestion = f"{suggestion} {failure.suggestion}"
                raise MessagesAutomationBridgeError(
                    "SEND_STATUS_UNKNOWN",
                    f"Messages has not confirmed the file was sent: {attachment}. It may still go out. No text was sent.",
                    suggestion,
                )
            time.sleep(_TRANSFER_POLL_SECONDS)

    def _resolved_allowed_roots(self) -> tuple[Path, ...]:
        if not self.allowed_roots:
            raise MessagesAutomationBridgeError(
                "PATH_NOT_ALLOWED",
                f"Attachments are disabled because {ALLOWED_ROOTS_ENV_VAR} is not configured.",
                f"Attachments are off by default. To enable them, {how_to_set(ALLOWED_ROOTS_ENV_VAR, '<folder path>', _ALLOWED_ROOTS_TITLE)}.",
            )
        resolved_roots: list[Path] = []
        for root in self.allowed_roots:
            if "\0" in str(root):
                continue
            try:
                expanded = root.expanduser()
                if not expanded.is_absolute():
                    continue
                resolved = expanded.resolve(strict=True)
            except (OSError, RuntimeError, ValueError):
                continue
            if resolved == resolved.parent or not resolved.is_dir():
                continue
            resolved_roots.append(resolved)
        if not resolved_roots:
            raise MessagesAutomationBridgeError(
                "PATH_NOT_ALLOWED",
                f"Attachments are disabled because no valid folder is configured in {ALLOWED_ROOTS_ENV_VAR}.",
                f"Configure an existing dedicated folder (not '/'). To fix it, {how_to_set(ALLOWED_ROOTS_ENV_VAR, '<folder path>', _ALLOWED_ROOTS_TITLE)}.",
            )
        return tuple(resolved_roots)

    @staticmethod
    def _is_under_roots(target: Path, roots: tuple[Path, ...]) -> bool:
        return any(target != root and target.is_relative_to(root) for root in roots)

    @staticmethod
    def _outside_roots_error(path: str, roots: tuple[Path, ...]) -> MessagesAutomationBridgeError:
        folders = ", ".join(str(root) for root in roots)
        return MessagesAutomationBridgeError(
            "PATH_NOT_ALLOWED",
            f"Attachment is outside the allowed folders: {path}",
            f"Send a file inside one of these folders: {folders}. Set {ALLOWED_ROOTS_ENV_VAR} (in Claude Desktop: \"{_ALLOWED_ROOTS_TITLE}\") to change them.",
        )

    def resolve_attachment(self, path: str) -> Path:
        roots = self._resolved_allowed_roots()
        if "\0" in path:
            raise MessagesAutomationBridgeError("INVALID_INPUT", f"Could not resolve the attachment path: {path!r}", "Provide an absolute path to a file.")
        try:
            expanded = Path(path).expanduser()
        except (OSError, RuntimeError, ValueError) as exc:
            raise MessagesAutomationBridgeError("INVALID_INPUT", f"Could not resolve the attachment path: {path!r}", "Provide an absolute path to a file.") from exc
        if not expanded.is_absolute():
            raise MessagesAutomationBridgeError("INVALID_INPUT", f"Attachment path must be absolute: {path!r}", "Provide an absolute path to a file.")
        try:
            candidate = expanded.resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as exc:
            raise MessagesAutomationBridgeError("INVALID_INPUT", f"Could not resolve the attachment path: {path!r}", "Provide an absolute path to a file.") from exc
        if not self._is_under_roots(candidate, roots):
            raise self._outside_roots_error(path, roots)
        try:
            resolved = expanded.resolve(strict=True)
        except FileNotFoundError as exc:
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"No file at: {candidate}", "Check the path; only a single file can be sent.") from exc
        except (OSError, RuntimeError, ValueError) as exc:
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"Could not read: {candidate}", "Check the path and its folder's permissions.") from exc
        if not self._is_under_roots(resolved, roots):
            raise self._outside_roots_error(path, roots)
        try:
            file_stat = os.lstat(resolved)
        except OSError as exc:
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"Could not read: {resolved}", "Check the path and its folder's permissions.") from exc
        if not stat.S_ISREG(file_stat.st_mode):
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"No file at: {resolved}", "Check the path; only a single file can be sent.")
        return resolved

    @staticmethod
    def attachment_fingerprint(attachment: Path) -> tuple[int, str]:
        """Return the size and SHA-256 of a regular file, read through one descriptor."""
        try:
            descriptor = os.open(attachment, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(descriptor, "rb") as handle:
                if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                    raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"No file at: {attachment}", "Check the path; only a single file can be sent.")
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
                return handle.tell(), digest
        except OSError as exc:
            raise MessagesAutomationBridgeError("FILE_NOT_FOUND", f"Could not read: {attachment}", "Check the path and its folder's permissions.") from exc

    @staticmethod
    def _service_preference(service_name: str | None, services: list[str] | None) -> tuple[list[str], str | None]:
        """Return the ordered services to try and, when inferred from ``services``, the thread's service.

        RCS is dropped on Macs known to predate it in Messages' scripting
        dictionary (macOS < 15); if nothing is left the send is refused with
        SERVICE_UNAVAILABLE instead of failing inside AppleScript.
        """
        explicit = normalize_service_name(service_name)
        if explicit is not None:
            wanted, thread_service = [explicit], None
        else:
            preferred = [name for name in (normalize_service_name(item) for item in services or []) if name]
            wanted, thread_service = (preferred, preferred[0]) if preferred else ([DEFAULT_SERVICE], None)
        if "RCS" in wanted and not _rcs_scriptable():
            wanted = [name for name in wanted if name != "RCS"]
            if not wanted:
                requested = "This thread's last message used RCS" if thread_service else "service_name='RCS' was requested"
                raise MessagesAutomationBridgeError(
                    "SERVICE_UNAVAILABLE",
                    f"{requested}, but RCS sending needs macOS {_RCS_MIN_MACOS} or later "
                    f"and this Mac runs macOS {platform.mac_ver()[0]}. Nothing was sent.",
                    "Retry with service_name='SMS' (needs Text Message Forwarding) or service_name='iMessage'.",
                )
        return wanted, thread_service

    @staticmethod
    def _account_selection(services: list[str]) -> str:
        """AppleScript that sets targetAccount/usedService to the first enabled account of ``services``."""
        lines = ["            set targetAccount to missing value", '            set usedService to ""']
        for name in services:
            lines += [
                "            if targetAccount is missing value then",
                f"                set candidateAccounts to (every account whose service type = {name} and enabled is true)",
                "                if (count of candidateAccounts) > 0 then",
                "                    set targetAccount to item 1 of candidateAccounts",
                f'                    set usedService to "{name}"',
                "                end if",
                "            end if",
            ]
        lines.append(
            f'            if targetAccount is missing value then error "No enabled Messages account for this service" number {_NO_ACCOUNT_ERROR_NUMBER}'
        )
        return "\n".join(lines)

    def _run_send_script(self, script: str, services: list[str], thread_service: str | None) -> str:
        try:
            output = self._run_script(script)
        except MessagesAutomationBridgeError as exc:
            if exc.error_code != "AUTOMATION_FAILED":
                raise
            if f"({_NO_ACCOUNT_ERROR_NUMBER})" in exc.message:
                raise self._no_account_error(services, thread_service) from exc
            if "-2753" in exc.message and "RCS" in exc.message:
                # Older Messages dictionaries have no RCS service type, so the script
                # stops at account selection, before anything is sent.
                raise MessagesAutomationBridgeError(
                    "SERVICE_UNAVAILABLE",
                    "This Mac's Messages app has no RCS service (RCS sending needs macOS "
                    f"{_RCS_MIN_MACOS} or later). Nothing was sent.",
                    "Retry with service_name='SMS' (needs Text Message Forwarding) or service_name='iMessage'.",
                ) from exc
            raise
        return output.strip() or services[0]

    @staticmethod
    def _no_account_error(services: list[str], thread_service: str | None) -> MessagesAutomationBridgeError:
        wanted = " or ".join(services)
        carrier = any(name in {"SMS", "RCS"} for name in services)
        reason = " (Text Message Forwarding is off or this Mac is not paired with an iPhone)" if carrier else ""
        if thread_service is not None:
            message = (
                f"This thread's last message used {thread_service}, but this Mac has no enabled {wanted} "
                f"account in Messages{reason}. Nothing was sent."
            )
        elif services == [DEFAULT_SERVICE]:
            message = f"This Mac has no enabled {DEFAULT_SERVICE} account in Messages. Nothing was sent."
        else:
            message = (
                f"service_name='{services[0]}' was requested, but this Mac has no enabled {wanted} "
                f"account in Messages{reason}. Nothing was sent."
            )
        suggestion = (
            f"Retry with service_name='iMessage' to send over iMessage instead, or {_ENABLE_FORWARDING} and retry."
            if carrier
            else "Sign in to iMessage in Messages settings on this Mac, then retry."
        )
        return MessagesAutomationBridgeError("SERVICE_UNAVAILABLE", message, suggestion)

    def _run_script(self, script: str) -> str:
        return self._run_command(["osascript", "-e", script], timeout=30)

    def _run_command(self, command: list[str], *, timeout: int) -> str:
        try:
            completed = subprocess.run(command, capture_output=True, text=True, check=False, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise MessagesAutomationBridgeError(
                "AUTOMATION_TIMEOUT", "Messages automation timed out.",
                "Check Messages history before retrying a send; its delivery status may be unknown.",
            ) from exc
        except OSError as exc:
            raise MessagesAutomationBridgeError(
                "OSASCRIPT_UNAVAILABLE",
                f"Could not run 'osascript': {exc}.",
                "This server requires macOS with osascript available.",
            ) from exc
        if completed.returncode != 0:
            message = completed.stderr.strip() or completed.stdout.strip() or "Messages automation failed."
            failure = classify_apple_event_error(message, "Messages")
            if failure and failure.kind == "automation_denied":
                raise MessagesAutomationBridgeError("PERMISSION_DENIED", message, failure.suggestion, apple_event_failure=failure)
            lowered = message.lower()
            if failure is None and ("not authorized" in lowered or "-1743" in lowered):
                raise MessagesAutomationBridgeError(
                    "PERMISSION_DENIED",
                    "macOS denied automation access to Messages.",
                    "Allow automation access for the host app or terminal and retry.",
                )
            raise MessagesAutomationBridgeError(
                "AUTOMATION_FAILED", message, failure.suggestion if failure else "Inspect Messages.app state and retry.",
                apple_event_failure=failure,
            )
        return completed.stdout.strip()

    def _escape(self, value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"')
