import json
import os
import stat
import sys
from pathlib import Path


def _scan(root: Path) -> list[tuple[int | None, str]]:
    """Files with their modification times, then unreadable folders with None."""
    if root.name.startswith("."):
        return []
    metadata = root.lstat()
    if stat.S_ISREG(metadata.st_mode):
        return [(metadata.st_mtime_ns // 1_000_000_000, str(root))]

    candidates: list[tuple[int | None, str]] = []
    # os.fwalk's onerror reports only a bare name, so track the folders it never opened.
    unopened = {str(root)}
    for directory, dirnames, filenames, fd in os.fwalk(str(root), follow_symlinks=False):
        dirnames[:] = [name for name in dirnames if not name.startswith(".")]
        unopened.discard(directory)
        unopened.update(os.path.join(directory, name) for name in dirnames)
        for name in filenames:
            if name.startswith("."):
                continue
            try:
                metadata = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(metadata.st_mode):
                candidates.append((metadata.st_mtime_ns // 1_000_000_000, os.path.join(directory, name)))
    # Links to folders are never followed, and a folder deleted during the scan is not an error.
    candidates.extend((None, folder) for folder in sorted(unopened) if os.path.isdir(folder) and not os.path.islink(folder))
    return candidates


if __name__ == "__main__":
    print(json.dumps(_scan(Path(sys.argv[1]))))
