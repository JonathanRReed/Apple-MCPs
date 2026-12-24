from collections.abc import Iterable
from datetime import datetime, time, timedelta


def parse_iso_datetime(value: str) -> datetime:
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.astimezone()
    return parsed


def free_periods(
    busy: Iterable[tuple[datetime, datetime]], start: datetime, end: datetime, shortest: timedelta, daily_hours: tuple[time, time] | None,
) -> list[tuple[datetime, datetime]]:
    """The gaps between busy times that last at least shortest, inside daily_hours of the Mac's time zone when given."""
    windows = [(start, end)]
    if daily_hours is not None:
        first = start.astimezone().date()
        days = [first + timedelta(days=offset) for offset in range((end.astimezone().date() - first).days + 1)]
        # astimezone() on each date's own wall time picks the offset for that date, so daylight saving changes are right.
        opens, closes = daily_hours
        windows = [
            (max(start, datetime.combine(day, opens).astimezone()), min(end, datetime.combine(day, closes).astimezone())) for day in days
        ]
    # An event with no length takes no time and must not split a gap in two.
    ordered = sorted((busy_start, busy_end) for busy_start, busy_end in busy if busy_start < busy_end)
    free = []
    for cursor, window_end in windows:
        for busy_start, busy_end in ordered:
            if busy_start >= window_end:
                break
            if busy_start - cursor >= shortest:
                free.append((cursor, busy_start))
            cursor = max(cursor, busy_end)
        if window_end - cursor >= shortest:
            free.append((cursor, window_end))
    return free
