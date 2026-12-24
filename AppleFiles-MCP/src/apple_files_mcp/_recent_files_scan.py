"""Walk folders for the Files server, in a process that can be stopped when it takes too long."""

import ctypes
import heapq
import json
import os
import re
import signal
import stat
import struct
import sys
import threading
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from unicodedata import normalize

_THREADS = 4
_MAX_UNREADABLE = 10
_FILE, _FOLDER = 1, 2  # VREG and VDIR in <sys/vnode.h>
# Roots are resolved, so a link anywhere in a path means that a folder was replaced during the walk.
_OPEN_FOLDER = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW_ANY", os.O_NOFOLLOW)

_Entry = tuple[int, int, bytes]
_Visit = Callable[[bytes, list[_Entry]], bool]


class _AttrList(ctypes.Structure):
    _fields_ = (
        ("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16), ("commonattr", ctypes.c_uint32), ("volattr", ctypes.c_uint32),
        ("dirattr", ctypes.c_uint32), ("fileattr", ctypes.c_uint32), ("forkattr", ctypes.c_uint32),
    )


# <sys/attr.h>
_NAME, _TYPE, _MODIFIED, _ERROR, _RETURNED = 0x1, 0x8, 0x400, 0x20000000, 0x80000000
_libc = ctypes.CDLL(None, use_errno=True)
_thread = threading.local()
_WANTED = _AttrList(5, 0, _RETURNED | _ERROR | _NAME | _TYPE | _MODIFIED, 0, 0, 0, 0)


def search_text(name: str) -> str:
    """The name in lower case without accents: people type "resume" for "Résumé"."""
    name = name.lower()
    return name if name.isascii() else re.sub("[\u0300-\u036f]", "", normalize("NFD", name))


def _list_in_bulk(folder: int) -> Iterator[_Entry]:
    """Type, modification time and name of each entry, hundreds per system call instead of one."""
    read = _libc.getattrlistbulk
    if not hasattr(_thread, "buffer"):
        _thread.buffer = ctypes.create_string_buffer(65536)
    buffer = _thread.buffer
    while count := read(folder, ctypes.byref(_WANTED), buffer, ctypes.c_size_t(len(buffer)), ctypes.c_uint64(0)):
        if count < 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
        start = 0
        for _ in range(count):
            length, returned = struct.unpack_from("=II", buffer, start)
            at = start + 24
            if returned & _ERROR:
                at += 4
            name_offset, name_length = struct.unpack_from("=iI", buffer, at)
            name = ctypes.string_at(ctypes.addressof(buffer) + at + name_offset, name_length - 1)
            at += 8
            kind = modified = 0
            if returned & _TYPE:
                (kind,) = struct.unpack_from("=I", buffer, at)
                at += 4
            if returned & _MODIFIED:
                (modified,) = struct.unpack_from("=q", buffer, at)
            yield kind, modified, name
            start += length


def _list_one_by_one(folder: int) -> Iterator[_Entry]:
    for name in os.listdir(folder):
        try:
            metadata = os.stat(name, dir_fd=folder, follow_symlinks=False)
        except OSError:
            continue
        kind = _FILE if stat.S_ISREG(metadata.st_mode) else _FOLDER if stat.S_ISDIR(metadata.st_mode) else 0
        yield kind, metadata.st_mtime_ns // 1_000_000_000, os.fsencode(name)


_list_folder = _list_in_bulk if sys.platform == "darwin" else _list_one_by_one


class _Stopped(Exception):
    """The server sent SIGTERM because the walk has used up its time."""


def _stop(*_: object) -> None:
    raise _Stopped


def _walk(roots: list[Path], visit: _Visit) -> tuple[list[str], list[str]]:
    """Pass every folder's entries to ``visit`` until it returns true or the server stops the walk.

    Returns the folders that could not be read, and the roots that were not finished.
    """
    waiting = deque(os.fsencode(root) for root in roots)
    active: set[bytes] = set()
    unreadable: list[str] = []
    changed = threading.Condition()
    stopped = False

    def work() -> None:
        nonlocal stopped
        while True:
            with changed:
                while not waiting and active and not stopped:
                    changed.wait()
                if stopped or not waiting:
                    changed.notify_all()
                    return
                path = waiting.popleft()
                active.add(path)
            entries: list[_Entry] = []
            failed = False
            try:
                folder = os.open(path, _OPEN_FOLDER)
                try:
                    entries = list(_list_folder(folder))
                finally:
                    os.close(folder)
            except OSError:
                # A folder deleted or replaced during the walk is not an error.
                failed = os.path.isdir(path) and not os.path.islink(path)
            done = visit(path, entries)
            with changed:
                active.discard(path)
                if failed:
                    unreadable.append(os.fsdecode(path))
                waiting.extend(os.path.join(path, name) for kind, _, name in entries if kind == _FOLDER and not name.startswith(b"."))
                stopped = stopped or done
                changed.notify_all()

    threads = [threading.Thread(target=work, daemon=True) for _ in range(_THREADS)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            while thread.is_alive():
                thread.join(0.1)  # A signal can reach another thread, which would not wake a longer wait.
        unfinished: list[bytes] = []
    except _Stopped:
        # Threads are left behind: one can be stuck on a network volume that stopped answering.
        with changed:
            stopped = True
            unfinished = [*active, *waiting]
    return sorted(unreadable), _roots_of([os.fsdecode(path) for path in unfinished], roots)


def _roots_of(folders: list[str], roots: list[Path]) -> list[str]:
    return [root for root in map(str, roots) if any(folder == root or folder.startswith(root.rstrip("/") + "/") for folder in folders)]


def _brief(unreadable: list[str], roots: list[Path]) -> list[str]:
    """The folders, or the roots that hold them when there are too many to list."""
    return unreadable if len(unreadable) <= _MAX_UNREADABLE else _roots_of(unreadable, roots)


def _scan(root: Path, limit: int = 25) -> list[tuple[int | None, str]]:
    """The newest files with their modification times, then unreadable folders with None.

    A stopped walk ends with -1 and the root, after the newest files it had seen.
    """
    if root.name.startswith("."):
        return []
    metadata = root.lstat()
    if stat.S_ISREG(metadata.st_mode):
        return [(metadata.st_mtime_ns // 1_000_000_000, str(root))]
    newest: list[tuple[int, bytes]] = []
    lock = threading.Lock()

    def visit(folder: bytes, entries: list[_Entry]) -> bool:
        with lock:
            for kind, modified, name in entries:
                if kind != _FILE or name.startswith(b".") or (len(newest) >= limit and modified < newest[0][0]):
                    continue
                item = (modified, os.path.join(folder, name))
                if len(newest) < limit:
                    heapq.heappush(newest, item)
                else:
                    heapq.heappushpop(newest, item)
        return False

    unreadable, unfinished = _walk([root], visit)
    with lock:
        files = [(modified, os.fsdecode(path)) for modified, path in newest]
    return [*files, *((None, folder) for folder in _brief(unreadable, [root])), *((-1, folder) for folder in unfinished)]


def _search(needle: str, limit: int, roots: list[Path]) -> None:
    """Print each match as it is found, then ``[folder, reason]`` for what was not searched."""
    found = 0
    lock = threading.Lock()

    def visit(folder: bytes, entries: list[_Entry]) -> bool:
        nonlocal found
        # Links to folders look like files here. Hidden folders are skipped and hidden files are not.
        names = [name for kind, _, name in entries if not (kind == _FOLDER and name.startswith(b".")) and needle in search_text(os.fsdecode(name))]
        with lock:
            for name in names[: max(0, limit - found)]:
                print(json.dumps(os.fsdecode(os.path.join(folder, name))), flush=True)
                found += 1
            return found >= limit

    unreadable, unfinished = _walk(roots, visit)
    with lock:
        if found < limit:
            for reason, folders in (("timeout", unfinished), ("error", _brief(unreadable, roots))):
                for folder in folders:
                    print(json.dumps([folder, reason]), flush=True)
            found = limit  # Threads left behind print nothing more.


def _main(arguments: list[str]) -> None:
    signal.signal(signal.SIGTERM, _stop)
    if sys.platform == "darwin":
        # Opening a folder that iCloud has not downloaded waits for the download, which can take
        # minutes. IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES, for this process, off.
        _libc.setiopolicy_np(3, 0, 1)
    try:
        if arguments[0] == "search":
            _search(arguments[1], int(arguments[2]), [Path(root) for root in arguments[3:]])
        else:
            print(json.dumps(_scan(Path(arguments[2]), int(arguments[1]))), flush=True)
    except _Stopped:
        # Too early or too late for the walk to answer. Die by the signal, which the server reads as a timeout.
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTERM)
    os._exit(0)  # A stuck thread must not hold up the answer.


if __name__ == "__main__":
    _main(sys.argv[1:])
