"""Checks on tracked text that used to be rules in CONTRIBUTING.md."""

from __future__ import annotations

import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TRACKED = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
REPO_URL = re.compile(r"https://github\.com/JonathanRReed/Apple-MCPs/(?:blob|tree)/main/([^)#\s]+)")
LINK = re.compile(r"\]\(([^)\s]+)\)")
# A home folder other than the placeholders docs and tests use.
HOME_PATH = re.compile(r"/Users/(?!(?:you|test|Shared)/)[A-Za-z0-9._-]+/")


class RepoTextTests(unittest.TestCase):
    def test_markdown_links_point_at_tracked_files(self) -> None:
        targets = set(TRACKED) | {str(Path(path).parent) for path in TRACKED}
        for doc in (path for path in TRACKED if path.endswith(".md")):
            for link in LINK.findall((ROOT / doc).read_text()):
                repo = REPO_URL.match(link)
                if repo:
                    target = repo.group(1)
                elif re.match(r"[a-z]+:|#", link):
                    continue
                else:
                    target = os.path.normpath(Path(doc).parent / link.split("#")[0])
                with self.subTest(doc=doc, link=link):
                    self.assertTrue(target.rstrip("/") in targets, f"{target} is not a tracked file or folder")

    def test_no_machine_specific_home_paths(self) -> None:
        for path in TRACKED:
            try:
                text = (ROOT / path).read_text()
            except (UnicodeDecodeError, FileNotFoundError):
                continue
            with self.subTest(path=path):
                self.assertIsNone(HOME_PATH.search(text), "use /Users/you/ in docs and /Users/test/ in tests")


if __name__ == "__main__":
    unittest.main()
