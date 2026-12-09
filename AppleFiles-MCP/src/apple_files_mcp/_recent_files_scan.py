import json
import os
import stat
import sys
from pathlib import Path


def _raise_scan_error(error: OSError) -> None:
    raise error


def _scan(root: Path) -> list[tuple[int, str]]:
    if root.name.startswith("."):
        return []
    metadata = root.lstat()
    if stat.S_ISREG(metadata.st_mode):
        return [(metadata.st_mtime_ns // 1_000_000_000, str(root))]

    candidates: list[tuple[int, str]] = []
    for directory, dirnames, filenames, fd in os.fwalk(root, onerror=_raise_scan_error, follow_symlinks=False):
        dirnames[:] = [name for name in dirnames if not name.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            metadata = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISREG(metadata.st_mode):
                # Keep the whole-second sort key used by BSD stat's %m.
                candidates.append((metadata.st_mtime_ns // 1_000_000_000, os.path.join(directory, name)))
    return candidates


if __name__ == "__main__":
    print(json.dumps(_scan(Path(sys.argv[1]))))
