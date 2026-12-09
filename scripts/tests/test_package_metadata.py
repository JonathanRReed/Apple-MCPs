"""PyPI metadata: each package page must stand on its own.

PyPI renders a package's README as its project page. Links there resolve
against pypi.org, so a relative link that works on GitHub is a 404 on PyPI.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = sorted(path.parent for path in ROOT.glob("*/pyproject.toml"))
REPOSITORY = "https://github.com/JonathanRReed/Apple-MCPs"
# A Markdown link or image target that is not absolute, an anchor, or mail.
RELATIVE_TARGET = re.compile(r"\]\((?!https?://|#|mailto:)([^)\s]+)")
HTML_RELATIVE_TARGET = re.compile(r"""(?:href|src)=["'](?!https?://|#|mailto:)([^"']+)""")


class PackageMetadataTests(unittest.TestCase):
    def test_readme_links_work_from_pypi(self) -> None:
        for package in PACKAGES:
            readme = (package / "README.md").read_text()
            relative = RELATIVE_TARGET.findall(readme) + HTML_RELATIVE_TARGET.findall(readme)
            with self.subTest(package=package.name):
                self.assertEqual(relative, [], f"use {REPOSITORY}/blob/main/... so the link also works on pypi.org")

    def test_readme_carries_the_registry_ownership_marker(self) -> None:
        # The MCP Registry looks for this exact comment on the PyPI page.
        for server in ROOT.glob("*/server.json"):
            package = server.parent
            with self.subTest(package=package.name):
                marker = f"<!-- mcp-name: {json.loads(server.read_text())['name']} -->"
                self.assertTrue(marker in (package / "README.md").read_text(), f"README.md must contain {marker}")
                self.assertIn('readme = "README.md"', (package / "pyproject.toml").read_text())


if __name__ == "__main__":
    unittest.main()
