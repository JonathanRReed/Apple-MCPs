"""Prepare a version of the server and a fresh fake Mac, and say how to start one over the other."""

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import guard
import world

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("EVAL_REPO", HERE.parent))  # which version the tests in this folder run against
MORNING = 9


def morning() -> tuple[str, datetime]:
    """A timezone where it is now nine something in the morning, so "today" always has a day left in it."""
    utc_now = datetime.now(UTC)
    offset = (MORNING - utc_now.hour + 11) % 24 - 11
    return f"Etc/GMT{-offset:+d}", utc_now.astimezone(timezone(timedelta(hours=offset)))


def checkout(ref: str, work: Path) -> Path:
    """A folder with that version and its own environment. ``ref`` is a folder or anything git can name."""
    repo = Path(ref).resolve()
    if not (repo / "Apple-Tools-MCP").is_dir():
        sha = subprocess.run(["git", "-C", str(HERE), "rev-parse", "--short", f"{ref}^{{commit}}"], capture_output=True, text=True, check=True).stdout.strip()
        repo = work / f"src-{sha}"
        # Repeating a finished build is quick, and it repairs one that was interrupted.
        repo.mkdir(parents=True, exist_ok=True)
        archive = subprocess.run(["git", "-C", str(HERE.parent), "archive", sha], capture_output=True, check=True).stdout
        subprocess.run(["tar", "-x", "-C", str(repo)], input=archive, check=True)
        subprocess.run(["uv", "sync", "--all-packages", "--no-dev", "--project", str(repo)], check=True, capture_output=True)
    if not (repo / ".venv").exists():
        raise SystemExit(f"{repo} has no .venv: run `uv sync --all-packages` there first")
    return repo


def fresh_mac(root: Path, now: datetime, faults: dict | None = None) -> dict:
    shutil.rmtree(root, ignore_errors=True)
    (root / "home").mkdir(parents=True)
    (root / "tmp").mkdir()
    (root / "home/Library/Messages/Attachments").mkdir(parents=True)
    state = world.build(now)
    state["faults"] = faults or {}
    (root / "world.json").write_text(json.dumps(state, indent=1))
    world.write_files(root / "home")
    world.write_chat_db(state, root / "home/Library/Messages/chat.db")
    return state


def server_command(root: Path, repo: Path, zone: str, env: dict[str, str], *extra: str) -> list[str]:
    """Start the eval server with an empty environment, a temporary home and the sandbox."""
    root, python = root.resolve(), repo / ".venv/bin/python"
    profile = root / "sandbox.sb"
    profile.write_text(guard.sandbox_profile(root, repo, python))
    variables = {"HOME": str(root / "home"), "TMPDIR": str(root / "tmp"), "TZ": zone, "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", **env}
    return [
        "/usr/bin/env", "-i", *(f"{key}={value}" for key, value in variables.items()),
        "/usr/bin/sandbox-exec", "-f", str(profile), str(python), "-B", os.fspath(HERE / "server.py"), str(root), str(repo), *extra,
    ]
