// The signed helper: one process per MCP server that reads Calendar, Reminders and
// Contacts under its own privacy identity. It cannot write, run scripts, open files
// or control another app.
//
//   apple-mcp-helper            serve requests on stdin until it closes
//   apple-mcp-helper --status   print which access it has, and never ask for any
//   apple-mcp-helper --ask APP  ask macOS for access (setup runs this; a server cannot)
//
// Requests and answers are one JSON object per line:
//   {"id": 1, "command": "get-reminder", "args": ["..."]}
//   {"id": 1, "result": {...}}      the JSON that today's per-call helpers print
//   {"id": 1, "error": {...}}       their error JSON, such as REMINDER_NOT_FOUND
//   {"id": 1, "refused": "access"}  no answer, so the server uses today's helper
//
// The commands, arguments, records and error texts are copies of the read half of
// apple_pim_bridge.swift and contacts_bridge.swift. Change them together. Nothing read
// is kept between requests, so an answer is never older than its request.
import Contacts
import Darwin
import EventKit
import Foundation

/// Raise this, and PROTOCOL in signed_helper.py, when a command, argument or record changes.
let protocolVersion = 1

/// An answer that says no, with the same fields as today's helpers.
struct BridgeFailure: Error, Encodable {
    let ok = false
    let error_code: String
    let message: String
    let suggestion: String?

    enum CodingKeys: CodingKey { case ok, error_code, message, suggestion }
}

/// No answer. The server falls back to today's helper.
enum Refusal: String, Error {
    case access, failed
    case badRequest = "bad_request"
    case unknownCommand = "unknown_command"
}

// MARK: Identity

/// Replaces this process with one that macOS holds responsible for itself, so it is judged by
/// its own signature and usage descriptions and not by the app that started the server.
/// SETEXEC keeps the process ID and the pipes. If the private API is missing, this returns
/// and the helper carries on under the server's identity.
func takeOwnIdentity() {
    let marker = "APPLE_MCPS_HELPER_SELF_RESPONSIBLE"
    guard getenv(marker) == nil, !hasOwnIdentity() else { return }
    typealias SetDisclaim = @convention(c) (UnsafeMutablePointer<posix_spawnattr_t?>, Bool) -> Int32
    guard let symbol = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "responsibility_spawnattrs_setdisclaim"),
          let executable = Bundle.main.executablePath else { return }
    var attributes: posix_spawnattr_t?
    guard posix_spawnattr_init(&attributes) == 0 else { return }
    posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETEXEC))
    guard unsafeBitCast(symbol, to: SetDisclaim.self)(&attributes, true) == 0 else { return }
    setenv(marker, "1", 1)
    let arguments = ([executable] + CommandLine.arguments.dropFirst()).map { strdup($0) } + [nil]
    posix_spawn(nil, executable, nil, &attributes, arguments, environ)
}

func hasOwnIdentity() -> Bool {
    typealias ResponsibleFor = @convention(c) (pid_t) -> pid_t
    guard let symbol = dlsym(UnsafeMutableRawPointer(bitPattern: -2), "responsibility_get_pid_responsible_for_pid") else { return false }
    return unsafeBitCast(symbol, to: ResponsibleFor.self)(getpid()) == getpid()
}

// MARK: Access

enum App: String, CaseIterable {
    case calendar = "Calendar"
    case reminders = "Reminders"
    case contacts = "Contacts"

    /// "allowed", "limited" (can add events but not read them), "not_asked" or "denied". Never asks.
    var access: String {
        if self == .contacts {
            let status = CNContactStore.authorizationStatus(for: .contacts)
            // 4 is limited access, which older SDKs do not name. It covers the contacts the person chose.
            if status == .authorized || status.rawValue == 4 { return "allowed" }
            return status == .notDetermined ? "not_asked" : "denied"
        }
        switch EKEventStore.authorizationStatus(for: self == .calendar ? .event : .reminder) {
        case .fullAccess, .authorized: return "allowed"
        case .writeOnly: return "limited"
        case .notDetermined: return "not_asked"
        default: return "denied"
        }
    }

    /// EventKit answers a read without full access with an empty list, so check before every read.
    func requireAccess() throws {
        guard access == "allowed" else { throw Refusal.access }
    }

    /// Shows the macOS prompt if this app was never asked about, and waits for the answer.
    func ask() {
        let answered = DispatchSemaphore(value: 0)
        let events = EKEventStore(), contacts = CNContactStore()
        switch self {
        case .calendar: events.requestFullAccessToEvents { _, _ in answered.signal() }
        case .reminders: events.requestFullAccessToReminders { _, _ in answered.signal() }
        case .contacts: contacts.requestAccess(for: .contacts) { _, _ in answered.signal() }
        }
        _ = answered.wait(timeout: .now() + 120)
    }
}

struct Status: Encodable {
    let protocol_version = protocolVersion
    let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? ""
    let own_identity = hasOwnIdentity()
    let access = Dictionary(uniqueKeysWithValues: App.allCases.map { ($0.rawValue, $0.access) })

    enum CodingKeys: CodingKey { case protocol_version, version, own_identity, access }
}

// MARK: Commands

func answer(_ command: String, _ arguments: [String]) throws -> Data {
    func only() throws -> String {
        guard arguments.count == 1 else { throw Refusal.badRequest }
        return arguments[0]
    }
    func number(_ index: Int) throws -> Int {
        guard arguments.count == 2, let value = Int(arguments[index]), value >= 0 else { throw Refusal.badRequest }
        return value
    }
    switch command {
    case "status":
        return try encode(Status())
    case "list-calendar-calendars":
        return try withEvents { list(sorted($0.calendars(for: .event)).map(CalendarRecord.init)) }
    case "list-calendar-events":
        let query = try decode(EventQuery.self, only())
        return try withEvents { list(try listEvents(query, in: $0)) }
    case "get-calendar-event":
        let id = try only()
        return try withEvents { EventRecord(try resolveEvent(id, in: $0)) }
    case "get-calendar-events":
        let ids = try decode(EventIDs.self, only()).event_ids
        return try withEvents { list(getEvents(ids, in: $0)) }
    case "list-reminder-lists":
        return try withReminders { list(sorted($0.calendars(for: .reminder)).map(ReminderListRecord.init)) }
    case "list-reminders":
        let query = try decode(ReminderQuery.self, only())
        return try withReminders { list(try listReminders(query, in: $0)) }
    case "get-reminder":
        let id = try only()
        return try withReminders { try getReminder(id, in: $0) }
    case "list_contacts":
        let all = try contacts()
        return try json(["items": all.dropFirst(try number(1)).prefix(try number(0)).map(personJSON), "total": all.count])
    case "search_contacts":
        let limit = try number(1), query = arguments[0]
        // Name or organization contains the query, ignoring case.
        let matches = try contacts().filter {
            displayName($0).range(of: query, options: .caseInsensitive) != nil
                || $0.organizationName.range(of: query, options: .caseInsensitive) != nil
        }
        return try json(["items": matches.prefix(limit).map(personJSON)])
    case "lookup_handles":
        let handles = try JSONDecoder().decode([String].self, from: Data(only().utf8))
        return try json(["items": candidateOwners(of: handles).map(personJSON)])
    case "get_contact":
        guard let contact = try contacts(matching: CNContact.predicateForContacts(withIdentifiers: [only()])).first else {
            return try json(["found": false])
        }
        return try json(["found": true, "contact": personJSON(contact)])
    default:
        throw Refusal.unknownCommand
    }
}

func encode<T: Encodable>(_ value: T) throws -> Data {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    return try encoder.encode(value)
}

func json(_ object: [String: Any]) throws -> Data {
    try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
}

/// Decodes one JSON argument. An unknown field is refused, because ignoring a filter
/// that a newer server sends would return the wrong items.
func decode<T: Decodable & Fields>(_ type: T.Type, _ raw: String) throws -> T {
    let data = Data(raw.utf8)
    guard let object = try JSONSerialization.jsonObject(with: data) as? [String: Any], T.fields.isSuperset(of: object.keys) else {
        throw Refusal.badRequest
    }
    return try JSONDecoder().decode(type, from: data)
}

protocol Fields { static var fields: Set<String> { get } }

struct EventQuery: Decodable, Fields {
    static let fields: Set = ["start", "end", "calendar_id", "limit"]
    let start: String
    let end: String
    let calendar_id: String?
    let limit: Int
}

struct EventIDs: Decodable, Fields {
    static let fields: Set = ["event_ids"]
    let event_ids: [String]
}

struct ReminderQuery: Decodable, Fields {
    static let fields: Set = ["list_id", "include_completed", "limit", "search", "due_after", "due_before"]
    let list_id: String?
    let include_completed: Bool
    let limit: Int
    let search: String?
    let due_after: String?
    let due_before: String?
}

// MARK: Records (the same JSON as apple_pim_bridge.swift)

struct ListPayload<T: Encodable>: Encodable {
    let count: Int
    let items: [T]
}

func list<T: Encodable>(_ items: [T]) -> ListPayload<T> {
    ListPayload(count: items.count, items: items)
}

struct CalendarRecord: Encodable {
    let calendar_id: String
    let title: String
    let source_title: String?
    let allows_content_modifications: Bool
    let color_hex: String?

    init(_ calendar: EKCalendar) {
        calendar_id = calendar.calendarIdentifier
        title = calendar.title
        source_title = calendar.source.title
        allows_content_modifications = calendar.allowsContentModifications
        color_hex = calendar.cgColor?.hexString
    }
}

struct ReminderListRecord: Encodable {
    let list_id: String
    let title: String
    let source_title: String?
    let allows_content_modifications: Bool
    let color_hex: String?

    init(_ calendar: EKCalendar) {
        list_id = calendar.calendarIdentifier
        title = calendar.title
        source_title = calendar.source.title
        allows_content_modifications = calendar.allowsContentModifications
        color_hex = calendar.cgColor?.hexString
    }
}

struct ReminderRecord: Encodable {
    let reminder_id: String
    let title: String
    let list_id: String
    let list_name: String
    let notes: String?
    let due_date: String?
    let due_all_day: Bool
    let remind_at: String?
    let priority: Int
    let completed: Bool
    let completion_date: String?
    let creation_date: String?
    let modification_date: String?
    let tags: [String]
    let subtask_ids: [String]

    init(_ reminder: EKReminder) {
        let due = reminder.dueDateComponents
        let allDay = due.map { $0.hour == nil && $0.minute == nil && $0.second == nil } ?? false
        let id = reminder.calendarItemIdentifier
        reminder_id = id.hasPrefix("x-apple-reminder://") ? id : "x-apple-reminder://\(id)"
        title = reminder.title
        list_id = reminder.calendar.calendarIdentifier
        list_name = reminder.calendar.title
        notes = trimmed(reminder.notes)
        due_date = due?.date.map { allDay ? dayFormatter().string(from: $0) : isoString($0) }
        due_all_day = allDay
        remind_at = reminder.alarms?.first(where: { $0.absoluteDate != nil })?.absoluteDate.map(isoString)
        priority = reminder.priority
        completed = reminder.isCompleted
        completion_date = reminder.completionDate.map(isoString)
        creation_date = reminder.creationDate.map(isoString)
        modification_date = reminder.lastModifiedDate.map(isoString)
        tags = parseTags(reminder.notes)
        subtask_ids = []
    }
}

struct EventRecord: Encodable {
    let event_id: String
    let title: String
    let calendar_id: String
    let calendar_name: String
    let start: String
    let end: String
    let all_day: Bool
    let location: String?
    let notes: String?
    let recurrence_rule: RecurrenceInfo?
    let recurring: Bool
    let attendees: [AttendeeInfo]?
    let alarms: [AlarmInfo]?

    init(_ event: EKEvent) {
        event_id = eventID(event)
        title = event.title
        calendar_id = event.calendar.calendarIdentifier
        calendar_name = event.calendar.title
        start = isoString(event.startDate)
        end = isoString(event.endDate)
        all_day = event.isAllDay
        location = trimmed(event.location)
        notes = trimmed(event.notes)
        recurrence_rule = event.recurrenceRules?.first.map(RecurrenceInfo.init)
        recurring = isInSeries(event)
        attendees = event.attendees?.map(AttendeeInfo.init)
        alarms = (event.alarms ?? []).map(AlarmInfo.init)
    }
}

struct BatchEventRecord: Encodable {
    let event_id: String
    let found: Bool
    let event: EventRecord?
    let error_code: String?
}

struct AlarmInfo: Encodable {
    let type: String
    let offset_minutes: Int?
    let absolute: String?
    let proximity: String?
    let location_title: String?

    init(_ alarm: EKAlarm) {
        let atPlace = alarm.absoluteDate == nil && (alarm.proximity != .none || alarm.structuredLocation != nil)
        type = alarm.absoluteDate != nil ? "absolute" : atPlace ? "location" : "relative"
        absolute = alarm.absoluteDate.map(isoString)
        // An alarm made elsewhere can hold an offset that does not fit in an Int.
        let minutes = (alarm.relativeOffset / 60).rounded(.towardZero)
        offset_minutes = alarm.absoluteDate == nil ? Int(exactly: minutes) : nil
        proximity = atPlace ? (alarm.proximity == .enter ? "enter" : alarm.proximity == .leave ? "leave" : "none") : nil
        location_title = atPlace ? alarm.structuredLocation?.title : nil
    }
}

struct RecurrenceInfo: Encodable {
    let frequency: String
    let interval: Int
    let end_date: String?

    init(_ rule: EKRecurrenceRule) {
        switch rule.frequency {
        case .daily: frequency = "daily"
        case .weekly: frequency = "weekly"
        case .monthly: frequency = "monthly"
        case .yearly: frequency = "yearly"
        @unknown default: frequency = "unknown"
        }
        interval = rule.interval
        end_date = rule.recurrenceEnd?.endDate.map(isoString)
    }
}

struct AttendeeInfo: Encodable {
    let name: String?
    let email: String?
    let status: String

    init(_ participant: EKParticipant) {
        name = participant.name
        email = participant.url.absoluteString.replacingOccurrences(of: "mailto:", with: "")
        switch participant.participantStatus {
        case .accepted: status = "accepted"
        case .declined: status = "declined"
        case .tentative: status = "tentative"
        case .pending: status = "pending"
        default: status = "unknown"
        }
    }
}

extension CGColor {
    var hexString: String? {
        guard let components, components.count >= 3 else { return nil }
        let bytes = components.prefix(3).map { Int(($0 * 255.0).rounded()) }
        return String(format: "#%02X%02X%02X", bytes[0], bytes[1], bytes[2])
    }
}

func trimmed(_ value: String?) -> String? {
    let text = value?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    return text.isEmpty ? nil : text
}

func parseTags(_ notes: String?) -> [String] {
    guard let notes, let tag = try? NSRegularExpression(pattern: #"(?<!\w)#([A-Za-z0-9_-]+)"#) else { return [] }
    var tags: [String] = []
    for match in tag.matches(in: notes, range: NSRange(notes.startIndex..., in: notes)) {
        if let range = Range(match.range(at: 1), in: notes), !tags.contains(String(notes[range])) {
            tags.append(String(notes[range]))
        }
    }
    return tags
}

// MARK: Dates

let isoFormatter: ISO8601DateFormatter = {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withDashSeparatorInDate, .withColonSeparatorInTime, .withColonSeparatorInTimeZone]
    return formatter
}()

let isoFormatterWithFractional: ISO8601DateFormatter = {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = isoFormatter.formatOptions.union(.withFractionalSeconds)
    return formatter
}()

func isoString(_ date: Date) -> String {
    isoFormatter.string(from: date)
}

/// Made for each use, because the Mac can change time zone while this process runs.
func dayFormatter() -> DateFormatter {
    let formatter = DateFormatter()
    formatter.calendar = Calendar.current
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = Calendar.current.timeZone
    formatter.dateFormat = "yyyy-MM-dd"
    return formatter
}

func parseDate(_ raw: String) throws -> Date {
    if let date = isoFormatterWithFractional.date(from: raw) ?? isoFormatter.date(from: raw) ?? dayFormatter().date(from: raw) {
        return date
    }
    throw BridgeFailure(
        error_code: "INVALID_INPUT", message: "Invalid ISO 8601 date '\(raw)'.",
        suggestion: "Use a full ISO timestamp or a yyyy-MM-dd date."
    )
}

// MARK: Calendar and Reminders

/// Opens a new store for every request, because one that is kept can answer with what it read earlier.
/// The store has to outlive the work: reading an event whose store is gone crashes.
func withStore<T: Encodable>(_ app: App, _ read: (EKEventStore) throws -> T) throws -> Data {
    try app.requireAccess()
    let store = EKEventStore()
    // With 10 stores open in one process, EventKit gives every further one no accounts and no items, and no error.
    // Each request frees its own, so this only guards against a leak that would look like an empty calendar.
    guard !store.sources.isEmpty else { startOver() }
    return try withExtendedLifetime(store) { try encode(read(store)) }
}

/// Ends the process. The server uses today's helper for this read and starts a new process for the next one.
func startOver() -> Never { _exit(1) }

func withEvents<T: Encodable>(_ read: (EKEventStore) throws -> T) throws -> Data { try withStore(.calendar, read) }

func withReminders<T: Encodable>(_ read: (EKEventStore) throws -> T) throws -> Data { try withStore(.reminders, read) }

func sorted(_ calendars: [EKCalendar]) -> [EKCalendar] {
    calendars.sorted { $0.title.localizedCaseInsensitiveCompare($1.title) == .orderedAscending }
}

func listEvents(_ query: EventQuery, in store: EKEventStore) throws -> [EventRecord] {
    guard let start = trimmed(query.start), let end = trimmed(query.end) else { throw Refusal.badRequest }
    let (from, to) = (try parseDate(start), try parseDate(end))
    guard to > from else {
        throw BridgeFailure(
            error_code: "INVALID_INPUT", message: "The end date must be later than the start date.",
            suggestion: "Provide a valid time window."
        )
    }
    var calendars: [EKCalendar]?
    if let id = trimmed(query.calendar_id) {
        guard let calendar = store.calendar(withIdentifier: id) else {
            throw BridgeFailure(
                error_code: "CALENDAR_NOT_FOUND", message: "No calendar matched '\(id)'.",
                suggestion: "List calendars first to discover valid ids."
            )
        }
        calendars = [calendar]
    }
    return store.events(matching: store.predicateForEvents(withStart: from, end: to, calendars: calendars))
        .sorted { $0.startDate < $1.startDate }
        .prefix(min(max(query.limit, 1), 500))
        .map(EventRecord.init)
}

let occurrencePrefix = "occurrence::"

func eventID(_ event: EKEvent) -> String {
    guard isInSeries(event) else { return event.calendarItemIdentifier }
    return "\(occurrencePrefix)\(event.calendarItemIdentifier)@\(isoString(event.occurrenceDate ?? event.startDate))"
}

func isInSeries(_ event: EKEvent) -> Bool {
    event.hasRecurrenceRules || event.isDetached
}

func occurrenceIDParts(_ eventID: String) -> (baseID: String, occurrence: Date)? {
    let payload = eventID.dropFirst(occurrencePrefix.count)
    guard let separator = payload.lastIndex(of: "@"), separator != payload.startIndex else { return nil }
    let timestamp = String(payload[payload.index(after: separator)...])
    guard let date = isoFormatter.date(from: timestamp), isoString(date) == timestamp else { return nil }
    return (String(payload[..<separator]), date)
}

/// Finds an event by occurrence ID, by native ID, or by Calendar.app UID.
/// apple_pim_bridge.swift explains why each kind exists.
func resolveEvent(_ id: String, in store: EKEventStore) throws -> EKEvent {
    let notFound = BridgeFailure(
        error_code: "EVENT_NOT_FOUND", message: "No event matched '\(id)'.",
        suggestion: "List calendar events first to discover valid ids."
    )
    if id.hasPrefix(occurrencePrefix) {
        guard let (baseID, occurrence) = occurrenceIDParts(id),
              let series = store.calendarItem(withIdentifier: baseID) as? EKEvent,
              isInSeries(series), let calendar = series.calendar else { throw notFound }
        if series.isDetached && eventID(series) == id { return series }

        func find(from start: Date, to end: Date) throws -> EKEvent? {
            let matches = store.events(matching: store.predicateForEvents(withStart: start, end: end, calendars: [calendar])).filter {
                $0.calendarItemIdentifier == baseID && eventID($0) == id
            }
            guard matches.count <= 1 else {
                throw BridgeFailure(
                    error_code: "OCCURRENCE_AMBIGUOUS", message: "More than one occurrence matched this event ID.",
                    suggestion: "List calendar events again and check the dates."
                )
            }
            return matches.first
        }
        // Try the original slot first. Bound the search for a moved occurrence.
        let year: TimeInterval = 366 * 24 * 3600
        guard let found = try find(from: occurrence, to: occurrence.addingTimeInterval(1))
            ?? find(from: occurrence.addingTimeInterval(-year), to: occurrence.addingTimeInterval(year)) else { throw notFound }
        return found
    }
    if let event = store.calendarItem(withIdentifier: id) as? EKEvent ?? store.event(withIdentifier: id) { return event }
    guard !id.hasPrefix("applescript::") else { throw notFound }
    var seen = Set<String>()
    let matches = store.calendarItems(withExternalIdentifier: id)
        .compactMap { $0 as? EKEvent }
        .filter { seen.insert($0.eventIdentifier ?? $0.calendarItemIdentifier).inserted }
    if matches.count > 1 {
        throw BridgeFailure(
            error_code: "EVENT_ID_AMBIGUOUS", message: "Calendar UID '\(id)' matches \(matches.count) events.",
            suggestion: "List calendar events and use the returned event_id."
        )
    }
    guard let event = matches.first else { throw notFound }
    return event
}

func getEvents(_ ids: [String], in store: EKEventStore) -> [BatchEventRecord] {
    ids.map { id in
        if id.hasPrefix("applescript::") || id.hasPrefix("uid:") {
            return BatchEventRecord(event_id: id, found: false, event: nil, error_code: "UNSUPPORTED_IDENTIFIER")
        }
        do {
            return BatchEventRecord(event_id: id, found: true, event: EventRecord(try resolveEvent(id, in: store)), error_code: nil)
        } catch {
            return BatchEventRecord(event_id: id, found: false, event: nil, error_code: (error as? BridgeFailure)?.error_code ?? "UNEXPECTED_ERROR")
        }
    }
}

func listReminders(_ query: ReminderQuery, in store: EKEventStore) throws -> [ReminderRecord] {
    let search = trimmed(query.search)?.lowercased()
    let after = try trimmed(query.due_after).map(parseDate), before = try trimmed(query.due_before).map(parseDate)
    var calendars: [EKCalendar]?
    if let id = trimmed(query.list_id) {
        guard let calendar = store.calendar(withIdentifier: id) else {
            throw BridgeFailure(
                error_code: "LIST_NOT_FOUND", message: "No reminder list matched '\(id)'.",
                suggestion: "List reminder lists first to discover valid ids."
            )
        }
        calendars = [calendar]
    }
    let fetched = DispatchSemaphore(value: 0)
    var found: [EKReminder] = []
    store.fetchReminders(matching: store.predicateForReminders(in: calendars)) { reminders in
        found = reminders ?? []
        fetched.signal()
    }
    guard fetched.wait(timeout: .now() + 15) == .success else { startOver() }
    return found
        .filter { reminder in
            if !query.include_completed && reminder.isCompleted { return false }
            if let search, !reminder.title.lowercased().contains(search), !(reminder.notes ?? "").lowercased().contains(search) { return false }
            let due = reminder.dueDateComponents?.date
            if let after, due.map({ $0 >= after }) != true { return false }
            if let before, due.map({ $0 <= before }) != true { return false }
            return true
        }
        .sorted { left, right in
            let leftDate = left.dueDateComponents?.date ?? .distantFuture, rightDate = right.dueDateComponents?.date ?? .distantFuture
            return leftDate == rightDate ? left.title.localizedCaseInsensitiveCompare(right.title) == .orderedAscending : leftDate < rightDate
        }
        .prefix(min(max(query.limit, 1), 500))
        .map(ReminderRecord.init)
}

func getReminder(_ id: String, in store: EKEventStore) throws -> ReminderRecord {
    guard let reminder = store.calendarItem(withIdentifier: id.replacingOccurrences(of: "x-apple-reminder://", with: "")) as? EKReminder else {
        throw BridgeFailure(
            error_code: "REMINDER_NOT_FOUND", message: "No reminder matched '\(id)'.",
            suggestion: "List reminders first to discover valid ids."
        )
    }
    return ReminderRecord(reminder)
}

// MARK: Contacts (the same JSON as contacts_bridge.swift)

let contactKeys = [
    CNContactIdentifierKey, CNContactGivenNameKey, CNContactFamilyNameKey, CNContactOrganizationNameKey,
    CNContactPhoneNumbersKey, CNContactEmailAddressesKey,
].map { $0 as CNKeyDescriptor } + [CNContactFormatter.descriptorForRequiredKeys(for: .fullName)]

func contacts(matching predicate: NSPredicate? = nil) throws -> [CNContact] {
    try App.contacts.requireAccess()
    let store = CNContactStore()
    if let predicate { return try store.unifiedContacts(matching: predicate, keysToFetch: contactKeys) }
    let request = CNContactFetchRequest(keysToFetch: contactKeys)
    request.sortOrder = .userDefault
    var result: [CNContact] = []
    try store.enumerateContacts(with: request) { contact, _ in result.append(contact) }
    return result
}

let labelNames = [
    CNLabelHome: "home", CNLabelWork: "work", CNLabelOther: "other", CNLabelSchool: "school",
    CNLabelPhoneNumberMobile: "mobile", CNLabelPhoneNumberiPhone: "iPhone", CNLabelPhoneNumberMain: "main",
    CNLabelPhoneNumberHomeFax: "home fax", CNLabelPhoneNumberWorkFax: "work fax",
    CNLabelPhoneNumberOtherFax: "other fax", CNLabelPhoneNumberPager: "pager", CNLabelEmailiCloud: "iCloud",
]

func displayLabel(_ raw: String?) -> String {
    guard let raw, !raw.isEmpty else { return "" }
    if let name = labelNames[raw] { return name }
    if raw.hasPrefix("_$!<") && raw.hasSuffix(">!$_") { return String(raw.dropFirst(4).dropLast(4)).lowercased() }
    return raw
}

func displayName(_ contact: CNContact) -> String {
    let formatted = CNContactFormatter.string(from: contact, style: .fullName) ?? ""
    return formatted.isEmpty ? contact.organizationName : formatted
}

func personJSON(_ contact: CNContact) -> [String: Any] {
    [
        "contact_id": contact.identifier, "name": displayName(contact), "first_name": contact.givenName,
        "last_name": contact.familyName, "organization": contact.organizationName,
        "phone_count": contact.phoneNumbers.count, "email_count": contact.emailAddresses.count,
        "phones": contact.phoneNumbers.map { ["label": displayLabel($0.label), "value": $0.value.stringValue] },
        "emails": contact.emailAddresses.map { ["label": displayLabel($0.label), "value": $0.value as String] },
        "note": "",
    ]
}

/// Contacts that could own one of the phone numbers or email addresses. The server decides
/// which really do, so this only has to include them all: a phone matches on its last 7 digits.
func candidateOwners(of handles: [String]) throws -> [CNContact] {
    func email(_ value: String) -> String { value.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
    func digits(_ value: String) -> String { value.filter(\.isNumber) }
    let emails = Set(handles.filter { $0.contains("@") }.map(email))
    let phones = Set(handles.filter { !$0.contains("@") }.map(digits).filter { !$0.isEmpty })
    let tails = Set(phones.filter { $0.count >= 7 }.map { $0.suffix(7) })
    return try contacts().filter { contact in
        contact.emailAddresses.contains { emails.contains(email($0.value as String)) }
            || contact.phoneNumbers.contains {
                let stored = digits($0.value.stringValue)
                return phones.contains(stored) || (stored.count >= 7 && tails.contains(stored.suffix(7)))
            }
    }
}

// MARK: Main

func respond(to line: String) -> Data {
    let request = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any]
    let outcome: (key: String, value: Data)
    do {
        guard let command = request?["command"] as? String, let arguments = request?["args"] as? [String] else { throw Refusal.badRequest }
        outcome = ("result", try answer(command, arguments))
    } catch let failure as BridgeFailure {
        outcome = ("error", (try? encode(failure)) ?? Data("{}".utf8))
    } catch {
        let refusal = error as? Refusal ?? (error is DecodingError ? .badRequest : .failed)
        outcome = ("refused", Data("\"\(refusal.rawValue)\"".utf8))
    }
    return Data("{\"id\":\(request?["id"] as? Int ?? 0),\"\(outcome.key)\":".utf8) + outcome.value + Data("}\n".utf8)
}

@main
struct Helper {
    static func main() throws {
        takeOwnIdentity()
        let arguments = Array(CommandLine.arguments.dropFirst())
        if arguments.count == 2, arguments[0] == "--ask", let app = App(rawValue: arguments[1]) {
            app.ask()
        } else if arguments.isEmpty {
            // Read here and work elsewhere, so the helper ends with its server even when a read hangs.
            let work = DispatchQueue(label: "requests", qos: .userInitiated)
            while let line = readLine() {
                work.async {
                    autoreleasepool {  // Also frees the event store. See withStore.
                        NSTimeZone.resetSystemTimeZone()
                        FileHandle.standardOutput.write(respond(to: line))
                    }
                }
            }
            _exit(0)
        } else if arguments != ["--status"] {
            FileHandle.standardError.write(Data("usage: apple-mcp-helper [--status | --ask Calendar|Reminders|Contacts]\n".utf8))
            exit(64)
        }
        FileHandle.standardOutput.write(try encode(Status()) + Data("\n".utf8))
    }
}
