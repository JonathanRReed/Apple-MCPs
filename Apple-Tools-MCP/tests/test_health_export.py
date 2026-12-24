import asyncio
from typing import get_args
from zipfile import ZipFile

import pytest
from mcp import Client

from apple_agent_mcp.config import load_settings
from apple_agent_mcp.tools import mcp

XML = """<?xml version="1.0"?>
<!DOCTYPE HealthData [<!ELEMENT HealthData ANY>]>
<HealthData>
<ExportDate value="2026-05-10 12:00:00 -0500"/>
<Me HKCharacteristicTypeIdentifierDateOfBirth="private"/>
<Workout startDate="2026-05-09 23:30:00 -0500" workoutActivityType="HKWorkoutActivityTypeRunning"
 duration="30" durationUnit="min" sourceName="private">
 <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" sum="5" unit="km"/>
 <WorkoutRoute><FileReference path="private"/></WorkoutRoute>
</Workout>
<Workout startDate="2026-05-08 09:00:00 -0500" workoutActivityType="HKWorkoutActivityTypeSwimming" totalDistance="1" totalDistanceUnit="km"/>
<Record type="HKQuantityTypeIdentifierStepCount" startDate="2026-05-09 09:00:00 -0500" value="31" unit="count" device="private"/>
<Record type="HKQuantityTypeIdentifierHeartRate" startDate="2026-05-09 10:00:00 -0500" value="75" unit="count/min"/>
<ActivitySummary dateComponents="2026-05-09" appleStandHours="9" appleStandHoursGoal="12"/>
</HealthData>"""


@pytest.fixture(autouse=True)
def export(tmp_path, monkeypatch):
    path = tmp_path / "export.xml"
    path.write_text(XML)
    monkeypatch.setenv("APPLE_HEALTH_EXPORT", str(path))
    load_settings.cache_clear()
    yield path
    load_settings.cache_clear()


def query(metric, **kwargs):
    async def call():
        async with Client(mcp) as client:
            return await client.call_tool("apple_get_health_data", {"metric": metric, **kwargs})

    result = asyncio.run(call())
    assert "private" not in str(result.content)
    return result.structured_content["result"]


def test_disabled(monkeypatch):
    monkeypatch.delenv("APPLE_HEALTH_EXPORT")
    assert query("steps")["error"]["error_code"] == "HEALTH_EXPORT_DISABLED"


def test_zip_workouts(export, monkeypatch):
    path = export.with_suffix(".zip")
    with ZipFile(path, "w") as archive:
        archive.writestr("apple_health_export/export.xml", XML)
        archive.writestr("apple_health_export/workout-routes/private.gpx", "private")
    monkeypatch.setenv("APPLE_HEALTH_EXPORT", str(path))
    result = query("workouts", limit=1)
    assert result["matched"] == 2 and result["truncated"]
    assert result["exported_at"] == "2026-05-10 12:00:00 -0500"
    assert result["items"] == [
        {
            "activity": "Running",
            "duration": "30",
            "durationUnit": "min",
            "startDate": "2026-05-09 23:30:00 -0500",
            "statistics": {"DistanceWalkingRunning": {"sum": "5", "unit": "km"}},
        }
    ]


@pytest.mark.parametrize(("names", "works"), [
    (["exportar.xml", "export_cda.xml"], True),
    (["\u5bfc\u51fa.xml"], True),
    (["export.xml", "notes.xml"], True),
    (["one.xml", "two.xml"], False),
    (["export_cda.xml"], False),
])
def test_zip_from_an_iphone_in_another_language(export, monkeypatch, names, works):
    path = export.with_suffix(".zip")
    with ZipFile(path, "w") as archive:
        for name in names:
            archive.writestr(f"apple_health_export/{name}", export.read_bytes())
    monkeypatch.setenv("APPLE_HEALTH_EXPORT", str(path))
    assert query("workouts").get("matched") == (2 if works else None)


def test_local_dates_and_legacy_distance():
    assert query("workouts", start_date="2026-05-09", end_date="2026-05-09")["matched"] == 1
    assert query("workouts", end_date="2026-05-08")["items"][0]["totalDistance"] == "1"
    assert query("workouts", start_date="2026-05-10")["items"] == []
    assert (
        query("workouts", start_date="2026-05-10", end_date="2026-05-08")["error"]["error_code"] == "INVALID_DATE_RANGE"
    )


def test_samples_and_rings():
    assert query("steps")["items"] == [{"startDate": "2026-05-09 09:00:00 -0500", "value": "31", "unit": "count"}]
    assert query("activity_rings")["items"] == [
        {"dateComponents": "2026-05-09", "appleStandHours": "9", "appleStandHoursGoal": "12"}
    ]


@pytest.mark.parametrize(
    "xml", ["<private/>", XML[:-5], '<!DOCTYPE HealthData [<!ENTITY test "private">]><HealthData/>']
)
def test_invalid_export(export, xml):
    export.write_text(xml)
    assert query("steps")["error"]["error_code"] == "HEALTH_EXPORT_INVALID"


def test_undated_rings_and_snapshot_replacement(export, monkeypatch):
    from apple_agent_mcp import health_export

    export.write_text(XML.replace("<Me ", '<ActivitySummary/><ActivitySummary dateComponents=" "/><Me '))
    scans = []
    scan = health_export._scan

    def record(*args):
        scans.append(1)
        return scan(*args)

    monkeypatch.setattr(health_export, "_scan", record)
    assert query("activity_rings")["matched"] == 1
    assert query("activity_rings")["matched"] == 1
    assert len(scans) == 1
    replacement = export.with_name("new.xml")
    replacement.write_text("<HealthData/>")
    replacement.replace(export)
    assert query("activity_rings")["matched"] == 0
    assert health_export._snapshot.cache_info().currsize == 1
    export.unlink()
    assert query("activity_rings")["error"]["error_code"] == "HEALTH_EXPORT_INVALID"
    assert health_export._snapshot.cache_info().currsize == 0


def test_workouts_sort_by_instant_across_offsets(export):
    export.write_text("""<HealthData>
    <Workout workoutActivityType="Walking" startDate="2026-05-09T10:00:00+02:00"/>
    <Workout workoutActivityType="Running" startDate="2026-05-09T09:00:00-04:00"/>
    </HealthData>""")
    assert query("workouts", limit=1)["items"][0]["activity"] == "Running"


@pytest.mark.parametrize(
    ("metric", "kind", "value"),
    [
        ("sleep", "HKCategoryTypeIdentifierSleepAnalysis", "HKCategoryValueSleepAnalysisAsleepREM"),
        ("heart_rate", "HKQuantityTypeIdentifierHeartRate", "75"),
        ("resting_heart_rate", "HKQuantityTypeIdentifierRestingHeartRate", "55"),
        ("walking_running_distance", "HKQuantityTypeIdentifierDistanceWalkingRunning", "103"),
        ("active_energy", "HKQuantityTypeIdentifierActiveEnergyBurned", "12"),
    ],
)
def test_export_sample_types(export, metric, kind, value):
    export.write_text(f"""<HealthData><ExportDate value="2026-05-09T12:30:00Z"/>
    <Record type="{kind}" startDate="2026-05-09T10:00:00Z" endDate="2026-05-09T10:03:00Z" value="{value}"/>
    </HealthData>""")
    response = query(metric, start_date="2026-05-09", end_date="2026-05-09")
    assert response["exported_at"] == "2026-05-09T12:30:00Z"
    assert response["items"][0]["value"] == value


def test_every_metric_and_limit_comes_from_one_scan(export, monkeypatch):
    from apple_agent_mcp import health_export

    scans = []
    scan = health_export._scan
    monkeypatch.setattr(health_export, "_scan", lambda *args: scans.append(1) or scan(*args))
    matched = {metric: query(metric, limit=limit)["matched"] for metric in get_args(health_export.Metric) for limit in (1, 100)}
    assert matched == {"workouts": 2, "steps": 1, "heart_rate": 1, "activity_rings": 1} | dict.fromkeys(
        ["resting_heart_rate", "walking_running_distance", "active_energy", "sleep"], 0
    )
    assert len(scans) == 1
    assert query("workouts", limit=1)["items"] == query("workouts", limit=2)["items"][:1]
    assert query("steps", start_date="2026-05-09")["matched"] == 1
    assert len(scans) == 2


@pytest.mark.parametrize("broken", ['<Record type="HKQuantityTypeIdentifierHeartRate" value="1"/>', '<Workout startDate="2026-05-09T10:00:00"/>'])
def test_a_bad_row_fails_only_its_own_metric(export, broken):
    export.write_text(XML.replace("</HealthData>", broken + "</HealthData>"))
    bad = "workouts" if "Workout" in broken else "heart_rate"
    assert query(bad)["error"]["error_code"] == "HEALTH_EXPORT_INVALID"
    assert query("steps")["matched"] == 1
