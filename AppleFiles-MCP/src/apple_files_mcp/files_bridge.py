from __future__ import annotations

import ctypes
import errno
import heapq
import json
import os
import plistlib
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Literal

from apple_files_mcp._recent_files_scan import search_text
from apple_files_mcp.config import load_settings
from apple_files_mcp.models import FileEntry, SkippedRoot
from apple_files_mcp.permissions import SAFETY_ENV_VAR
from apple_mcp_common.atomic import rename_without_replacement
from apple_mcp_common.safety import safety_block_suggestion

_LAUNCHABLE_SUFFIXES = {
    "bundles": {
        ".app", ".workflow", ".action", ".pkg", ".mpkg", ".osax", ".prefpane", ".sysprefex", ".saver", ".scptd",
        ".sparsebundle", ".backupbundle",
    },
    "files": {
        ".command", ".tool", ".terminal", ".jar", ".jnlp", ".shortcut", ".wflow", ".scpt", ".applescript",
        # Python Launcher runs these without the executable bit.
        ".py", ".pyw", ".pyc", ".pyo",
        # Location files open whatever address they hold, including an app or a network volume.
        ".inetloc", ".fileloc", ".webloc", ".url", ".ftploc", ".afploc", ".atloc", ".nslloc", ".vncloc", ".mailloc", ".newsloc",
        # DiskImageMounter mounts these.
        ".dmg", ".udif", ".dmgpart", ".img", ".iso", ".cdr", ".dvdr", ".toast", ".sparseimage", ".asif",
        # ProfileHelper and System Settings import these.
        ".mobileconfig", ".configprofile", ".provisionprofile", ".networkconnect", ".internetconnect",
    },
    "executable_scripts": {"", ".sh", ".zsh", ".bash", ".csh", ".fish", ".rb", ".pl", ".js"},
}


@dataclass(frozen=True)
class FilesBridgeError(Exception):
    error_code: str
    message: str
    suggestion: str | None = None


def _iso_timestamp(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=UTC).isoformat().replace("+00:00", "Z")


_TAGS = b"com.apple.metadata:_kMDItemUserTags"
_NO_ATTRIBUTE = 93  # ENOATTR, which Python's errno names only on macOS.
_NO_FOLLOW = 1  # XATTR_NOFOLLOW: a link must not reveal or change the tags of a file outside the allowed roots.


@lru_cache(maxsize=1)
def _libc() -> ctypes.CDLL:
    if sys.platform != "darwin":
        raise OSError(errno.ENOTSUP, "Finder tags need macOS")
    library = ctypes.CDLL(None, use_errno=True)
    library.getxattr.restype = ctypes.c_ssize_t
    library.getxattr.argtypes = library.setxattr.argtypes = [
        ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int,
    ]
    library.removexattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int]
    return library


def _checked(result: int) -> int:
    if result < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    return result


def _read_tag_payload(path: Path) -> bytes | None:
    """The stored Finder tags, or None when the file has none."""
    name = os.fsencode(path)
    try:
        size = _checked(_libc().getxattr(name, _TAGS, None, 0, 0, _NO_FOLLOW))
        buffer = ctypes.create_string_buffer(size)
        size = _checked(_libc().getxattr(name, _TAGS, buffer, size, 0, _NO_FOLLOW))
        return buffer.raw[:size]
    except OSError as exc:
        if exc.errno == _NO_ATTRIBUTE:
            return None
        raise


def _write_tag_payload(path: Path, payload: bytes | None) -> None:
    """Store Finder tags, or remove them when payload is None."""
    name = os.fsencode(path)
    if payload is not None:
        _checked(_libc().setxattr(name, _TAGS, payload, len(payload), 0, _NO_FOLLOW))
        return
    try:
        _checked(_libc().removexattr(name, _TAGS, _NO_FOLLOW))
    except OSError as exc:
        if exc.errno != _NO_ATTRIBUTE:
            raise


class FilesBridge:
    _ICLOUD_SUFFIX = Path("Library/Mobile Documents/com~apple~CloudDocs")

    def __init__(self, allowed_roots: tuple[Path, ...]) -> None:
        self.allowed_roots = tuple(path.expanduser().resolve(strict=False) for path in allowed_roots)

    def list_allowed_roots(self) -> list[str]:
        return [str(path) for path in self.allowed_roots]

    def _icloud_root(self) -> Path | None:
        root = Path.home() / self._ICLOUD_SUFFIX
        return root if root.exists() else None

    def _is_icloud_path(self, path: Path) -> bool:
        icloud_root = Path.home() / self._ICLOUD_SUFFIX
        return path.is_relative_to(icloud_root) and icloud_root.exists()

    def _location_kind(self, path: Path) -> str:
        return "icloud" if self._is_icloud_path(path) else "local"

    def _ensure_allowed(self, path: str, *, allow_missing: Literal["leaf", "parents"] | None = None, follow_leaf: bool = True) -> Path:
        self._validate_path(path)
        candidate = Path(path).expanduser()
        if not follow_leaf and candidate.name == "..":
            raise FilesBridgeError("INVALID_INPUT", "A mutation path cannot end in '..'.")
        resolved = candidate.resolve(strict=False) if follow_leaf else candidate.parent.resolve(strict=False) / candidate.name
        if not any(resolved.is_relative_to(root) for root in self.allowed_roots):
            raise FilesBridgeError(
                "PATH_NOT_ALLOWED",
                f"Path is outside the allowed roots: {path}",
                "Use files_list_allowed_roots to find an allowed base path.",
            )
        if not allow_missing and not (resolved.exists() or (not follow_leaf and resolved.is_symlink())):
            raise FilesBridgeError("PATH_NOT_FOUND", f"Path does not exist: {resolved}", "If the folder was a guess, look for the file by name with files_search_files.")
        if allow_missing == "leaf" and not resolved.parent.exists():
            raise FilesBridgeError("PARENT_NOT_FOUND", f"Parent folder does not exist: {resolved.parent}", "Choose a destination inside an existing folder.")
        if allow_missing == "parents" and not resolved.exists():
            ancestor = next((parent for parent in resolved.parents if parent.exists()), None)
            if ancestor is None or not any(ancestor.is_relative_to(root) for root in self.allowed_roots):
                raise FilesBridgeError(
                    "PATH_NOT_ALLOWED",
                    f"Path has no existing parent inside the allowed roots: {path}",
                    "Use files_list_allowed_roots to find an allowed base path.",
                )
        return resolved

    def _entry(self, path: Path) -> FileEntry:
        metadata = path.lstat()
        is_directory = stat.S_ISDIR(metadata.st_mode)
        is_icloud = self._is_icloud_path(path)
        return FileEntry(
            path=str(path),
            name=path.name or str(path),
            parent=str(path.parent),
            is_directory=is_directory,
            size_bytes=None if is_directory else metadata.st_size,
            modified_at=_iso_timestamp(metadata.st_mtime),
            extension=path.suffix.lower() or None,
            tags=self._listed_tags(path),
            is_icloud=is_icloud,
            location_kind="icloud" if is_icloud else "local",
        )

    def _run(self, *command: str) -> str:
        try:
            result = subprocess.run(
                list(command),
                capture_output=True,
                check=True,
                text=True,
                timeout=5,
            )
        except FileNotFoundError as exc:
            raise FilesBridgeError("COMMAND_NOT_FOUND", f"Missing command: {command[0]}", "Run this server on macOS.") from exc
        except OSError as exc:
            raise FilesBridgeError("COMMAND_FAILED", f"Could not run {command[0]}: {exc}", "Run this server on macOS.") from exc
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr.strip() or exc.stdout.strip()
            raise FilesBridgeError("COMMAND_FAILED", stderr or "File system command failed.", "Retry the request.") from exc
        except subprocess.TimeoutExpired as exc:
            raise FilesBridgeError("COMMAND_TIMEOUT", f"Timed out while running {command[0]}.", "Retry the request.") from exc
        return result.stdout.strip()

    def _read_tag_attribute(self, path: Path) -> list[str]:
        try:
            payload = _read_tag_payload(path)
        except OSError as exc:
            raise FilesBridgeError("COMMAND_FAILED", f"Could not read Finder tags for {path}: {exc.strerror}", "Retry the request.") from exc
        return self._decode_tags(payload, path) if payload else []

    def _listed_tags(self, path: Path) -> list[str] | None:
        """Finder tags for a listing, or None when they could not be read."""
        try:
            return self._read_tag_attribute(path)
        except FilesBridgeError:
            return None

    @staticmethod
    def _decode_tags(payload: bytes, path: Path) -> list[str]:
        try:
            values = plistlib.loads(payload)
        except Exception as exc:
            raise FilesBridgeError("TAG_READ_FAILED", f"Could not decode Finder tags for {path}.", "Retry the request.") from exc
        if not isinstance(values, list):
            return []
        tags: list[str] = []
        for item in values:
            if not isinstance(item, str):
                continue
            visible = item.split("\n", 1)[0].strip()
            if visible and visible not in tags:
                tags.append(visible)
        return tags

    def _write_tag_attribute(self, path: Path, tags: list[str]) -> None:
        normalized = []
        seen: set[str] = set()
        for tag in tags:
            cleaned = tag.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                normalized.append(cleaned)
        payload = plistlib.dumps(normalized, fmt=plistlib.FMT_BINARY) if normalized else None
        try:
            _write_tag_payload(path, payload)
        except OSError as exc:
            raise FilesBridgeError("COMMAND_FAILED", f"Could not change Finder tags for {path}: {exc.strerror}", "Retry the request.") from exc

    def list_directory(self, path: str, limit: int | None = None) -> tuple[list[FileEntry], int]:
        """The first ``limit`` entries, folders first and then by name, and how many the folder holds."""
        directory = self._ensure_allowed(path)
        if not directory.is_dir():
            raise FilesBridgeError("NOT_A_DIRECTORY", f"Path is not a directory: {directory}", "Choose a folder path.")
        with os.scandir(directory) as scan:
            items = sorted(scan, key=lambda item: (not item.is_dir(follow_symlinks=False), item.name.lower()))
        return [self._entry(directory / item.name) for item in items[: None if limit is None else max(0, limit)]], len(items)

    def search_files(self, query: str, base_path: str | None = None, limit: int = 25) -> tuple[list[FileEntry], list[SkippedRoot]]:
        needle = search_text(query.strip())
        if not needle:
            raise FilesBridgeError("INVALID_INPUT", "query must not be empty", "Provide part of a file or folder name.")
        self._validate_path(needle)
        roots = [self._ensure_allowed(base_path)] if base_path else list(self.allowed_roots)
        if limit <= 0:
            return [], []
        found, skipped = self._search_roots(needle, roots, limit)
        entries: list[FileEntry] = []
        for path_text in dict.fromkeys(found):
            try:
                entries.append(self._entry(self._ensure_allowed(path_text, follow_leaf=False)))
            except (FilesBridgeError, OSError):
                continue
        return entries[:limit], skipped

    def _search_roots(self, needle: str, roots: list[Path], limit: int) -> tuple[list[str], list[SkippedRoot]]:
        """Matching paths, and what was not searched."""
        indexed: list[str] = []

        def seconds() -> int:
            for root in roots:
                if len(indexed) < limit:
                    indexed.extend(self._spotlight_names(root, needle))
            return 0 if len(indexed) >= limit else 3 if indexed else 8

        output, finished = self._walk(["search", needle, str(limit), *map(str, roots)], seconds)
        if len(indexed) >= limit:
            return indexed, []
        # A killed walk can leave half a line.
        results = [json.loads(line) for line in output.splitlines(keepends=True) if line.endswith("\n")]
        skipped = [SkippedRoot(path=item[0], reason=item[1]) for item in results if isinstance(item, list)]
        if not finished:
            skipped = [SkippedRoot(path=str(root), reason="timeout") for root in roots]
        return [*(item for item in results if isinstance(item, str)), *indexed], skipped

    def _spotlight_names(self, root: Path, needle: str) -> list[str]:
        escaped = "".join(f"\\{character}" if character in '\\"*?\'' else character for character in needle)
        try:
            completed = subprocess.run(
                ["/usr/bin/mdfind", "-0", "-onlyin", str(root), f'kMDItemFSName == "*{escaped}*"cd'], capture_output=True, check=True, timeout=3
            )
        except (OSError, subprocess.SubprocessError):
            return []
        paths = (os.fsdecode(raw) for raw in completed.stdout.split(b"\0"))
        # Like the walk: nothing inside a hidden folder, and no hidden folders.
        return [
            path
            for path in paths
            if path.startswith(f"{root}/")
            and "/." not in os.path.dirname(path)[len(str(root)) :]
            and needle in search_text(os.path.basename(path))
            and not (os.path.basename(path).startswith(".") and os.path.isdir(path))
        ]

    def _walk(self, arguments: list[str], seconds: Callable[[], float]) -> tuple[str, bool]:
        """Run the walk in its own process and return its output, and whether it wrote all of it.

        A walk of a large folder outlives any useful timeout. If it is still running after a
        moment, ``seconds`` asks Spotlight and decides how long the walk may take in all.
        """
        scanner = Path(__file__).with_name("_recent_files_scan.py")
        started = time.monotonic()
        try:
            process = subprocess.Popen([sys.executable, "-I", "-S", str(scanner), *arguments], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except FileNotFoundError as exc:
            raise FilesBridgeError("COMMAND_NOT_FOUND", "Missing Python executable.", "Check the server installation.") from exc
        except OSError as exc:
            raise FilesBridgeError("COMMAND_FAILED", f"Could not start the file scan: {exc}", "Retry the request.") from exc
        with process:
            try:
                output, errors = process.communicate(timeout=0.3)
            except subprocess.TimeoutExpired:
                try:
                    allowed = seconds()
                    output, errors = process.communicate(timeout=max(0.0, allowed - (time.monotonic() - started)))
                except subprocess.TimeoutExpired:
                    process.terminate()  # It answers with what it has seen so far.
                    try:
                        output, errors = process.communicate(timeout=1)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        output, errors = process.communicate()
                except BaseException:
                    process.kill()
                    raise
        if process.returncode > 0:
            raise FilesBridgeError("COMMAND_FAILED", errors.strip() or "The file scan failed.", "Retry the request.")
        return output, process.returncode == 0

    def file_info(self, path: str) -> FileEntry:
        return self._entry(self._ensure_allowed(path))

    def read_text_file(self, path: str, max_bytes: int = 100_000) -> tuple[str, bool]:
        file_path = self._ensure_allowed(path)
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= 10 * 1024 * 1024:
            raise FilesBridgeError("INVALID_INPUT", "max_bytes must be an integer between 1 and 10485760.")
        if not file_path.is_file():
            raise FilesBridgeError("NOT_A_FILE", f"Path is not a regular file: {file_path}", "Choose a text file path.")
        with file_path.open("rb") as stream:
            raw = stream.read(max_bytes + 1)
        truncated = len(raw) > max_bytes
        payload = raw[:max_bytes]
        if payload.startswith(b"%PDF-") or (b"\0" in payload and not payload.startswith((b"\xff\xfe", b"\xfe\xff"))):
            raise FilesBridgeError("NOT_TEXT", f"This is not a text file, so its contents were not read: {file_path}", "Use files_open_path to show it to the user.")
        return payload.decode("utf-8", errors="replace"), truncated

    _MAX_EDIT_BYTES = 10 * 1024 * 1024

    def replace_text(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> tuple[str, int]:
        """Replace exact UTF-8 bytes without normalizing the rest of the document."""
        if not old_text:
            raise FilesBridgeError("INVALID_INPUT", "old_text must not be empty.", "Pass the exact text to replace.")
        target = self._ensure_allowed(path, follow_leaf=False)
        if not stat.S_ISREG(target.lstat().st_mode):
            raise FilesBridgeError("NOT_A_FILE", f"Path is not a regular file: {target}", "Choose a file without a symbolic link.")
        self._ensure_not_root(target)

        # Require write access to the original even when its directory allows renames.
        with open(target, "r+b", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)) as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise FilesBridgeError("NOT_A_FILE", "Choose a regular file.")
            if info.st_nlink != 1:
                raise FilesBridgeError("MULTIPLE_LINKS", "Replacing this file would leave other hard links pointing to the old contents.")
            raw = source.read(self._MAX_EDIT_BYTES + 1)
            if len(raw) > self._MAX_EDIT_BYTES:
                raise FilesBridgeError("TOO_LARGE", "The file exceeds the 10 MiB limit.", "Edit a smaller file.")
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise FilesBridgeError("READ_FAILED", "Only UTF-8 text files can be edited.") from exc
            old, new = old_text.encode(), new_text.encode()
            count = raw.count(old)
            if count == 0:
                raise FilesBridgeError("TEXT_NOT_FOUND", "old_text does not appear in the file.", "Read the file and copy the exact text.")
            if not replace_all and raw.find(old) != raw.rfind(old):
                raise FilesBridgeError("TEXT_NOT_UNIQUE", "old_text appears more than once.", "Add surrounding text or pass replace_all=true.")
            if len(raw) + count * (len(new) - len(old)) > self._MAX_EDIT_BYTES:
                raise FilesBridgeError("TOO_LARGE", "The edited file would exceed the 10 MiB limit.", "Make a smaller edit.")
            if old == new:
                return str(target), count

            with tempfile.TemporaryDirectory(dir=target.parent, prefix=".apple-files-") as directory:
                temporary = Path(directory) / "replacement"
                with temporary.open("xb") as staged:
                    staged.write(raw.replace(old, new))
                    staged.flush()
                    self._copy_edit_metadata(source.fileno(), staged.fileno(), info)
                current = target.lstat()
                if not os.path.samestat(info, current) or info.st_ctime_ns != current.st_ctime_ns or info.st_mtime_ns != current.st_mtime_ns:
                    raise FilesBridgeError("FILE_CHANGED", "The file changed during the edit.", "Read it again before retrying.")
                os.replace(temporary, target)
        return str(target), count

    @staticmethod
    def _copy_edit_metadata(source: int, destination: int, info: os.stat_result) -> None:
        staged = os.fstat(destination)
        if (staged.st_uid, staged.st_gid) != (info.st_uid, info.st_gid):
            os.fchown(destination, info.st_uid, info.st_gid)
        os.fchmod(destination, info.st_mode & 0o777)
        if sys.platform == "darwin":
            # Preserve Finder tags, other extended attributes and the access list.
            copy = ctypes.CDLL(None, use_errno=True).fcopyfile
            copy.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
            copy.restype = ctypes.c_int
            copy_acl, copy_xattr = 1 << 0, 1 << 2  # <copyfile.h>
            if copy(source, destination, None, copy_acl | copy_xattr) != 0:
                error = ctypes.get_errno()
                raise OSError(error, os.strerror(error))

    def recent_files(self, limit: int = 25) -> tuple[list[FileEntry], list[SkippedRoot]]:
        if limit <= 0:
            return [], []
        newest_by_path: dict[str, int] = {}
        skipped_roots: list[SkippedRoot] = []
        with ThreadPoolExecutor(max_workers=max(1, len(self.allowed_roots))) as pool:
            results = list(pool.map(lambda root: self._recent_candidates(root, limit), self.allowed_roots))
        for root, (candidates, skip_reason) in zip(self.allowed_roots, results, strict=True):
            if skip_reason:
                skipped_roots.append(SkippedRoot(path=str(root), reason=skip_reason))
            for modified_ts, path_text in candidates:
                if modified_ts is None:
                    skipped_roots.append(SkippedRoot(path=path_text, reason="error"))
                    continue
                newest_by_path[path_text] = max(modified_ts, newest_by_path.get(path_text, modified_ts))
        entries: list[FileEntry] = []
        newest = heapq.nlargest(limit, ((modified_ts, path) for path, modified_ts in newest_by_path.items()))
        for _, path_text in newest:
            try:
                entries.append(self._entry(self._ensure_allowed(path_text)))
            except (FilesBridgeError, OSError):
                continue
        return entries, skipped_roots

    def _recent_candidates(self, root: Path, limit: int) -> tuple[list[tuple[int | None, str]], Literal["timeout", "error"] | None]:
        """Recent files under ``root``, and why the walk that checks them did not finish, if it did not.

        A walk of a large folder outlives any useful timeout, so Spotlight answers for it
        while the walk is still running. Spotlight says nothing about folders it does not
        index, so only a finished walk proves that no file is missing. The walk gets its
        full time when Spotlight finds too little, as it does on a volume that is not indexed.
        """
        indexed: list[tuple[int, str]] = []

        def seconds() -> int:
            indexed.extend(self._spotlight_files(root, limit))
            return 1 if len(indexed) >= limit else 8

        try:
            output, finished = self._walk(["recent", str(limit), str(root)], seconds)
        except FilesBridgeError as exc:
            if exc.error_code != "COMMAND_FAILED":
                raise
            return [*(indexed or self._spotlight_files(root, limit))], "error"
        walked: list[tuple[int | None, str]] = [(modified, path) for modified, path in json.loads(output)] if finished else []
        if finished and (not walked or walked[-1][0] != -1):
            return walked, None
        return [*walked[:-1], *indexed], "timeout"

    def _spotlight_files(self, root: Path, limit: int) -> list[tuple[int, str]]:
        files: list[tuple[int, str]] = []
        for days in (1, 7, 30, 365):
            query = f"kMDItemFSContentChangeDate >= $time.now(-{days * 86400})"
            try:
                completed = subprocess.run(["/usr/bin/mdfind", "-0", "-onlyin", str(root), query], capture_output=True, check=True, timeout=3)
            except (OSError, subprocess.SubprocessError):
                return files
            files = []
            for raw in completed.stdout.split(b"\0"):
                path = os.fsdecode(raw)
                if not path.startswith(f"{root}/") or "/." in path[len(str(root)) :]:
                    continue
                try:
                    metadata = self._ensure_allowed(path, follow_leaf=False).lstat()
                except (FilesBridgeError, OSError):
                    continue
                if stat.S_ISREG(metadata.st_mode):
                    files.append((metadata.st_mtime_ns // 1_000_000_000, path))
            if len(files) >= limit:
                break
        return files

    def open_path(self, path: str) -> str:
        target = self._ensure_allowed(path)
        if load_settings().safety_mode != "full_access":
            suffix = target.suffix.lower()
            try:
                mode = target.stat().st_mode
            except OSError as exc:
                raise FilesBridgeError("COMMAND_FAILED", f"Could not inspect path before opening: {path}", "Check the path and retry.") from exc
            if (
                suffix in _LAUNCHABLE_SUFFIXES["bundles"]
                or (not stat.S_ISDIR(mode) and suffix in _LAUNCHABLE_SUFFIXES["files"])
                or (stat.S_ISREG(mode) and mode & 0o111 and suffix in _LAUNCHABLE_SUFFIXES["executable_scripts"])
            ):
                raise FilesBridgeError(
                    "OPEN_REQUIRES_FULL_ACCESS",
                    f"Opening {path} requires full access because opening this kind of file can run, mount, install or connect to something.",
                    "Use files_reveal_in_finder to show it. " + safety_block_suggestion(SAFETY_ENV_VAR, "full_access"),
                )
        self._run("open", str(target))
        return str(target)

    def reveal_in_finder(self, path: str) -> str:
        target = self._ensure_allowed(path)
        self._run("open", "-R", str(target))
        return str(target)

    def get_tags(self, path: str) -> tuple[str, list[str], bool]:
        target = self._ensure_allowed(path)
        tags = self._read_tag_attribute(target)
        return str(target), tags, self._is_icloud_path(target)

    def set_tags(self, path: str, tags: list[str]) -> tuple[str, list[str], bool]:
        target = self._ensure_allowed(path)
        self._write_tag_attribute(target, tags)
        current_tags = self._read_tag_attribute(target)
        return str(target), current_tags, self._is_icloud_path(target)

    def add_tags(self, path: str, tags: list[str]) -> tuple[str, list[str], bool]:
        target = self._ensure_allowed(path)
        current = self._read_tag_attribute(target)
        merged = [*current]
        for tag in tags:
            cleaned = tag.strip()
            if cleaned and cleaned not in merged:
                merged.append(cleaned)
        self._write_tag_attribute(target, merged)
        return str(target), self._read_tag_attribute(target), self._is_icloud_path(target)

    def remove_tags(self, path: str, tags: list[str]) -> tuple[str, list[str], bool]:
        target = self._ensure_allowed(path)
        remove_set = {tag.strip() for tag in tags if tag.strip()}
        current = [tag for tag in self._read_tag_attribute(target) if tag not in remove_set]
        self._write_tag_attribute(target, current)
        return str(target), self._read_tag_attribute(target), self._is_icloud_path(target)

    def list_recent_locations(self, limit: int = 15) -> list[FileEntry]:
        return self.recent_locations_of(self.recent_files(limit=limit * 4)[0], limit)

    def recent_locations_of(self, files: list[FileEntry], limit: int) -> list[FileEntry]:
        latest_by_parent: dict[str, FileEntry] = {}
        for item in files:
            if item.parent not in latest_by_parent:
                try:
                    latest_by_parent[item.parent] = self._entry(self._ensure_allowed(item.parent))
                except (FilesBridgeError, OSError):
                    continue
            if len(latest_by_parent) >= limit:
                break
        locations = list(latest_by_parent.values())
        locations.sort(key=lambda item: item.modified_at or "", reverse=True)
        return locations[:limit]

    def icloud_status(self) -> dict[str, object]:
        icloud_root = self._icloud_root()
        allowed_roots = []
        for root in self.allowed_roots:
            allowed_roots.append(
                {
                    "path": str(root),
                    "is_icloud": self._is_icloud_path(root),
                    "location_kind": self._location_kind(root),
                }
            )
        return {
            "available": icloud_root is not None,
            "root_path": str(icloud_root) if icloud_root is not None else None,
            "allowed_root_present": any(item["is_icloud"] for item in allowed_roots),
            "allowed_roots": allowed_roots,
        }

    def create_folder(self, path: str) -> str:
        folder = self._ensure_allowed(path, allow_missing="parents")
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except FileExistsError as exc:
            raise FilesBridgeError("PATH_ALREADY_EXISTS", f"A file already exists at {folder}.", "Choose a different folder path.") from exc
        except NotADirectoryError as exc:
            raise FilesBridgeError("NOT_A_DIRECTORY", f"A parent of {folder} is not a folder.", "Choose a different folder path.") from exc
        return str(folder)

    @staticmethod
    def _validate_path(path: str) -> None:
        if "\0" in path:
            raise FilesBridgeError("INVALID_INPUT", "Paths cannot contain embedded NUL characters.")

    def _rename_without_replace(self, source: Path, destination: Path) -> None:
        try:
            rename_without_replacement(source, destination)
        except ValueError as error:
            raise FilesBridgeError("INVALID_INPUT", str(error)) from error
        except OSError as error:
            if error.errno == errno.EEXIST:
                raise FilesBridgeError("PATH_ALREADY_EXISTS", f"Destination already exists: {destination}", "Choose a new destination path.") from error
            if error.errno in {errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}:
                raise FilesBridgeError("UNSUPPORTED_OPERATION", "This filesystem cannot safely move files without replacing a destination.") from error
            raise FilesBridgeError("MOVE_FAILED", f"Could not move path: {error.strerror}", "Check the source and destination paths.") from error

    def _ensure_not_root(self, path: Path) -> None:
        # A root passes _ensure_allowed because it is relative to itself, so
        # without this check a move or delete could relocate or remove a whole
        # allowed root, or a folder that holds one when roots are nested.
        # Paths are also compared as entries on disk: on a case-insensitive
        # volume outer/INNER is the root outer/Inner but doesn't match it as text.
        for root in self.allowed_roots:
            if root.is_relative_to(path) or any(_same_entry(path, folder) for folder in (root, *root.parents)):
                raise FilesBridgeError(
                    "PATH_NOT_ALLOWED",
                    f"Allowed roots and folders that contain them cannot be moved or deleted: {path}",
                    "Move or delete items inside the root instead.",
                )

    def move_path(self, source: str, destination: str) -> tuple[str, str]:
        self._validate_path(source)
        self._validate_path(destination)
        source_path = self._ensure_allowed(source, follow_leaf=False)
        self._ensure_not_root(source_path)
        destination_path = self._ensure_allowed(destination, allow_missing="leaf", follow_leaf=False)
        self._rename_without_replace(source_path, destination_path)
        return str(source_path), str(destination_path)

    def delete_path(self, path: str) -> str:
        target = self._ensure_allowed(path, follow_leaf=False)
        self._ensure_not_root(target)
        if target.is_dir() and not target.is_symlink():
            if any(target.iterdir()):
                raise FilesBridgeError("DIRECTORY_NOT_EMPTY", f"Directory is not empty: {target}", "Move or delete the contents first.")
            target.rmdir()
        else:
            target.unlink()
        return str(target)


def _same_entry(first: Path, second: Path) -> bool:
    try:
        return os.path.samestat(first.lstat(), second.lstat())
    except OSError:
        return False


def build_bridge() -> FilesBridge:
    return FilesBridge(load_settings().allowed_roots)
