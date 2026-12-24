"""Read selected fields from an iPhone Health export without extracting its files."""

from __future__ import annotations

import heapq
import zipfile
import zlib
from contextlib import contextmanager
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Any, BinaryIO, Literal, get_args
from xml.parsers import expat

from apple_agent_mcp.config import load_settings
from apple_agent_mcp.models import AppleErrorResponse, AppleToolError

Metric = Literal[
    "workouts",
    "activity_rings",
    "steps",
    "heart_rate",
    "resting_heart_rate",
    "walking_running_distance",
    "active_energy",
    "sleep",
]
_RECORDS = {
    "steps": "HKQuantityTypeIdentifierStepCount",
    "heart_rate": "HKQuantityTypeIdentifierHeartRate",
    "resting_heart_rate": "HKQuantityTypeIdentifierRestingHeartRate",
    "walking_running_distance": "HKQuantityTypeIdentifierDistanceWalkingRunning",
    "active_energy": "HKQuantityTypeIdentifierActiveEnergyBurned",
    "sleep": "HKCategoryTypeIdentifierSleepAnalysis",
}
_TAGS = {"workouts": "Workout", "activity_rings": "ActivitySummary"}
_MAX_ITEMS = 100  # The tool's largest limit. A smaller limit takes the start of the same list.
_FIELDS = {
    "Record": ("startDate", "endDate", "value", "unit"),
    "Workout": (
        "startDate",
        "endDate",
        "duration",
        "durationUnit",
        "totalDistance",
        "totalDistanceUnit",
        "totalEnergyBurned",
        "totalEnergyBurnedUnit",
    ),
    "ActivitySummary": (
        "dateComponents",
        "activeEnergyBurned",
        "activeEnergyBurnedGoal",
        "activeEnergyBurnedUnit",
        "appleExerciseTime",
        "appleExerciseTimeGoal",
        "appleStandHours",
        "appleStandHoursGoal",
        "appleMoveTime",
        "appleMoveTimeGoal",
    ),
}


@contextmanager
def _open_export(path: Path):
    if not path.is_absolute() or not path.is_file():
        raise ValueError
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            found = {entry: entry.filename.rsplit("/", 1)[-1] for entry in archive.infolist() if entry.filename.endswith(".xml")}
            # iPhones in other languages translate the name, for example to exportar.xml.
            matches = [entry for entry, name in found.items() if name == "export.xml"] or [entry for entry, name in found.items() if not name.endswith("_cda.xml")]
            if len(matches) != 1:
                raise ValueError
            with archive.open(matches[0]) as stream:
                yield stream
    elif path.suffix.lower() == ".xml":
        with path.open("rb") as stream:
            yield stream
    else:
        raise ValueError


def _reject_entity(*args):
    # Apple includes a DTD. Its element declarations do not require custom entities.
    raise ValueError


class _Collector:
    """The newest rows of one metric. A bad row fails its own metric and no other."""

    def __init__(self, tag: str, first: str | None, last: str | None) -> None:
        self.tag, self.first, self.last = tag, first, last
        self.latest: list[tuple[datetime, int, dict[str, Any]]] = []
        self.count = 0
        self.failure: Exception | None = None

    def add(self, attrs: dict[str, str]) -> dict[str, Any] | None:
        """Keep the row if it is among the newest, and return it when it was kept."""
        first, last = self.first, self.last
        if self.tag == "ActivitySummary":
            day = attrs.get("dateComponents", "").strip()
            if not day or (first and day < first) or (last and day > last):
                return None
            timestamp = datetime.fromisoformat(day).replace(tzinfo=UTC)
        else:
            raw = attrs["startDate"]
            if (first and raw[:10] < first) or (last and raw[:10] > last):
                return None
            timestamp = datetime.fromisoformat(raw.replace(" +", "+").replace(" -", "-"))
            if timestamp.tzinfo is None:
                raise ValueError
        self.count += 1
        full = len(self.latest) == _MAX_ITEMS
        if full and timestamp < self.latest[0][0]:
            return None
        row: dict[str, Any] = attrs
        if self.tag == "Workout":
            row.pop("statistics", None)
            row["activity"] = attrs["workoutActivityType"].removeprefix("HKWorkoutActivityType")
        entry = (timestamp, self.count, row)
        if full:
            heapq.heapreplace(self.latest, entry)
        else:
            heapq.heappush(self.latest, entry)
        return row

    def items(self) -> list[dict[str, Any]]:
        fields = _FIELDS[self.tag] + (("activity", "statistics") if self.tag == "Workout" else ())
        return [{key: row[key] for key in fields if key in row} for _, _, row in sorted(self.latest, reverse=True)]


def _scan(stream: BinaryIO, start: date | None, end: date | None) -> dict[str, dict[str, Any] | Exception]:
    """Read every metric in one pass, because parsing the file is nearly all of the work."""
    first = start.isoformat() if start else None
    last = end.isoformat() if end else None
    collectors = {metric: _Collector(_TAGS.get(metric, "Record"), first, last) for metric in get_args(Metric)}
    by_record_type = {kind: collectors[metric] for metric, kind in _RECORDS.items()}
    by_tag = {tag: collectors[metric] for metric, tag in _TAGS.items()}
    depth = 0
    exported = None
    workout: dict[str, Any] | None = None

    def on_start(name: str, attrs: dict[str, str]) -> None:
        nonlocal depth, exported, workout
        depth += 1
        if depth == 1 and name != "HealthData":
            raise ValueError
        if depth == 3 and workout is not None and name == "WorkoutStatistics":
            kind = attrs.get("type", "").removeprefix("HKQuantityTypeIdentifier")
            if (kind.startswith("Distance") or kind == "ActiveEnergyBurned") and "sum" in attrs:
                workout.setdefault("statistics", {})[kind] = {"sum": attrs["sum"], "unit": attrs.get("unit")}
        if depth != 2:
            return
        if name == "ExportDate":
            exported = attrs.get("value")
        collector = by_record_type.get(attrs.get("type", "")) if name == "Record" else by_tag.get(name)
        if collector is None or collector.failure is not None:
            return
        try:
            row = collector.add(attrs)
        except (ValueError, LookupError) as exc:
            collector.failure = exc
            return
        if name == "Workout":
            workout = row

    def on_end(name: str) -> None:
        nonlocal depth, workout
        if depth == 2:
            workout = None
        depth -= 1

    parser = expat.ParserCreate()
    parser.EntityDeclHandler = _reject_entity
    parser.ExternalEntityRefHandler = _reject_entity
    parser.StartElementHandler = on_start
    parser.EndElementHandler = on_end
    while chunk := stream.read(1 << 20):
        parser.Parse(chunk, False)
    parser.Parse(b"", True)
    return {
        metric: collector.failure
        or {"ok": True, "metric": metric, "exported_at": exported, "matched": collector.count, "items": collector.items()}
        for metric, collector in collectors.items()
    }


def _revision(path: Path) -> tuple[int, ...]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


_scan_lock = Lock()


@lru_cache(maxsize=1)
def _snapshot(path: Path, revision: tuple[int, ...]):
    # Only the latest observed revision owns a cache. Never retain the raw XML.
    @lru_cache(maxsize=8)
    def query(start: date | None, end: date | None) -> dict[str, dict[str, Any] | Exception]:
        with _open_export(path) as stream:
            result = _scan(stream, start, end)
        if revision != _revision(path):
            raise ValueError
        return result

    return query


def read_export(
    metric: Metric, limit: int, start: date | None, end: date | None
) -> dict[str, Any] | AppleErrorResponse:
    configured = load_settings().health_export
    if not configured:
        _snapshot.cache_clear()
        return AppleErrorResponse(
            error=AppleToolError(
                error_code="HEALTH_EXPORT_DISABLED",
                message="Set APPLE_HEALTH_EXPORT to the absolute path of a Health export ZIP or XML file and restart the server.",
            )
        )
    if start and end and start > end:
        return AppleErrorResponse(
            error=AppleToolError(error_code="INVALID_DATE_RANGE", message="start_date must be on or before end_date.")
        )
    try:
        path = Path(configured)
        # Avoid parallel scans of the same large export.
        with _scan_lock:
            found = _snapshot(path, _revision(path))(start, end)[metric]
        if isinstance(found, Exception):
            raise found
        return found | {"truncated": found["matched"] > limit, "items": found["items"][:limit]}
    except (OSError, ValueError, LookupError, EOFError, RuntimeError, expat.ExpatError, zipfile.BadZipFile, zlib.error):
        _snapshot.cache_clear()
        return AppleErrorResponse(
            error=AppleToolError(
                error_code="HEALTH_EXPORT_INVALID",
                message="Cannot read the configured Health export. Check the file or export again from iPhone.",
            )
        )
