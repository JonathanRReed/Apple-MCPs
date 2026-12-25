"""Run the native helper's date and tag code under other calendars, without opening a calendar store."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="EventKit requires macOS")

PROBE = r"""
@main
struct LanguageProbe {
    static func main() throws {
        let date = try ApplePIMBridge.parseDate("2026-12-29")
        let parts = ApplePIMBridge.dateComponents(for: date, allDay: true)
        let found: [String: Any] = [
            "gregorian": Calendar.current.identifier == .gregorian,
            "parts": [parts.year!, parts.month!, parts.day!],
            "text": ApplePIMBridge.dueDateText(date, dueAllDay: true)!,
            "tags": ApplePIMBridge.parseTags(from: "#Einkäufe #niño,#工作 #काम #عمل #a-b_1 x#no"),
        ]
        FileHandle.standardOutput.write(try JSONSerialization.data(withJSONObject: found))
    }
}
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    compiler = shutil.which("swiftc")
    if compiler is None:
        pytest.skip("Swift compiler is required")
    directory = tmp_path_factory.mktemp("language-probe")
    bridge = (Path(__file__).parents[1] / "src/apple_calendar_mcp/apple_pim_bridge.swift").read_text()
    source = directory / "probe.swift"
    source.write_text(bridge.replace("@main\nstruct ApplePIMBridge", "struct ApplePIMBridge", 1) + PROBE)
    built = subprocess.run([compiler, "-parse-as-library", str(source), "-o", str(directory / "probe")], capture_output=True, text=True, timeout=120)
    assert built.returncode == 0, built.stderr
    return directory / "probe"


@pytest.mark.parametrize(("locale", "gregorian"), [
    ("de_DE", True), ("zh_CN", True), ("hi_IN", True),
    ("ar_SA@calendar=islamic-umalqura", False), ("th_TH@calendar=buddhist", False),
])
def test_dates_and_tags_do_not_depend_on_the_mac_language(probe, locale, gregorian):
    completed = subprocess.run([str(probe), "-AppleLocale", locale], capture_output=True, text=True, check=False, timeout=20)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {
        "gregorian": gregorian,
        "parts": [2026, 12, 29],
        "text": "2026-12-29",
        "tags": ["Einkäufe", "niño", "工作", "काम", "عمل", "a-b_1"],
    }
