#!/usr/bin/env python3
"""Launch each built MCPB through its manifest command from an isolated directory."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

from mcp import StdioServerParameters
from protocol_smoke import check_server

ROOT = Path(__file__).resolve().parents[1]
MAX_CONCURRENCY = 3
MODE_TIMEOUT_SECONDS = 240
READ_TIMEOUT_SECONDS = 180


def _prepare_bundle(bundle: Path, destination: Path) -> StdioServerParameters:
    with zipfile.ZipFile(bundle) as archive:
        archive.extractall(destination)
    manifest = json.loads((destination / "manifest.json").read_text())
    config = manifest["server"]["mcp_config"]

    # Substitute settings the way the MCPB reference client does when the
    # user changed nothing: declared defaults only (booleans as "true"/"false").
    defaults = {
        f"${{user_config.{key}}}": (("true" if spec["default"] else "false") if isinstance(spec["default"], bool) else str(spec["default"]))
        for key, spec in manifest.get("user_config", {}).items()
        if "default" in spec
    }

    def expand(value: str) -> str:
        for placeholder, default in defaults.items():
            value = value.replace(placeholder, default)
        return value.replace("${__dirname}", str(destination)).replace("${HOME}", str(Path.home()))

    return StdioServerParameters(
        command=config["command"],
        args=[expand(arg) for arg in config.get("args", [])],
        env={key: expand(value) for key, value in config.get("env", {}).items()},
        cwd=destination,
    )


async def check_bundle(bundle: Path, temp_root: Path, semaphore: asyncio.Semaphore) -> list[str]:
    failures: list[str] = []
    async with semaphore:
        destination = temp_root / bundle.stem
        try:
            prepare = asyncio.create_task(asyncio.to_thread(_prepare_bundle, bundle, destination))
            try:
                parameters = await asyncio.shield(prepare)
            except asyncio.CancelledError:
                # A thread cannot be stopped. Wait for it, so that it does not
                # unpack into a folder that is being removed.
                await asyncio.wait([prepare])
                raise
        except Exception as exc:
            traceback.print_exception(exc, file=sys.stderr)
            detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            message = f"FAIL {bundle.name} setup: {detail}"
            print(message, flush=True)
            return [message]

        # Run both modes sequentially per bundle so two uv invocations never race
        # on the same extracted directory's .venv, and legacy reuses auto's env.
        for mode in ("auto", "legacy"):
            try:
                async with asyncio.timeout(MODE_TIMEOUT_SECONDS):
                    await check_server(bundle.name, mode, parameters, timeout=READ_TIMEOUT_SECONDS)
            except Exception as exc:
                traceback.print_exception(exc, file=sys.stderr)
                detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                message = f"FAIL {bundle.name} mode={mode}: {detail}"
                print(message, flush=True)
                failures.append(message)
    return failures


async def main() -> None:
    # Largest bundles first (e.g. apple-tools with vendored siblings) to reduce tail latency.
    bundles = sorted(
        (ROOT / "dist" / "mcpb").glob("*.mcpb"),
        key=lambda path: (-path.stat().st_size, path.name),
    )
    assert len(bundles) == 11, f"Expected 11 bundles, found {len(bundles)}"
    semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
    with tempfile.TemporaryDirectory(prefix="apple-mcpb-smoke-") as temp:
        temp_root = Path(temp)
        # A task group stops every bundle's server before the folder is removed.
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(check_bundle(bundle, temp_root, semaphore)) for bundle in bundles]
    failures = [failure for task in tasks for failure in task.result()]
    if failures:
        print("Failing bundle checks:\n" + "\n".join(failures), file=sys.stderr, flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
