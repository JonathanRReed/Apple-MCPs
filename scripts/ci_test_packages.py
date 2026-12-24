#!/usr/bin/env python3
"""Run per-package pytest suites in parallel with grouped, non-interleaved logs."""

from __future__ import annotations

import argparse
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MAX_WORKERS = 3

# Single source of truth for per-package CI tests, ordered slowest first (macOS)
# so the longest suites start immediately when bounded by worker count.
PACKAGES: tuple[str, ...] = (
    "Apple-Tools-MCP",
    "AppleMail-MCP",
    "Apple-Calendar-MCP",
    "AppleMCPCommon",
    "AppleNotes-MCP",
    "AppleContacts-MCP",
    "AppleFiles-MCP",
    "AppleMaps-MCP",
    "AppleMessages-MCP",
    "AppleReminders-MCP",
    "AppleShortcuts-MCP",
    "AppleSystem-MCP",
)

CommandBuilder = Callable[[str, Path], Sequence[str]]


@dataclass(frozen=True)
class PackageResult:
    package: str
    returncode: int
    elapsed: float
    log_path: Path


def default_command(package: str, cache_dir: Path) -> list[str]:
    return [
        "uv",
        "run",
        "--project",
        package,
        "--no-sync",
        "python",
        "-m",
        "pytest",
        f"{package}/tests",
        "-q",
        "-o",
        f"cache_dir={cache_dir}",
    ]


def find_unlisted_packages(root: Path, packages: Sequence[str] = PACKAGES) -> list[str]:
    """Return package folders that have tests/ and pyproject.toml but are not listed."""
    discovered = {
        path.parent.name
        for path in root.glob("*/tests")
        if path.is_dir() and (path.parent / "pyproject.toml").is_file()
    }
    return sorted(discovered - set(packages))


class _Suites:
    """The running test suites, so that an interrupted run can stop them."""

    def __init__(self) -> None:
        self._running: set[subprocess.Popen[bytes]] = set()
        self._stopping = threading.Event()

    def run(self, command: Sequence[str], root: Path, log_file: BinaryIO) -> int:
        with subprocess.Popen(
            command, cwd=root, stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT
        ) as process:
            self._running.add(process)
            # stop() may have looked at the running suites just before this one was added.
            if self._stopping.is_set():
                process.terminate()
            returncode = process.wait()
            self._running.discard(process)
        return returncode

    def stop(self) -> None:
        self._stopping.set()
        for process in list(self._running):
            process.terminate()


def _run_package(
    package: str,
    root: Path,
    log_dir: Path,
    cache_root: Path,
    command_builder: CommandBuilder,
    suites: _Suites,
) -> PackageResult:
    log_path = log_dir / f"{package}.log"
    cache_dir = cache_root / package
    command = list(command_builder(package, cache_dir))
    started = time.monotonic()
    with log_path.open("wb") as log_file:
        try:
            returncode = suites.run(command, root, log_file)
        except OSError as exc:
            log_file.write(f"Failed to run {command!r}: {exc}\n".encode("utf-8", errors="replace"))
            returncode = 1
    return PackageResult(
        package=package,
        returncode=returncode,
        elapsed=time.monotonic() - started,
        log_path=log_path,
    )


def run_packages(
    root: Path = ROOT,
    packages: Sequence[str] = PACKAGES,
    *,
    max_workers: int = DEFAULT_MAX_WORKERS,
    command_builder: CommandBuilder = default_command,
) -> int:
    if max_workers < 1:
        print(f"max_workers must be at least 1, got {max_workers}", file=sys.stderr, flush=True)
        return 1
    if len(set(packages)) != len(packages):
        print("Duplicate entries found in PACKAGES.", file=sys.stderr, flush=True)
        return 1

    unlisted = find_unlisted_packages(root, packages)
    if unlisted:
        print(
            f"Package folders with tests missing from PACKAGES: {' '.join(unlisted)}",
            file=sys.stderr,
            flush=True,
        )
        return 1

    missing = [package for package in packages if not (root / package / "tests").is_dir()]
    if missing:
        print(
            f"Listed packages missing a tests directory: {' '.join(missing)}",
            file=sys.stderr,
            flush=True,
        )
        return 1

    failed_set: set[str] = set()
    suites = _Suites()
    with tempfile.TemporaryDirectory(prefix="apple-mcps-pytest-") as temp:
        temp_root = Path(temp)
        log_dir = temp_root / "logs"
        cache_root = temp_root / "cache"
        log_dir.mkdir()
        cache_root.mkdir()

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [
                executor.submit(_run_package, package, root, log_dir, cache_root, command_builder, suites)
                for package in packages
            ]
            try:
                for future in as_completed(futures):
                    result = future.result()
                    status = "PASS" if result.returncode == 0 else "FAIL"
                    if result.returncode != 0:
                        failed_set.add(result.package)
                    print(f"::group::{result.package}", flush=True)
                    output = result.log_path.read_text(encoding="utf-8", errors="replace")
                    if output:
                        sys.stdout.write(output)
                        if not output.endswith("\n"):
                            sys.stdout.write("\n")
                    print(f"{status} {result.package} ({result.elapsed:.1f}s)", flush=True)
                    print("::endgroup::", flush=True)
            except BaseException:
                # Start no more suites and stop the running ones. Leaving the
                # executor waits for them before the folder is removed.
                executor.shutdown(wait=False, cancel_futures=True)
                suites.stop()
                raise

    failed = [package for package in packages if package in failed_set]
    if failed:
        print(f"Failing packages: {' '.join(failed)}", flush=True)
        return 1
    print("All package test suites passed.", flush=True)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run per-package pytest suites in parallel.")
    parser.add_argument(
        "--jobs",
        "-j",
        type=int,
        default=DEFAULT_MAX_WORKERS,
        help=f"Maximum number of package suites to run concurrently (default: {DEFAULT_MAX_WORKERS}).",
    )
    args = parser.parse_args(argv)
    # Without this, SIGTERM would end Python at once and leave the suites running.
    signal.signal(signal.SIGTERM, lambda signum, _frame: sys.exit(128 + signum))
    return run_packages(max_workers=args.jobs)


if __name__ == "__main__":
    raise SystemExit(main())
