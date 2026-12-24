import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from apple_notes_mcp.notes_bridge import AppleNotesBridge

pytestmark = pytest.mark.skipif(sys.platform != 'darwin', reason='AppleScript requires macOS')

SCRIPTS = Path(__file__).parents[1] / 'src/apple_notes_mcp/applescripts'


@pytest.fixture
def timezone(monkeypatch):
    def use(name):
        monkeypatch.setenv('TZ', name)
        time.tzset()

    yield use
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize('script', ['get_note', 'list_notes'])
@pytest.mark.parametrize(('zone', 'locale'), [
    ('UTC', 'en_US'),
    ('Europe/Berlin', 'de_DE'),
    ('America/New_York', 'th_TH@calendar=buddhist'),
    ('Australia/Lord_Howe', 'en_US'),
])
def test_note_dates_become_the_same_epoch_in_any_zone_and_locale(script, zone, locale, tmp_path, timezone):
    epochs = [0, -2208988800, 536870912, 1710055800, 1720000000, 32503680000]
    source = (SCRIPTS / f'{script}.applescript').read_text()
    handler = 'on local_iso_date(' + source.split('on local_iso_date(', 1)[1].split('end local_iso_date', 1)[0] + 'end local_iso_date'
    probe = tmp_path / 'dates.applescript'
    probe.write_text(f'''use framework "Foundation"
use scripting additions
on run argv
    set found to {{}}
    repeat with epoch in {{{', '.join(map(str, epochs))}}}
        set inputDate to (current application's NSDate's dateWithTimeIntervalSince1970:(epoch as real)) as date
        set end of found to quote & my local_iso_date(inputDate) & quote
    end repeat
    set AppleScript's text item delimiters to ","
    return "[" & (found as text) & "]"
end run
''' + handler)
    timezone(zone)
    result = subprocess.run([shutil.which('osascript'), str(probe), '-AppleLocale', locale], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    bridge = AppleNotesBridge(SCRIPTS)
    assert [bridge._epoch({'created_local': text}, 'created') for text in json.loads(result.stdout)] == epochs


def test_a_date_notes_would_not_give_stays_zero():
    bridge = AppleNotesBridge(SCRIPTS)
    assert bridge._epoch({'created_local': ''}, 'created') == 0
    assert bridge._epoch({'created_local': 'not a date'}, 'created') == 0
    assert bridge._epoch({'created_epoch': 12}, 'created') == 12
