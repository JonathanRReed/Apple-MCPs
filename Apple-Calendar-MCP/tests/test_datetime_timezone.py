import time
from datetime import datetime

import pytest

from apple_calendar_mcp.utils import epoch_seconds_to_iso, parse_iso_datetime

_WINTER_NOON = "2027-01-04T12:00:00-06:00"
_SUMMER_NOON = "2027-07-04T12:00:00-05:00"


@pytest.fixture
def chicago_timezone(monkeypatch):
    try:
        with monkeypatch.context() as context:
            context.setenv("TZ", "America/Chicago")
            time.tzset()
            yield
    finally:
        time.tzset()


def test_naive_datetime_uses_offset_on_event_date(chicago_timezone) -> None:
    for expected in (_WINTER_NOON, _SUMMER_NOON):
        assert parse_iso_datetime(expected[:-6]).isoformat() == expected


def test_naive_datetime_resolves_wall_times_at_dst_transitions(chicago_timezone) -> None:
    repeated = parse_iso_datetime("2027-11-07T01:30:00")
    missing = parse_iso_datetime("2027-03-14T02:30:00")

    assert repeated.isoformat() in {"2027-11-07T01:30:00-05:00", "2027-11-07T01:30:00-06:00"}
    assert missing.isoformat() in {"2027-03-14T01:30:00-06:00", "2027-03-14T03:30:00-05:00"}


def test_epoch_formatting_uses_offset_on_event_date(chicago_timezone) -> None:
    for expected in (_WINTER_NOON, _SUMMER_NOON):
        timestamp = datetime.fromisoformat(expected).timestamp()
        assert epoch_seconds_to_iso(timestamp) == expected
