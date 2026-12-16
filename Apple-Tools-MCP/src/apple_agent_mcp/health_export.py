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
from typing import Any, BinaryIO, Literal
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
            matches = [entry for entry in archive.infolist() if entry.filename.rsplit("/", 1)[-1] == "export.xml"]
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


def _scan(stream: BinaryIO, metric: Metric, limit: int, start: date | None, end: date | None) -> dict[str, Any]:
    tag = {"workouts": "Workout", "activity_rings": "ActivitySummary"}.get(metric, "Record")
    latest: list[tuple[datetime, int, dict[str, Any]]] = []
    first = start.isoformat() if start else None
    last = end.isoformat() if end else None
    count = depth = 0
    exported = None
    workout: dict[str, Any] | None = None

    def on_start(name: str, attrs: dict[str, str]) -> None:
        nonlocal depth, exported, count, workout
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
        if name != tag or (tag == "Record" and attrs.get("type") != _RECORDS[metric]):
            return
        if tag == "ActivitySummary":
            day = attrs.get("dateComponents", "").strip()
            if not day or (first and day < first) or (last and day > last):
                return
            timestamp = datetime.fromisoformat(day).replace(tzinfo=UTC)
        else:
            raw = attrs["startDate"]
            if (first and raw[:10] < first) or (last and raw[:10] > last):
                return
            timestamp = datetime.fromisoformat(raw.replace(" +", "+").replace(" -", "-"))
            if timestamp.tzinfo is None:
                raise ValueError
        count += 1
        if len(latest) == limit and timestamp < latest[0][0]:
            return
        row: dict[str, Any] = attrs
        if tag == "Workout":
            row.pop("statistics", None)
            row["activity"] = attrs["workoutActivityType"].removeprefix("HKWorkoutActivityType")
            workout = row
        entry = (timestamp, count, row)
        if len(latest) == limit:
            heapq.heapreplace(latest, entry)
        else:
            heapq.heappush(latest, entry)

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
    fields = _FIELDS[tag] + (("activity", "statistics") if tag == "Workout" else ())
    items = [{key: row[key] for key in fields if key in row} for _, _, row in sorted(latest, reverse=True)]
    return {
        "ok": True,
        "metric": metric,
        "exported_at": exported,
        "matched": count,
        "truncated": count > limit,
        "items": items,
    }


def _revision(path: Path) -> tuple[int, ...]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


_scan_lock = Lock()


@lru_cache(maxsize=1)
def _snapshot(path: Path, revision: tuple[int, ...]):
    # Only the latest observed revision owns a cache. Never retain the raw XML.
    @lru_cache(maxsize=8)
    def query(metric: Metric, limit: int, start: date | None, end: date | None) -> dict[str, Any]:
        with _open_export(path) as stream:
            result = _scan(stream, metric, limit, start, end)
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
            return _snapshot(path, _revision(path))(metric, limit, start, end)
    except (OSError, ValueError, LookupError, EOFError, RuntimeError, expat.ExpatError, zipfile.BadZipFile, zlib.error):
        _snapshot.cache_clear()
        return AppleErrorResponse(
            error=AppleToolError(
                error_code="HEALTH_EXPORT_INVALID",
                message="Cannot read the configured Health export. Check the file or export again from iPhone.",
            )
        )
