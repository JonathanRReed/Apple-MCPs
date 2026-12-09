import errno
import os
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from apple_mcp_common.native import (
    CODESIGN,
    HelperBundle,
    NativeHelperError,
    ensure_helper_bundle,
    ensure_swift_helper,
    helper_bundle_executable,
    run_helper,
    swift_helper_path,
)


def compile_fixture(monkeypatch, calls):
    def compile(command, **kwargs):
        calls.append(command)
        if command[0] == CODESIGN:
            assert kwargs["timeout"] == 60
        else:
            assert kwargs["timeout"] == 300
            Path(command[-1]).write_bytes(Path(command[-3]).read_bytes())
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", compile)


@pytest.fixture(params=["standalone", "bundle"])
def helper(tmp_path, request):
    source = tmp_path / "source.swift"
    source.write_text("helper source")
    build_dir = tmp_path / "build"
    spec = HelperBundle("apple-contacts-bridge", "Test Helper", "example.test.helper")
    binary = build_dir / spec.executable
    if request.param == "bundle":
        return (
            build_dir,
            helper_bundle_executable(source, build_dir, spec),
            lambda: ensure_helper_bundle(source, build_dir, spec),
        )
    return build_dir, swift_helper_path(source, binary), lambda: ensure_swift_helper(source, binary)


def test_new_helper_cache_is_owner_only(monkeypatch, helper):
    build_dir, _, ensure = helper
    compile_fixture(monkeypatch, [])

    previous_umask = os.umask(0o002)
    try:
        ensure()
    finally:
        os.umask(previous_umask)

    assert stat.S_IMODE(build_dir.stat().st_mode) == 0o700


@pytest.mark.parametrize("mode", [0o755, 0o775])
def test_existing_helper_cache_is_made_private_and_reused(monkeypatch, helper, mode):
    build_dir, executable, ensure = helper
    executable.parent.mkdir(parents=True)
    build_dir.chmod(mode)
    executable.write_text("already compiled")
    executable.chmod(0o755)
    calls = []
    compile_fixture(monkeypatch, calls)

    assert ensure() == executable
    assert stat.S_IMODE(build_dir.stat().st_mode) == 0o700
    assert calls == []


def test_foreign_owned_helper_cache_is_refused(monkeypatch, helper):
    build_dir, executable, ensure = helper
    executable.parent.mkdir(parents=True)
    executable.write_text("already compiled")
    executable.chmod(0o755)
    original_stat = Path.stat

    def foreign_owner(path, **kwargs):
        info = original_stat(path, **kwargs)
        if path == build_dir:
            fields = list(info)
            fields[4] = os.geteuid() + 1
            return os.stat_result(fields)
        return info

    monkeypatch.setattr(Path, "stat", foreign_owner)
    calls = []
    compile_fixture(monkeypatch, calls)

    with pytest.raises(NativeHelperError) as raised:
        ensure()

    assert raised.value.error_code == "HELPER_CACHE_UNAVAILABLE"
    assert "APPLE_CONTACTS_MCP_HELPER_BUILD_DIR" in (raised.value.suggestion or "")
    assert "home" in (raised.value.suggestion or "")
    assert calls == []


@pytest.mark.parametrize("entry", ["symlink", "writable", "nonexecutable"])
def test_unsafe_cached_helper_is_refused(monkeypatch, tmp_path, helper, entry):
    _, executable, ensure = helper
    executable.parent.mkdir(parents=True)
    if entry == "symlink":
        target = tmp_path / "elsewhere"
        target.write_text("unexpected helper")
        target.chmod(0o755)
        executable.symlink_to(target)
    else:
        executable.write_text("unexpected helper")
        executable.chmod(0o775 if entry == "writable" else 0o644)
    calls = []
    compile_fixture(monkeypatch, calls)

    with pytest.raises(NativeHelperError) as raised:
        ensure()

    assert raised.value.error_code == "HELPER_CACHE_INSTALL_FAILED"
    assert "APPLE_CONTACTS_MCP_HELPER_BUILD_DIR" in (raised.value.suggestion or "")
    assert calls == []


def test_bundle_cache_rejects_symlinked_version_directory(monkeypatch, tmp_path):
    source = tmp_path / "source.swift"
    source.write_text("helper source")
    build_dir = tmp_path / "build"
    build_dir.mkdir()
    spec = HelperBundle("apple-contacts-bridge", "Test Helper", "example.test.helper")
    executable = helper_bundle_executable(source, build_dir, spec)
    version = executable.relative_to(build_dir).parts[0]
    elsewhere = tmp_path / "elsewhere"
    target = elsewhere / executable.relative_to(build_dir / version)
    target.parent.mkdir(parents=True)
    target.touch(mode=0o755)
    (build_dir / version).symlink_to(elsewhere, target_is_directory=True)
    calls = []
    compile_fixture(monkeypatch, calls)

    with pytest.raises(NativeHelperError) as raised:
        ensure_helper_bundle(source, build_dir, spec)

    assert raised.value.error_code == "HELPER_CACHE_INSTALL_FAILED"
    assert calls == []


def test_missing_swiftc_suggests_install_command(monkeypatch, helper):
    _, _, ensure = helper

    def missing(*args, **kwargs):
        raise FileNotFoundError("swiftc")

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(NativeHelperError) as raised:
        ensure()

    assert raised.value.error_code == "SWIFTC_UNAVAILABLE"
    assert "xcode-select --install" in (raised.value.suggestion or "")


def test_legacy_cache_and_changed_source_with_older_mtime_recompile(monkeypatch, tmp_path):
    source, binary = tmp_path / "source.swift", tmp_path / "helper"
    source.write_text("old")
    binary.write_text("legacy")
    calls = []
    compile_fixture(monkeypatch, calls)
    os.utime(source, (1, 1))
    os.utime(binary, (2, 2))
    old_path = ensure_swift_helper(source, binary)
    assert old_path.read_text() == "old"
    assert ensure_swift_helper(source, binary) == old_path
    source.write_text("fixed")
    os.utime(source, (1, 1))
    fixed_path = ensure_swift_helper(source, binary)
    assert fixed_path != old_path
    assert fixed_path.read_text() == "fixed"
    assert old_path.read_text() == "old"
    assert binary.read_text() == "legacy"
    assert len(calls) == 2


@pytest.mark.parametrize("failure", ["error", "timeout", "source_changed"])
def test_failed_build_preserves_existing_executable_and_cache(monkeypatch, tmp_path, failure):
    source, binary = tmp_path / "source.swift", tmp_path / "helper"
    source.write_text("new")
    binary.write_text("old")
    stamp = tmp_path / "helper.source.sha256"
    stamp.write_text("previous")

    def compile(command, **kwargs):
        Path(command[-1]).write_text("partial")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, 300)
        if failure == "source_changed":
            source.write_text("changed again")
        return subprocess.CompletedProcess(command, 1 if failure == "error" else 0, stdout="", stderr="failed")

    monkeypatch.setattr(subprocess, "run", compile)
    with pytest.raises(NativeHelperError):
        ensure_swift_helper(source, binary)
    assert binary.read_text() == "old" and stamp.read_text() == "previous"
    assert not list(tmp_path.rglob(".*.swift"))
    assert not list(tmp_path.glob(".helper-*"))


def test_concurrent_builds_install_only_complete_binaries(monkeypatch, tmp_path):
    source, binary = tmp_path / "source.swift", tmp_path / "helper"
    source.write_text("complete")
    calls = []
    compile_fixture(monkeypatch, calls)
    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(lambda _: ensure_swift_helper(source, binary), range(4)))
    assert len(set(paths)) == 1
    assert paths[0].read_text() == "complete"
    assert ensure_swift_helper(source, binary) == paths[0]
    assert not list(tmp_path.rglob(".*.swift"))
    assert not list(tmp_path.glob(".helper-*"))


@pytest.mark.parametrize("app_bundle", [False, True])
@pytest.mark.parametrize("hard_link_errno", [None, *sorted({errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM})])
def test_distinct_source_versions_keep_their_returned_executables(monkeypatch, tmp_path, app_bundle, hard_link_errno):
    # Delay execution until BOTH versions have installed. A lock around a shared
    # binary + stamp cannot pass this: the returned shared path changes later.
    binary = tmp_path / "helper"
    if app_bundle:
        binary = tmp_path / "helper.app" / "Contents" / "MacOS" / "helper"
    sources = [tmp_path / "old.swift", tmp_path / "new.swift"]
    for source, version in zip(sources, ["old", "new"], strict=True):
        source.write_text(f"#!/bin/sh\necho {version}\n")
    real_run = subprocess.run
    compile_fixture(monkeypatch, [])
    if hard_link_errno is not None:
        def unavailable(*args):
            raise OSError(hard_link_errno, "hard links unavailable")
        monkeypatch.setattr(os, "link", unavailable)
    installed = Barrier(2)

    def compile_and_execute(source):
        executable = ensure_swift_helper(source, binary)
        installed.wait(timeout=5)
        result = real_run([str(executable)], capture_output=True, text=True, check=True, timeout=5)
        return executable, result.stdout.strip()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compile_and_execute, sources))
    assert [result[1] for result in results] == ["old", "new"]
    assert results[0][0] != results[1][0]
    for source, (executable, _) in zip(sources, results, strict=True):
        assert ensure_swift_helper(source, binary) == executable
        assert swift_helper_path(source, binary) == executable
    if app_bundle:
        assert results[0][0].parent.parent != results[1][0].parent.parent
    assert not list(tmp_path.rglob(".*.swift"))


def test_compiler_uses_hashed_snapshot_when_source_changes_and_changes_back(monkeypatch, tmp_path):
    source, binary = tmp_path / "source.swift", tmp_path / "helper"
    source.write_text("old")

    def compile(command, **kwargs):
        assert Path(command[-3]) != source
        source.write_text("new")
        Path(command[-1]).write_bytes(Path(command[-3]).read_bytes())
        source.write_text("old")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", compile)
    assert ensure_swift_helper(source, binary).read_text() == "old"


@pytest.mark.parametrize("link_error", sorted({errno.ENOTSUP, errno.EOPNOTSUPP}))
def test_no_link_or_exclusive_rename_has_actionable_error_and_cleans_temps(monkeypatch, tmp_path, link_error):
    source, binary = tmp_path / "source.swift", tmp_path / "helper"
    source.write_text("new")
    binary.write_text("legacy executable")
    compile_fixture(monkeypatch, [])

    def no_links(*args):
        raise OSError(link_error, "hard links unavailable")

    def no_rename(*args):
        raise OSError(errno.ENOTSUP, "exclusive rename unavailable")

    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr("apple_mcp_common.native.rename_without_replacement", no_rename)
    with pytest.raises(NativeHelperError) as error:
        ensure_swift_helper(source, binary)
    assert error.value.error_code == "HELPER_CACHE_INSTALL_FAILED"
    assert "helper build directory" in error.value.suggestion
    assert binary.read_text() == "legacy executable"
    assert not swift_helper_path(source, binary).exists()
    assert not list(tmp_path.rglob(".*"))


def test_same_source_fallback_publish_never_replaces_the_winner(monkeypatch, tmp_path):
    source, binary = tmp_path / "source.swift", tmp_path / "helper"
    source.write_text("same source")
    barrier = Barrier(4)

    def compile(command, **kwargs):
        Path(command[-1]).write_bytes(Path(command[-3]).read_bytes())
        barrier.wait(timeout=5)
        return subprocess.CompletedProcess(command, 0, "", "")

    def no_links(*args):
        raise OSError(errno.ENOTSUP, "hard links unavailable")

    monkeypatch.setattr(subprocess, "run", compile)
    monkeypatch.setattr(os, "link", no_links)
    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(lambda _: ensure_swift_helper(source, binary), range(4)))
    assert len(set(paths)) == 1
    assert paths[0].read_text() == "same source"
    assert not list(tmp_path.rglob(".*"))


RELAUNCHING_HELPER = """
import signal, subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(sys.argv[1], "w").write(str(child.pid))

def stop(number, frame):
    child.send_signal(number)
    child.wait()
    sys.exit(1)

signal.signal(signal.SIGTERM, stop)
child.wait()
"""


def test_a_timed_out_helper_takes_its_relaunched_child_with_it(tmp_path) -> None:
    pid_file = tmp_path / "child.pid"
    with pytest.raises(subprocess.TimeoutExpired):
        run_helper([sys.executable, "-c", RELAUNCHING_HELPER, str(pid_file)], timeout=1)

    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_run_helper_returns_output_and_status() -> None:
    completed = run_helper([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"], timeout=30)

    assert (completed.returncode, completed.stdout, completed.stderr) == (3, "out\n", "err\n")
