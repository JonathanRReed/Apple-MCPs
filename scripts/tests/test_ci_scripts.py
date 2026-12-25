from __future__ import annotations

import asyncio
import contextlib
import importlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import ci_test_packages  # noqa: E402


def _make_fake_package(root: Path, name: str, *, with_tests: bool = True) -> None:
    package = root / name
    package.mkdir()
    (package / "pyproject.toml").write_text(f'[project]\nname = "{name.lower()}"\nversion = "0.1.0"\n')
    if with_tests:
        (package / "tests").mkdir()


def _import_bundle_smoke() -> tuple[types.ModuleType, contextlib.AbstractContextManager[object]]:
    """Import bundle_smoke, stubbing mcp/protocol_smoke only when running under bare stdlib Python."""
    try:
        return importlib.import_module("bundle_smoke"), contextlib.nullcontext()
    except ImportError:
        @dataclass
        class _FakeStdioServerParameters:
            command: str
            args: list[str]
            env: dict[str, str]
            cwd: Path

        fake_mcp = types.ModuleType("mcp")
        fake_mcp.__dict__["StdioServerParameters"] = _FakeStdioServerParameters
        fake_protocol = types.ModuleType("protocol_smoke")
        fake_protocol.__dict__["check_server"] = None
        patcher = mock.patch.dict(sys.modules, {"mcp": fake_mcp, "protocol_smoke": fake_protocol})
        patcher.start()
        try:
            sys.modules.pop("bundle_smoke", None)
            return importlib.import_module("bundle_smoke"), patcher
        except BaseException:
            patcher.stop()
            raise


class CiTestPackagesTests(unittest.TestCase):
    def test_repo_packages_cover_all_package_test_dirs(self) -> None:
        self.assertEqual(ci_test_packages.find_unlisted_packages(ci_test_packages.ROOT), [])
        for package in ci_test_packages.PACKAGES:
            self.assertTrue((ci_test_packages.ROOT / package / "tests").is_dir(), package)

    def test_unlisted_package_with_tests_fails_before_running(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _make_fake_package(root, "PkgA")
            _make_fake_package(root, "PkgExtra")
            (root / "scripts" / "tests").mkdir(parents=True)  # no pyproject.toml -> ignored

            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = ci_test_packages.run_packages(root, ("PkgA",))
            self.assertEqual(code, 1)
            self.assertIn("PkgExtra", stderr.getvalue())

    def test_all_passing_packages_return_zero(self) -> None:
        packages = ("Pkg1", "Pkg2", "Pkg3")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in packages:
                _make_fake_package(root, name)

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = ci_test_packages.run_packages(
                    root,
                    packages,
                    max_workers=3,
                    command_builder=lambda pkg, _: [sys.executable, "-c", f"print('ok:{pkg}')"],
                )
            output = stdout.getvalue()
            self.assertEqual(code, 0)
            self.assertIn("All package test suites passed.", output)
            for name in packages:
                self.assertIn(f"PASS {name}", output)

    def test_parallel_bounded_non_interleaved_and_runs_all_on_failure(self) -> None:
        packages = ("Pkg1", "Pkg2", "Pkg3", "Pkg4", "Pkg5")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in packages:
                _make_fake_package(root, name)
            active_dir = root / "active"
            counts_dir = root / "counts"
            active_dir.mkdir()
            counts_dir.mkdir()

            def fake_command(package: str, cache_dir: Path) -> list[str]:
                script = (
                    "import pathlib, sys, time\n"
                    f"pkg = {package!r}\n"
                    f"active = pathlib.Path({str(active_dir)!r})\n"
                    f"counts = pathlib.Path({str(counts_dir)!r})\n"
                    "marker = active / pkg\n"
                    "marker.write_text('1')\n"
                    "time.sleep(0.05)\n"
                    "(counts / pkg).write_text(str(len(list(active.iterdir()))))\n"
                    "print(f'line1:{pkg}')\n"
                    "print(f'line2:{pkg}', file=sys.stderr)\n"
                    "time.sleep(0.05)\n"
                    "marker.unlink()\n"
                    "raise SystemExit(1 if pkg in ('Pkg2', 'Pkg4') else 0)\n"
                )
                return [sys.executable, "-c", script]

            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = ci_test_packages.run_packages(
                    root,
                    packages,
                    max_workers=2,
                    command_builder=fake_command,
                )

            output = stdout.getvalue()
            self.assertEqual(code, 1)
            peak = max(int((counts_dir / name).read_text()) for name in packages)
            self.assertLessEqual(peak, 2)
            self.assertIn("Failing packages: Pkg2 Pkg4", output)

            # Every package has its own unbroken ::group:: block with both lines and PASS/FAIL.
            groups: dict[str, list[str]] = {}
            current: str | None = None
            for line in output.splitlines():
                if line.startswith("::group::"):
                    self.assertIsNone(current)
                    current = line.removeprefix("::group::")
                    groups[current] = []
                elif line == "::endgroup::":
                    self.assertIsNotNone(current)
                    current = None
                elif current is not None:
                    groups[current].append(line)
            self.assertIsNone(current)
            self.assertEqual(set(groups), set(packages))
            for name in packages:
                body = "\n".join(groups[name])
                self.assertIn(f"line1:{name}", body)
                self.assertIn(f"line2:{name}", body)
                expected_status = "FAIL" if name in ("Pkg2", "Pkg4") else "PASS"
                self.assertIn(f"{expected_status} {name}", body)

    def test_signals_stop_the_running_suites_and_clean_up(self) -> None:
        # The suites need a moment to end and then use their cache folder once more.
        driver = """
import functools, pathlib, sys
root = pathlib.Path(sys.argv[1])
sys.path.insert(0, sys.argv[2])
import ci_test_packages as ci
suite = '''
import os, pathlib, signal, sys, time
def end(*_):
    time.sleep(0.5)
    pathlib.Path(sys.argv[1] + ".ended").write_text(str(pathlib.Path(sys.argv[2]).is_dir()))
    os._exit(1)
signal.signal(signal.SIGTERM, end)
pathlib.Path(sys.argv[1] + ".pid").write_text(str(os.getpid()))
time.sleep(20)
'''
ci.run_packages = functools.partial(
    ci.run_packages,
    root,
    ("Pkg1", "Pkg2", "Pkg3"),
    command_builder=lambda package, cache: [sys.executable, "-c", suite, str(root / package), str(cache.parent)],
)
raise SystemExit(ci.main(["--jobs", "2"]))
"""
        for first in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=first.name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                for name in ("Pkg1", "Pkg2", "Pkg3"):
                    _make_fake_package(root, name)
                temp_dir = root / "tmp"
                temp_dir.mkdir()
                runner = subprocess.Popen(
                    [sys.executable, "-c", driver, str(root), str(SCRIPTS)],
                    env={**os.environ, "TMPDIR": str(temp_dir)},
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                pid_files = [root / "Pkg1.pid", root / "Pkg2.pid"]
                try:
                    deadline = time.monotonic() + 10
                    while not all(path.exists() and path.read_text() for path in pid_files):
                        self.assertLess(time.monotonic(), deadline, "the suites never started")
                        time.sleep(0.02)
                    runner.send_signal(first)
                    time.sleep(0.3)
                    # GitHub sends a second signal while the first is being handled.
                    runner.send_signal(signal.SIGTERM)
                    self.assertGreater(runner.wait(timeout=10), 128)
                    for name in ("Pkg1", "Pkg2"):
                        self.assertEqual((root / f"{name}.ended").read_text(), "True", "the folder went first")
                    self.assertFalse((root / "Pkg3.pid").exists(), "a queued suite still started")
                    self.assertEqual(list(temp_dir.iterdir()), [])
                finally:
                    runner.kill()
                    runner.wait()
                    for path in pid_files:
                        with contextlib.suppress(OSError, ValueError):
                            os.kill(int(path.read_text()), signal.SIGKILL)


class BundleSmokeConcurrencyTests(unittest.TestCase):
    def test_runs_up_to_three_bundles_concurrently_and_reports_all_failures(self) -> None:
        bundle_smoke, guard = _import_bundle_smoke()
        with guard, tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dist_dir = root / "dist" / "mcpb"
            dist_dir.mkdir(parents=True)
            for index in range(11):
                bundle_path = dist_dir / f"bundle-{index:02d}.mcpb"
                manifest = {
                    "server": {
                        "mcp_config": {
                            "command": "uv",
                            "args": ["run", "--directory", "${__dirname}", "server.py"],
                            "env": {"TEST_FLAG": "${user_config.flag}"},
                        }
                    },
                    "user_config": {"flag": {"default": True}},
                }
                with zipfile.ZipFile(bundle_path, "w") as archive:
                    archive.writestr("manifest.json", json.dumps(manifest))

            active_bundles: set[str] = set()
            peak_concurrency = 0
            seen: list[tuple[str, str]] = []
            active_for_bundle: set[str] = set()

            async def fake_check_server(binary: str, mode: str, parameters: object, *, timeout: float = 30) -> None:
                nonlocal peak_concurrency
                self.assertEqual(timeout, 180)
                self.assertNotIn(binary, active_for_bundle, "auto and legacy ran concurrently for same bundle")
                active_for_bundle.add(binary)
                active_bundles.add(binary)
                peak_concurrency = max(peak_concurrency, len(active_bundles))
                try:
                    await asyncio.sleep(0.02)
                    seen.append((binary, mode))
                    if binary in ("bundle-01.mcpb", "bundle-07.mcpb") and mode == "legacy":
                        raise RuntimeError(f"boom-{binary}")
                finally:
                    active_for_bundle.remove(binary)
                    if mode == "legacy":
                        active_bundles.discard(binary)

            stdout = io.StringIO()
            stderr = io.StringIO()
            with (
                mock.patch.object(bundle_smoke, "ROOT", root),
                mock.patch.object(bundle_smoke, "check_server", side_effect=fake_check_server),
                contextlib.redirect_stdout(stdout),
                contextlib.redirect_stderr(stderr),
                self.assertRaises(SystemExit) as raised,
            ):
                bundle_smoke.main()

            self.assertEqual(bundle_smoke.MAX_CONCURRENCY, 3)
            self.assertEqual(bundle_smoke.MODE_TIMEOUT_SECONDS, 240)
            self.assertEqual(bundle_smoke.READ_TIMEOUT_SECONDS, 180)
            self.assertEqual(raised.exception.code, 1)
            self.assertGreaterEqual(peak_concurrency, 2)
            self.assertLessEqual(peak_concurrency, 3)
            self.assertEqual(len(seen), 22)
            self.assertIn("bundle-01.mcpb", stderr.getvalue())
            self.assertIn("bundle-07.mcpb", stderr.getvalue())

    def test_folder_stays_until_the_unpacking_thread_is_done(self) -> None:
        bundle_smoke, guard = _import_bundle_smoke()
        folder_kept: list[bool] = []

        async def stop_while_unpacking(temp_root: Path) -> None:
            unpacking = threading.Event()

            def slow_unpack() -> None:
                unpacking.set()
                time.sleep(0.3)
                folder_kept.append(temp_root.is_dir())

            task = asyncio.create_task(asyncio.to_thread(slow_unpack))
            while not unpacking.is_set():
                await asyncio.sleep(0.01)
            task.cancel()
            await task

        with guard, mock.patch.object(bundle_smoke, "check_bundles", stop_while_unpacking), self.assertRaises(asyncio.CancelledError):
            bundle_smoke.main()
        self.assertEqual(folder_kept, [True])


if __name__ == "__main__":
    unittest.main()
