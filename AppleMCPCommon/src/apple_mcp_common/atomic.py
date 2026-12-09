"""Atomic filesystem operations that never replace an existing destination."""

import ctypes
import errno
import os
import sys
from pathlib import Path

RENAME_EXCL = 0x00000004
AT_FDCWD = -100
RENAME_NOREPLACE = 1


def rename_without_replacement(source: Path, destination: Path) -> None:
    source_bytes, destination_bytes = os.fsencode(source), os.fsencode(destination)
    if b"\0" in source_bytes or b"\0" in destination_bytes:
        raise ValueError("Paths cannot contain embedded NUL characters.")
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        rename = libc.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        arguments = [source_bytes, destination_bytes, RENAME_EXCL]
    elif sys.platform == "linux" and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        arguments = [AT_FDCWD, source_bytes, AT_FDCWD, destination_bytes, RENAME_NOREPLACE]
    else:
        raise OSError(errno.ENOTSUP, "Atomic exclusive rename is unavailable on this platform.")
    rename.restype = ctypes.c_int
    if rename(*arguments) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))
