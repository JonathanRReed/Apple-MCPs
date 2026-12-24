"""PyPI metadata: each package page must stand on its own.

PyPI renders a package's README as its project page. Links there resolve
against pypi.org, so a relative link that works on GitHub is a 404 on PyPI.
"""

from __future__ import annotations

import json
import re
import unittest
from importlib import import_module
from pathlib import Path

from apple_mcp_common.server import ICON_ROOT

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = sorted(path.parent for path in ROOT.glob("*/pyproject.toml"))
REPOSITORY = "https://github.com/JonathanRReed/Apple-MCPs"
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

    def test_servers_introduce_themselves_like_their_listings(self) -> None:
        for manifest_path in ROOT.glob("*/manifest.json"):
            package = manifest_path.parent
            manifest = json.loads(manifest_path.read_text())
            listing = json.loads((package / "server.json").read_text())
            module = next(package.glob("src/*/tools.py")).parent.name
            tools = import_module(f"{module}.tools")
            server = tools.create_server() if module == "apple_mail_mcp" else tools.mcp
            with self.subTest(package=package.name):
                self.assertEqual(server.title, manifest["display_name"])
                self.assertEqual(server.description, listing["description"])
                self.assertEqual(server.website_url, listing["websiteUrl"])
                self.assertEqual([icon.src for icon in server.icons], [f"{ICON_ROOT}/{package.name}/icon.png"])
                self.assertTrue((package / "icon.png").is_file())


if __name__ == "__main__":
    unittest.main()
