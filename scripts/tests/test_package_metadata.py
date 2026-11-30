"""PyPI metadata: each package page must stand on its own.

PyPI renders a package's README as its project page. Links there resolve
against pypi.org, so a relative link that works on GitHub is a 404 on PyPI.
"""

from __future__ import annotations

import re
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = sorted(path.parent for path in ROOT.glob("*/pyproject.toml"))
REPOSITORY = "https://github.com/JonathanRReed/Apple-MCPs"
# A Markdown link or image target that is not absolute, an anchor, or mail.
RELATIVE_TARGET = re.compile(r"\]\((?!https?://|#|mailto:)([^)\s]+)")
HTML_RELATIVE_TARGET = re.compile(r"""(?:href|src)=["'](?!https?://|#|mailto:)([^"']+)""")


def project(package: Path) -> dict:
    return tomllib.loads((package / "pyproject.toml").read_text())["project"]


class PackageMetadataTests(unittest.TestCase):
    def test_twelve_packages_are_checked(self) -> None:
        self.assertEqual(len(PACKAGES), 12)

    def test_readme_links_work_from_pypi(self) -> None:
        for package in PACKAGES:
            readme = (package / "README.md").read_text()
            relative = RELATIVE_TARGET.findall(readme) + HTML_RELATIVE_TARGET.findall(readme)
            with self.subTest(package=package.name):
                self.assertEqual(relative, [], f"use {REPOSITORY}/blob/main/... so the link also works on pypi.org")

    def test_project_urls_point_at_this_package(self) -> None:
        for package in PACKAGES:
            urls = project(package)["urls"]
            with self.subTest(package=package.name):
                self.assertEqual(urls["Homepage"], REPOSITORY)
                self.assertEqual(urls["Repository"], REPOSITORY)
                self.assertEqual(urls["Documentation"], f"{REPOSITORY}/tree/main/{package.name}#readme")
                self.assertEqual(urls["Changelog"], f"{REPOSITORY}/blob/main/CHANGELOG.md")
                self.assertEqual(urls["Issues"], f"{REPOSITORY}/issues")
                self.assertEqual(urls["Security"], f"{REPOSITORY}/blob/main/SECURITY.md")

    def test_search_metadata_is_filled_in(self) -> None:
        for package in PACKAGES:
            meta = project(package)
            with self.subTest(package=package.name):
                self.assertEqual(meta["authors"], [{"name": "Jonathan R. Reed"}])
                self.assertIn("mcp", meta["keywords"])
                self.assertIn("model-context-protocol", meta["keywords"])
                self.assertEqual(len(meta["keywords"]), len(set(meta["keywords"])))
                self.assertIn("Operating System :: MacOS", meta["classifiers"])
                self.assertEqual(len(meta["classifiers"]), len(set(meta["classifiers"])))
                self.assertEqual(meta["readme"], "README.md")

    def test_server_descriptions_say_what_they_are(self) -> None:
        for package in PACKAGES:
            if package.name == "AppleMCPCommon":
                continue
            with self.subTest(package=package.name):
                self.assertIn("MCP server", project(package)["description"])
                self.assertIn("macOS", project(package)["description"])


if __name__ == "__main__":
    unittest.main()
