"""Run the Swift helper against unsaved EventKit events. No live calendars or writes."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROBE = r"""
// Every query and write used by the bridge is confined to this fixture.
final class FixtureStore: EKEventStore {
    var events: [EKEvent] = []
    var writes: [(EKEvent, EKSpan)] = []

    override func calendarItem(withIdentifier id: String) -> EKCalendarItem? {
        events.first { $0.calendarItemIdentifier == id }
    }
    override func calendarItems(withExternalIdentifier id: String) -> [EKCalendarItem] {
        events.filter { $0.calendarItemExternalIdentifier == id }
    }
    override func event(withIdentifier id: String) -> EKEvent? { nil }
    override func predicateForEvents(withStart start: Date, end: Date, calendars: [EKCalendar]?) -> NSPredicate {
        NSPredicate { object, _ in
            guard let event = object as? EKEvent else { return false }
            return event.startDate < end && event.endDate > start
        }
    }
    override func events(matching predicate: NSPredicate) -> [EKEvent] {
        events.filter { predicate.evaluate(with: $0) }
    }
    override func save(_ event: EKEvent, span: EKSpan, commit: Bool) throws { writes.append((event, span)) }
    override func remove(_ event: EKEvent, span: EKSpan, commit: Bool) throws { writes.append((event, span)) }
    override func reset() {}
}

@main
struct OccurrenceProbe {
    typealias Bridge = ApplePIMBridge

    static func expect(_ code: String, _ body: () throws -> Void) throws {
        do {
            try body()
            fatalError("Expected " + code)
        } catch let error as BridgeFailure {
            precondition(error.errorCode == code, error.errorCode)
        }
    }

    static func main() throws {
        let store = FixtureStore()
        let calendar = EKCalendar(for: .event, eventStore: store)
        calendar.title = "Fixture"
        let first = EKEvent(eventStore: store)
        first.calendar = calendar
        first.title = "Standup"
        first.startDate = try Bridge.parseDate("2026-12-07T17:00:00Z")
        first.endDate = first.startDate.addingTimeInterval(3600)
        let bare = first.calendarItemIdentifier
        precondition(Bridge.eventID(first) == bare)
        first.addRecurrenceRule(EKRecurrenceRule(recurrenceWith: .weekly, interval: 1, end: nil))
        let later = first.copy() as! EKEvent
        later.startDate = try Bridge.parseDate("2026-12-14T17:00:00Z")
        later.endDate = later.startDate.addingTimeInterval(3600)
        store.events = [first, later]
        let firstID = Bridge.eventID(first)
        let laterID = Bridge.eventID(later)
        precondition(first.calendarItemIdentifier == later.calendarItemIdentifier && firstID != laterID)
        let legacy = try Bridge.resolveEvent(store: store, eventID: bare)
        precondition(legacy === first)
        let batch = Bridge.getEvents(store: store, eventIDs: [laterID, firstID])
        precondition(batch.map { $0.event?.event_id } == [laterID, firstID])

        let conflict = ["scope": "occurrence", "occurrence_start": Bridge.isoString(later.startDate)]
        try expect("OCCURRENCE_MISMATCH") {
            _ = try Bridge.updateEvent(store: store, eventID: firstID, payload: conflict)
        }
        try expect("OCCURRENCE_MISMATCH") {
            _ = try Bridge.deleteEvent(store: store, eventID: firstID, options: conflict)
        }
        try expect("RECURRING_EVENT_SCOPE_REQUIRED") {
            _ = try Bridge.deleteEvent(store: store, eventID: laterID, options: [:])
        }
        precondition(store.writes.isEmpty)
        _ = try Bridge.updateEvent(store: store, eventID: laterID, payload: ["scope": "occurrence", "title": "Sync"])
        _ = try Bridge.deleteEvent(store: store, eventID: laterID, options: ["scope": "following"])
        _ = try Bridge.deleteEvent(store: store, eventID: laterID, options: ["scope": "series"])
        _ = try Bridge.deleteEvent(store: store, eventID: bare, options: conflict)
        precondition(store.writes.count == 4)
        precondition(store.writes[0].0 === later && store.writes[0].1 == .thisEvent)
        precondition(store.writes[1].0 === later && store.writes[1].1 == .futureEvents)
        precondition(store.writes[2].0 === first && store.writes[2].1 == .futureEvents)
        precondition(store.writes[3].0 === later && store.writes[3].1 == .thisEvent)

        store.events = [first, later, later.copy() as! EKEvent]
        try expect("OCCURRENCE_AMBIGUOUS") { _ = try Bridge.resolveEvent(store: store, eventID: laterID) }
        store.events = [first]
        try expect("EVENT_NOT_FOUND") { _ = try Bridge.resolveEvent(store: store, eventID: laterID) }
        try expect("EVENT_NOT_FOUND") { _ = try Bridge.resolveEvent(store: store, eventID: "occurrence::bad") }
        store.events = []
        try expect("EVENT_NOT_FOUND") { _ = try Bridge.seriesFirstOccurrence(store: store, event: later) }
    }
}
"""


@pytest.mark.skipif(sys.platform != "darwin", reason="EventKit requires macOS")
def test_native_occurrence_identity_and_write_scope(tmp_path):
    compiler = shutil.which("swiftc")
    if not compiler:
        pytest.skip("Swift compiler is required")
    source = Path(__file__).parents[1] / "src/apple_calendar_mcp/apple_pim_bridge.swift"
    bridge = source.read_text().replace("@main\nstruct ApplePIMBridge", "struct ApplePIMBridge", 1)
    probe = tmp_path / "probe.swift"
    probe.write_text(bridge + PROBE)
    executable = tmp_path / "probe"
    built = subprocess.run([compiler, "-parse-as-library", str(probe), "-o", str(executable)], capture_output=True, text=True, timeout=120)
    assert built.returncode == 0, built.stderr
    result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
