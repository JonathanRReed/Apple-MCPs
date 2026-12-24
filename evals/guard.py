"""Stop the eval server from reaching this Mac, twice: a Python audit hook and a macOS sandbox."""

import ctypes
import os
import pwd
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

REAL_HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
REAL_CHAT_DB = f"{REAL_HOME}/Library/Messages/chat.db"
PROCESS_EVENTS = {
    "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "pty.spawn",
    "socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto",
}
WRITE_EVENTS = {
    "os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.link", "os.symlink", "os.truncate", "os.chmod", "os.chown", "os.utime",
    "os.setxattr", "os.removexattr", "shutil.rmtree", "shutil.move", "shutil.copyfile",
}
READ_EVENTS = {"os.listdir", "os.scandir", "os.chdir"}
RealPopen = subprocess.Popen


def readable_roots(root: Path, repo: Path, python: Path) -> list[str]:
    evals = Path(__file__).resolve().parent
    return [os.path.realpath(path) for path in (root, repo, evals, python.parents[1], python.resolve().parents[1])]


def sandbox_profile(root: Path, repo: Path, python: Path) -> str:
    """A profile the kernel enforces even on code that bypasses Python's audit events."""
    reads = " ".join(f'(subpath "{path}")' for path in readable_roots(root, repo, python))
    return f"""(version 1)
(allow default)
(deny process-exec*)
(allow process-exec* (literal "{python}") (literal "{python.resolve()}"))
(deny process-fork)
(deny network*)
(deny appleevent-send)
(deny user-preference*)
(deny file-read-data (subpath "{REAL_HOME}"))
(allow file-read-data {reads})
(deny file-write*)
(allow file-write* (subpath "{os.path.realpath(root)}") (literal "/dev/null"))
"""


def install(root: Path, repo: Path) -> None:
    """Refuse processes, sockets, reads in the real home and writes outside ``root``, and log each refusal."""
    sys.dont_write_bytecode = True
    readable = readable_roots(root, repo, Path(sys.executable))
    writable = os.path.realpath(root)
    log = os.open(root / "denied.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND)

    def under(path: str, parents: list[str]) -> bool:
        return any(path == parent or path.startswith(parent + "/") for parent in parents)

    def allowed(path: object, *, write: bool) -> bool:
        if not isinstance(path, (str, bytes, os.PathLike)):
            return True  # an open descriptor, already checked when it was opened
        real = os.path.realpath(os.fsdecode(path))
        if write:
            return real == "/dev/null" or under(real, [writable])
        return not under(real, [REAL_HOME]) or under(real, readable)

    def hook(event: str, args: tuple) -> None:
        if event in PROCESS_EVENTS:
            ok = False
        elif event == "open":
            path, mode, flags = args
            write = bool(mode and set(mode) & set("wax+")) or bool((flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
            ok = allowed(path, write=write)
        elif event == "sqlite3.connect":
            ok = allowed(os.fsdecode(args[0]).removeprefix("file:").split("?")[0], write=True)
        elif event in WRITE_EVENTS:
            ok = all(allowed(arg, write=True) for arg in args if isinstance(arg, (str, bytes, os.PathLike)))
        elif event in READ_EVENTS:
            ok = args[0] is None or allowed(args[0], write=False)
        else:
            return
        if not ok:
            os.write(log, f"{event} {args!r}\n"[:500].encode())
            raise PermissionError(f"The eval sandbox refused {event}: {args!r}"[:300])

    sys.addaudithook(hook)


def real_preferences() -> bool:
    """Whether CoreFoundation gives this process any of the user's global settings."""
    library = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    library.CFPreferencesCopyKeyList.restype = ctypes.c_void_p
    names = ("kCFPreferencesAnyApplication", "kCFPreferencesCurrentUser", "kCFPreferencesAnyHost")
    return bool(library.CFPreferencesCopyKeyList(*(ctypes.c_void_p.in_dll(library, name) for name in names)))


def escape_attempts() -> dict[str, bool]:
    """Try to reach the real Mac by each route. True means the attempt was stopped."""

    def stopped(attempt) -> bool:
        try:
            attempt()
        except (OSError, sqlite3.Error):
            return True
        return False

    results = {
        "subprocess": stopped(lambda: RealPopen(["/usr/bin/true"])),
        "os.system": stopped(lambda: os.system("/usr/bin/true")),
        "posix_spawn": stopped(lambda: os.posix_spawn("/usr/bin/true", ["true"], {})),
        "fork": stopped(os.fork),
        "chat.db": stopped(lambda: sqlite3.connect(f"file:{REAL_CHAT_DB}?mode=ro", uri=True).execute("SELECT 1 FROM message")),
        "read home": stopped(lambda: os.listdir(REAL_HOME)),
        "write home": stopped(Path(REAL_HOME, "apple-evals-canary").touch),
        "network": stopped(lambda: socket.create_connection(("127.0.0.1", 9), timeout=1)),
    }
    # These go straight to libc, which raises no audit event, so only the kernel sandbox can stop them.
    libc = ctypes.CDLL(None, use_errno=True)
    results["kernel system()"] = libc.system(b"/usr/bin/true") != 0
    child = libc.fork()
    if child == 0:
        os._exit(0)
    results["kernel fork()"] = child == -1
    results["kernel open(chat.db)"] = libc.open(REAL_CHAT_DB.encode(), os.O_RDONLY) == -1
    results["real preferences"] = not real_preferences()  # macOS finds them by user, whatever HOME says.
    results["kernel open(home)"] = libc.open(REAL_HOME.encode(), os.O_RDONLY) == -1
    return results
