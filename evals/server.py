"""Run the real unified server over the fake world. Usage: server.py ROOT REPO [--self-test]"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard

ROOT, REPO = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()

if __name__ == "__main__":
    os.chdir(ROOT)
    guard.install(ROOT, REPO)
    if "--self-test" in sys.argv:
        print(json.dumps(guard.escape_attempts()))
        sys.exit()
    from fakes import FakeMac, fake_popen

    # Before any product import, so `from subprocess import run` is covered too.
    subprocess.Popen = fake_popen(FakeMac(ROOT))
    shutil.which = lambda name, **_options: f"/usr/bin/{name}"
    from apple_agent_mcp import tools

    assert Path(tools.__file__).is_relative_to(REPO), f"{tools.__file__} is not the version under test"
    if os.environ.get("EVAL_INSTRUCTIONS") == "off":
        tools.mcp._lowlevel_server.instructions = None
    if os.environ.get("EVAL_SETTLED"):
        tools.contacts_search_contacts("nobody")  # Messages shows names only once a Contacts tool has built its helper.
    tools.main()
