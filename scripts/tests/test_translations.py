"""The translated READMEs keep the commands, settings and links of the English one."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TRANSLATIONS = sorted((ROOT / "docs/i18n").glob("README.*.md"))
FENCE = re.compile(r"^```.*?^```$", re.MULTILINE | re.DOTALL)


def _untranslated(path: Path) -> dict[str, object]:
    text = path.read_text()
    prose = FENCE.sub("", text)
    links = {link if "://" in link else os.path.relpath(path.parent / link, ROOT) for link in re.findall(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)", prose)}
    return {
        "code blocks": FENCE.findall(text),
        "inline code": set(re.findall(r"`([^`\n]+)`", prose)),
        "links": {link for link in links if not link.startswith("docs/i18n/") and link != "README.md"},
        "sections": len(re.findall(r"^## ", prose, re.MULTILINE)),
        "apps": len(re.findall(r"^\| \[", prose, re.MULTILINE)),
    }


@pytest.mark.parametrize("path", TRANSLATIONS, ids=lambda path: path.name)
def test_a_translated_readme_keeps_the_commands_settings_and_links(path: Path) -> None:
    assert _untranslated(path) == _untranslated(ROOT / "README.md")
