import json
import re
import subprocess
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, ClassVar, NamedTuple
from urllib.parse import unquote

from apple_calendar_mcp.alarm_validation import validate_alarms
from apple_calendar_mcp.models import CalendarInfo, EventDetail, EventSummary
from apple_calendar_mcp.utils import parse_iso_datetime
from apple_mcp_common.apple_events import AppleEventFailure, classify_apple_event_error
from apple_mcp_common.native import HelperBundle, NativeHelperError, ensure_helper_bundle, helper_bundle_executable, run_helper


class CalendarBridgeError(Exception):
    def __init__(
        self, error_code: str, message: str, suggestion: str | None = None, *, apple_event_failure: AppleEventFailure | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.suggestion = suggestion
        self.apple_event_failure = apple_event_failure


class EventDeletion(NamedTuple):
    deleted: bool
    scope: str | None = None
    occurrence_start: str | None = None


def _scope_request(scope: str | None, occurrence_start_iso: str | None) -> dict[str, object]:
    request: dict[str, object] = {}
    if scope is not None:
        request["scope"] = scope
    if occurrence_start_iso is not None:
        request["occurrence_start"] = occurrence_start_iso
    return request


def _automation_scope_error() -> CalendarBridgeError:
    return CalendarBridgeError(
        "UNSUPPORTED_OPERATION",
        "This event repeats, and choosing which occurrences to change needs native EventKit access; Calendar automation cannot do it. Nothing was changed.",
        "Grant full Calendar access, list the events again, and retry with the returned native event_id.",
    )


_DATE_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def inclusive_recurrence_end(recurrence: dict[str, object]) -> dict[str, object]:
    """Make a date-only recurrence end_date cover that whole local day.

    Calendar.app's "End on" date is inclusive, but EventKit ends a rule at the
    exact instant it is given, so a bare yyyy-MM-dd (local midnight) dropped the
    occurrence on the end date itself. Timestamps pass through unchanged.
    """
    end_date = recurrence.get("end_date")
    text = end_date.strip() if isinstance(end_date, str) else ""
    if not _DATE_ONLY.fullmatch(text):
        return recurrence
    try:
        day = date.fromisoformat(text)
    except ValueError:
        return recurrence
    return {**recurrence, "end_date": datetime.combine(day, time(23, 59, 59)).astimezone().isoformat()}


def _normalized_title(value: str) -> str:
    return " ".join(value.split()).casefold()


def match_calendar(calendars: Sequence[CalendarInfo], requested: str) -> CalendarInfo:
    """Select one calendar by exact identifier, then by a unique title.

    Exact titles win over case- and whitespace-insensitive matches. Several
    matches are ambiguous because titles repeat across accounts.
    """
    for calendar in calendars:
        if calendar.calendar_id == requested:
            return calendar
    matches = [calendar for calendar in calendars if calendar.name == requested] or [
        calendar for calendar in calendars if _normalized_title(calendar.name) == _normalized_title(requested)
    ]
    if len(matches) == 1:
        return matches[0]
    if matches:
        candidates = "; ".join(
            f"'{calendar.name}' (source: {calendar.source_title or 'unknown'}, calendar_id: {calendar.calendar_id}, "
            f"{'access unknown' if calendar.writable is None else 'writable' if calendar.writable else 'read-only'})"
            for calendar in matches
        )
        raise CalendarBridgeError(
            "AMBIGUOUS_CALENDAR",
            f"Calendar name '{requested}' matches {len(matches)} calendars: {candidates}.",
            "Pass the calendar_id of the intended calendar from calendar_list_calendars.",
        )
    raise CalendarBridgeError(
        "CALENDAR_NOT_FOUND",
        f"No calendar has the identifier or name '{requested}'.",
        "Call calendar_list_calendars and pass the returned calendar_id unchanged.",
    )


# A bare CLI Mach-O has no CFBundleIdentifier, so when EventKit needs a real (non-cached)
# resync it can't attribute the request to us and routes it through Calendar.app instead,
# which brings Calendar.app to the foreground. Real bundle identity stops that. The usage
# descriptions and stable signature also let macOS prompt for, and remember, the helper
# itself when the app hosting this server has no Calendar access (see apple_pim_bridge.swift).
CALENDAR_HELPER_BUNDLE = HelperBundle(
    executable="apple-calendar-pim-bridge",
    display_name="Apple Calendar MCP Helper",
    bundle_identifier="io.github.jonathanrreed.apple-mcps.calendar-pim-bridge",
    usage_descriptions={
        "NSCalendarsUsageDescription": "Apple Calendar MCP reads and changes calendar events when your AI assistant asks it to.",
        "NSCalendarsFullAccessUsageDescription": "Apple Calendar MCP reads and changes calendar events when your AI assistant asks it to.",
        "NSRemindersUsageDescription": "Apple Calendar MCP reads and changes reminders when your AI assistant asks it to.",
        "NSRemindersFullAccessUsageDescription": "Apple Calendar MCP reads and changes reminders when your AI assistant asks it to.",
    },
)


MAX_LIST_WINDOW_DAYS = 366
MAX_LIST_EVENTS_LIMIT = 500
LIST_PAGE_WINDOW_DAYS = 31


class CalendarBridge:
    _HELPER_TIMEOUT_SECONDS = 90
    _JXA_TIMEOUT_SECONDS = 30
    # Helpers whose last access check allowed reading. The tools build a new bridge for every call.
    _readable_helpers: ClassVar[set[Path]] = set()

    def __init__(self, helper_source: Path, helper_build_dir: Path) -> None:
        self.helper_source = helper_source
        self.helper_build_dir = helper_build_dir
        self.helper_binary: Path | None = None
        # Calendars the last list_events call could not read through automation.
        self.unread_calendars: list[str] = []

    def helper_available(self) -> tuple[bool, bool]:
        source_available = self.helper_source.exists()
        return source_available, source_available and helper_bundle_executable(self.helper_source, self.helper_build_dir, CALENDAR_HELPER_BUNDLE).is_file()

    def list_calendars(self) -> list[CalendarInfo]:
        payload = self._checked_helper_read("list-calendar-calendars")
        if payload is None:
            payload = self._fallback_list_calendars()
        return self._calendar_infos(payload)

    def _calendar_infos(self, payload: dict[str, object]) -> list[CalendarInfo]:
        calendars = payload.get("items", [])
        if not isinstance(calendars, list):
            return []
        return [
            CalendarInfo(
                calendar_id=str(item.get("calendar_id", "")),
                name=str(item.get("title", "")),
                source_title=self._optional_text(item.get("source_title")),
                color_hex=self._optional_text(item.get("color_hex")),
                writable=item["allows_content_modifications"] if isinstance(item.get("allows_content_modifications"), bool) else None,
            )
            for item in calendars
            if isinstance(item, dict)
        ]

    def calendar_access_status(self) -> dict[str, Any]:
        return self._run_helper("calendar-access-status")

    def list_events(
        self, start_iso: str, end_iso: str, calendar_id: str | None = None, limit: int = 100, query: str | None = None, any_word: bool = False,
    ) -> list[EventSummary]:
        try:
            start = parse_iso_datetime(start_iso)
            end = parse_iso_datetime(end_iso)
        except ValueError as exc:
            raise CalendarBridgeError("INVALID_INPUT", str(exc), "Provide valid ISO datetimes.") from exc
        if end <= start:
            raise CalendarBridgeError("INVALID_INPUT", "end_iso must be later than start_iso", "Provide a valid time window.")
        if (end - start) > timedelta(days=MAX_LIST_WINDOW_DAYS):
            raise CalendarBridgeError(
                "INVALID_INPUT",
                f"Time window must not exceed {MAX_LIST_WINDOW_DAYS} days.",
                "Query a narrower time range.",
            )
        if limit < 1 or limit > MAX_LIST_EVENTS_LIMIT:
            raise CalendarBridgeError(
                "INVALID_INPUT",
                f"limit must be between 1 and {MAX_LIST_EVENTS_LIMIT}.",
                f"Provide a limit between 1 and {MAX_LIST_EVENTS_LIMIT}.",
            )

        words = (query or "").casefold().split()
        collected: list[dict[str, object]] = []
        for items in self._event_pages(start, end, calendar_id, MAX_LIST_EVENTS_LIMIT if words else limit):
            matches = [item for item in items if self._has_words(item, words, any_word)]
            collected = self._dedupe_event_items([*collected, *matches], limit=limit)
            if len(collected) >= limit:
                break
        return [self._normalize_summary(item) for item in collected]

    @staticmethod
    def _has_words(item: dict[str, object], words: list[str], any_word: bool) -> bool:
        # Automation lists events without their notes.
        text = " ".join(str(item.get(field) or "") for field in ("title", "location", "notes")).casefold()
        found = [word in text for word in words]
        return any(found) if any_word else all(found)

    def list_all_events(self, start: datetime, end: datetime) -> list[EventSummary]:
        """Every event that touches the window, each repeat included, or an error if any could be missing."""
        pages = self._event_pages(start, end, None, MAX_LIST_EVENTS_LIMIT, native_only=True)
        return [self._normalize_summary(item) for item in self._dedupe_event_items([item for items in pages for item in items])]

    def _event_pages(
        self, start: datetime, end: datetime, calendar_id: str | None, limit: int, *, native_only: bool = False,
    ) -> Iterator[list[dict[str, object]]]:
        """Read the window in parts, each of at most limit events, until the caller has enough."""
        self.unread_calendars = []
        native = True
        cursor = start
        while cursor < end:
            # EventKit reads everything after the first page at once. Only automation needs short pages.
            short_end = min(cursor + timedelta(days=LIST_PAGE_WINDOW_DAYS), end)
            page_end = short_end if cursor == start else end
            payload = None
            if native:
                request = {"start": cursor.isoformat(), "end": page_end.isoformat(), "calendar_id": calendar_id, "limit": limit}
                read = self._checked_helper_read if cursor == start else self._helper_read
                payload = read("list-calendar-events", json.dumps(request))
            if payload is None:
                if native_only:
                    raise CalendarBridgeError(
                        "FULL_ACCESS_REQUIRED",
                        "This needs full Calendar access. Without it, repeating events cannot be read, so busy times would look free.",
                        "Call calendar_health to see what is missing, then ask the user to grant Calendar access.",
                    )
                native = False
                page_end = short_end
                payload = self._fallback_events_payload(cursor.isoformat(), page_end.isoformat(), calendar_id=calendar_id, limit=limit)
            raw_items = payload.get("items", [])
            items = [item for item in raw_items if isinstance(item, dict)] if isinstance(raw_items, list) else []
            yield items
            if native and len(items) >= MAX_LIST_EVENTS_LIMIT:
                # The helper returns the earliest events first and stops at its maximum, so go on from the last one.
                page_end = parse_iso_datetime(str(items[-1]["start"]))
                if page_end <= cursor:
                    raise CalendarBridgeError("TOO_MANY_EVENTS", "Too many events overlap to read them all.", "Choose a shorter time window.")
            cursor = page_end

    @staticmethod
    def _is_jxa_token(event_id: str) -> bool:
        return event_id.startswith("applescript::v2::%7B")

    @staticmethod
    def _jxa_lookup_corresponds(requested: str, returned: str) -> bool:
        prefix = "applescript::v2::"
        try:
            result = json.loads(unquote(returned[len(prefix):])) if returned.startswith(prefix) else None
            if not isinstance(result, dict) or result.get("v") != 2 or result.get("kind") not in {"uid", "id"}:
                return False
            aliases = (result.get("uid"), result.get("id"))
            if not requested.startswith(prefix):
                return any(value is not None and str(value) == requested for value in aliases)
            query = json.loads(unquote(requested[len(prefix):]))
            if not isinstance(query, dict) or query.get("v") != 2 or query.get("kind") not in {"uid", "id"}:
                return False
            expected = query.get("value")
            actual = result.get(query["kind"])
            if type(expected) is not type(actual) or expected != actual:
                return False
            scope = query.get("calendar")
            return scope == result.get("calendar") or (
                isinstance(scope, dict) and scope.get("kind") == "name"
                and scope.get("value") == result.get("calendar_name")
            )
        except (ValueError, TypeError, AttributeError):
            return False

    def get_event(self, event_id: str) -> EventDetail:
        if self._is_jxa_token(event_id):
            return self._normalize_detail(self._fallback_get_event(event_id), identifier_provider="jxa")
        provider = None
        try:
            payload = self._run_helper("get-calendar-event", event_id)
        except CalendarBridgeError as exc:
            if not self._should_use_fallback(exc, event_id):
                raise
            payload = self._fallback_get_event(event_id)
            provider = "jxa"
        return self._normalize_detail(payload, identifier_provider=provider)

    _MAX_BATCH_IDS = 10000
    _MAX_BATCH_PAYLOAD_BYTES = 32768

    def get_events(self, event_ids: Sequence[str]) -> dict[str, EventDetail | None]:
        """Resolve bounded batches without turning unanswered IDs into absence.

        None means a valid explicit native miss confirmed by the existing
        single-get fallback path, or a definitive miss on that path for a
        fallback identifier. Missing keys mean unknown. Malformed, duplicate,
        contradictory or unrequested entries stay unknown; canonical aliases
        require independent single-get confirmation.
        All input is validated before any helper call. Each JSON argv payload
        is at most 32768 UTF-8 bytes; at most 10000 input IDs are accepted.
        """
        if isinstance(event_ids, str | bytes | bytearray) or not isinstance(event_ids, Sequence):
            raise CalendarBridgeError("INVALID_INPUT", "event_ids must be a sequence of non-empty strings.", None)
        if len(event_ids) > self._MAX_BATCH_IDS:
            raise CalendarBridgeError("INVALID_INPUT", "At most 10000 event IDs may be requested.", None)

        ids: list[str] = []
        seen: set[str] = set()
        for event_id in event_ids:
            if not isinstance(event_id, str) or not event_id.strip():
                raise CalendarBridgeError("INVALID_INPUT", "Each event ID must be a non-empty string.", None)
            if len(json.dumps({"event_ids": [event_id]}).encode("utf-8")) > self._MAX_BATCH_PAYLOAD_BYTES:
                raise CalendarBridgeError("INVALID_INPUT", "An event ID exceeds the 32768-byte batch payload budget.", None)
            if event_id not in seen:
                seen.add(event_id)
                ids.append(event_id)
        if not ids:
            return {}

        fallback_ids = [event_id for event_id in ids if event_id.startswith("applescript::")]
        fallback_set = set(fallback_ids)
        # Legacy uid: identifiers have no supported resolver in current main.
        # Keep them unknown instead of manufacturing a definitive miss.
        native_ids = [event_id for event_id in ids if event_id not in fallback_set and not event_id.startswith("uid:")]
        chunks: list[list[str]] = []
        chunk: list[str] = []
        chunk_bytes = len(json.dumps({"event_ids": []}).encode("utf-8"))
        for event_id in native_ids:
            additional = len(json.dumps(event_id).encode("utf-8")) + (2 if chunk else 0)
            if chunk and chunk_bytes + additional > self._MAX_BATCH_PAYLOAD_BYTES:
                chunks.append(chunk)
                chunk = []
                chunk_bytes = len(json.dumps({"event_ids": []}).encode("utf-8"))
                additional = len(json.dumps(event_id).encode("utf-8"))
            chunk.append(event_id)
            chunk_bytes += additional
        if chunk:
            chunks.append(chunk)

        resolved: dict[str, EventDetail | None] = {}
        self._resolve_batch_individually(fallback_ids, resolved)
        for requested in chunks:
            try:
                payload = self._run_helper("get-calendar-events", json.dumps({"event_ids": requested}))
            except CalendarBridgeError as exc:
                if not self._should_use_read_fallback(exc):
                    raise
                self._resolve_batch_individually(requested, resolved, allow_missing=False)
                continue
            candidates = self._validated_batch_entries(payload, set(requested))
            for event_id, event in candidates.items():
                if event is None:
                    # Native absence cannot distinguish a stale EventKit ID
                    # from a live UID previously supplied by JXA.
                    self._resolve_batch_individually([event_id], resolved)
                elif event.event_id == event_id:
                    resolved[event_id] = event
                else:
                    self._confirm_batch_alias(event_id, event.event_id, resolved)
        return {event_id: resolved[event_id] for event_id in ids if event_id in resolved}

    def _resolve_batch_individually(
        self, event_ids: Sequence[str], resolved: dict[str, EventDetail | None],
        *, allow_missing: bool = True,
    ) -> None:
        for event_id in event_ids:
            try:
                event = self.get_event(event_id)
            except CalendarBridgeError as exc:
                if allow_missing and exc.error_code == "EVENT_NOT_FOUND" and (
                    not event_id.startswith("applescript::") or self._is_jxa_token(event_id)
                ):
                    resolved[event_id] = None
                continue
            except ValueError:
                continue
            # Only our verified JXA lookup may confirm a backend-specific alias;
            # arbitrary helper records cannot claim a differently scoped identity.
            if event.event_id == event_id or (
                event._identifier_provider == "jxa" and self._jxa_lookup_corresponds(event_id, event.event_id)
            ):
                resolved[event_id] = event

    def _confirm_batch_alias(
        self, requested_id: str, canonical_id: str, resolved: dict[str, EventDetail | None],
    ) -> None:
        try:
            event = self.get_event(requested_id)
        except (CalendarBridgeError, ValueError):
            return
        if event.event_id == canonical_id:
            resolved[requested_id] = event

    def _validated_batch_entries(
        self, payload: object, requested: set[str],
    ) -> dict[str, EventDetail | None]:
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            return {}
        candidates: dict[str, EventDetail | None] = {}
        seen: set[str] = set()
        duplicated: set[str] = set()
        for item in payload["items"]:
            if not isinstance(item, dict):
                continue
            event_id = item.get("event_id")
            if not isinstance(event_id, str) or event_id not in requested:
                continue
            if event_id in seen:
                duplicated.add(event_id)
                candidates.pop(event_id, None)
                continue
            seen.add(event_id)
            if item.get("found") is True and item.get("error_code") is None:
                raw = item.get("event")
                if not isinstance(raw, dict):
                    continue
                canonical_id = raw.get("event_id")
                if not isinstance(canonical_id, str) or not canonical_id.strip():
                    continue
                try:
                    EventDetail.model_validate(raw, strict=True)
                    candidates[event_id] = self._normalize_detail(raw)
                except ValueError:
                    continue
            elif (
                item.get("found") is False
                and item.get("error_code") == "EVENT_NOT_FOUND"
                and item.get("event") is None
            ):
                candidates[event_id] = None
        for event_id in duplicated:
            candidates.pop(event_id, None)
        return candidates

    def create_event(
        self,
        *,
        title: str,
        calendar_id: str,
        start_iso: str,
        end_iso: str,
        notes: str | None = None,
        location: str | None = None,
        all_day: bool = False,
        recurrence: dict[str, object] | None = None,
        alarms: list[dict[str, object]] | None = None,
    ) -> EventDetail:
        request = {
            "title": title,
            "calendar_id": calendar_id,
            "start": start_iso,
            "end": end_iso,
            "notes": notes,
            "location": location,
            "all_day": all_day,
        }
        if recurrence is not None:
            request["recurrence"] = inclusive_recurrence_end(recurrence)
        alarms = validate_alarms(alarms)
        if alarms is not None:
            request["alarms"] = alarms
        request["calendar_id"] = self._native_write_calendar_id(calendar_id)
        try:
            payload = self._run_helper("create-calendar-event", json.dumps(request))
        except CalendarBridgeError as exc:
            if not self._should_use_fallback(exc):
                raise
            if recurrence is not None:
                raise CalendarBridgeError(
                    "UNSUPPORTED_OPERATION",
                    "Native Calendar access failed. Calendar automation cannot create repeating events.",
                    "Open System Settings > Privacy & Security > Calendars and grant full Calendar access. "
                    "List calendars again and retry with the calendar ID from that list.",
                ) from exc
            # The identifier came from the JXA read fallback (a calendar NAME,
            # not a real EKCalendar.calendarIdentifier), so the native helper
            # can never resolve it. Create the event by name instead.
            payload = self._fallback_create_event(
                title=title,
                calendar_id=calendar_id,
                start_iso=start_iso,
                end_iso=end_iso,
                notes=notes,
                location=location,
                all_day=all_day,
                alarms=alarms,
            )
        return self._normalize_detail(payload)

    def update_event(
        self,
        event_id: str,
        *,
        title: str | None = None,
        calendar_id: str | None = None,
        start_iso: str | None = None,
        end_iso: str | None = None,
        notes: str | None = None,
        location: str | None = None,
        all_day: bool | None = None,
        recurrence: dict[str, object] | None = None,
        alarms: list[dict[str, object]] | None = None,
        scope: str | None = None,
        occurrence_start_iso: str | None = None,
    ) -> EventDetail:
        request: dict[str, object] = {}
        if title is not None:
            request["title"] = title
        if calendar_id is not None:
            request["calendar_id"] = calendar_id
        if start_iso is not None:
            request["start"] = start_iso
        if end_iso is not None:
            request["end"] = end_iso
        if notes is not None:
            request["notes"] = notes
        if location is not None:
            request["location"] = location
        if all_day is not None:
            request["all_day"] = all_day
        if recurrence is not None:
            request["recurrence"] = inclusive_recurrence_end(recurrence)
        alarms = validate_alarms(alarms)
        if alarms is not None:
            request["alarms"] = alarms
        request.update(_scope_request(scope, occurrence_start_iso))
        if self._is_jxa_token(event_id):
            if recurrence is not None:
                raise CalendarBridgeError("UNSUPPORTED_OPERATION", "Automation cannot apply recurrence.", None)
            return self._normalize_detail(self._fallback_update_event(
                event_id, title=title, calendar_id=calendar_id, start_iso=start_iso, end_iso=end_iso,
                notes=notes, location=location, all_day=all_day, alarms=alarms, scoped=scope is not None,
            ))
        if calendar_id is not None:
            request["calendar_id"] = self._native_write_calendar_id(calendar_id)
        try:
            payload = self._run_helper("update-calendar-event", event_id, json.dumps(request))
        except CalendarBridgeError as exc:
            if not self._should_use_fallback(exc, event_id):
                raise
            if recurrence is not None:
                # Automation can't write a recurrence rule. Falling back without
                # it would report success for a change that was never made.
                raise CalendarBridgeError(
                    "UNSUPPORTED_OPERATION", "Native Calendar access failed and automation cannot apply recurrence, so the update was not made through automation.",
                    "Grant full Calendar access, list the events again, and retry with the returned native event_id.",
                ) from exc
            payload = self._fallback_update_event(
                event_id,
                title=title,
                calendar_id=calendar_id,
                start_iso=start_iso,
                end_iso=end_iso,
                notes=notes,
                location=location,
                all_day=all_day,
                alarms=alarms,
                scoped=scope is not None,
            )
        return self._normalize_detail(payload)

    def delete_event(
        self, event_id: str, *, scope: str | None = None, occurrence_start_iso: str | None = None,
    ) -> EventDeletion:
        if self._is_jxa_token(event_id):
            return EventDeletion(bool(self._fallback_delete_event(event_id, scoped=scope is not None).get("deleted", False)))
        try:
            payload = self._run_helper(
                "delete-calendar-event", event_id, json.dumps(_scope_request(scope, occurrence_start_iso)),
            )
        except CalendarBridgeError as exc:
            if not self._should_use_fallback(exc, event_id):
                raise
            payload = self._fallback_delete_event(event_id, scoped=scope is not None)
        scope_value = payload.get("scope")
        occurrence_start = payload.get("occurrence_start")
        return EventDeletion(
            bool(payload.get("deleted", False)),
            scope_value if isinstance(scope_value, str) else None,
            occurrence_start if isinstance(occurrence_start, str) else None,
        )

    def _native_write_calendar_id(self, calendar_id: str) -> str:
        """Resolve a write target to its EventKit identifier when EventKit can list calendars.

        Callers often pass a calendar name. EventKit looks calendars up only by
        identifier, so an unresolved name would push the write onto Calendar
        automation, which cannot replace or clear alarms. When EventKit cannot
        enumerate calendars, the value is returned unchanged and automation
        remains the fallback.
        """
        if self._helper_read_blocked():
            return calendar_id
        try:
            payload = self._run_helper("list-calendar-calendars")
        except CalendarBridgeError:
            return calendar_id
        calendar = match_calendar(self._calendar_infos(payload), calendar_id)
        if calendar.writable is False:
            raise CalendarBridgeError(
                "CALENDAR_READ_ONLY",
                f"Calendar '{calendar.name}' (source: {calendar.source_title or 'unknown'}) does not allow modifications.",
                "Choose a writable calendar from calendar_list_calendars and pass its calendar_id.",
            )
        return calendar.calendar_id

    def _run_helper(self, command: str, *args: str) -> dict[str, Any]:
        helper_binary = self._ensure_helper()
        try:
            completed = run_helper([str(helper_binary), command, *args], timeout=self._HELPER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            message = "Apple Calendar helper timed out while waiting for EventKit."
            suggestion = "Retry the request, or confirm Calendar access is available on this Mac."
            if command.startswith(("create-", "update-", "delete-")):
                message += " The write outcome is unknown."
                suggestion = "List or fetch the affected event before retrying."
            raise CalendarBridgeError("HELPER_TIMEOUT", message, suggestion) from exc
        except OSError as exc:
            raise CalendarBridgeError(
                "HELPER_UNAVAILABLE",
                f"Could not run the native helper '{helper_binary}': {exc}.",
                "This server requires macOS with the compiled Calendar helper available.",
            ) from exc
        output = completed.stdout.strip()
        if completed.returncode != 0:
            raise self._map_helper_error(output, completed.stderr.strip())
        if not output:
            return {}

        try:
            payload = json.loads(output)
        except json.JSONDecodeError as exc:
            raise CalendarBridgeError(
                "INVALID_HELPER_OUTPUT",
                f"Native helper returned invalid JSON: {exc.msg}.",
                "Inspect the helper output and retry.",
            ) from exc

        if not isinstance(payload, dict):
            raise CalendarBridgeError(
                "INVALID_HELPER_OUTPUT",
                "Native helper output must decode to a JSON object.",
                "Inspect the helper output and retry.",
            )
        return payload

    def _ensure_helper(self) -> Path:
        if not self.helper_source.exists():
            raise CalendarBridgeError(
                "HELPER_SOURCE_MISSING",
                f"Missing native helper source at '{self.helper_source}'.",
                "Restore the shared Swift helper and retry.",
            )
        try:
            helper_binary = ensure_helper_bundle(self.helper_source, self.helper_build_dir, CALENDAR_HELPER_BUNDLE)
        except NativeHelperError as exc:
            raise CalendarBridgeError(exc.error_code, str(exc), exc.suggestion or "Confirm Xcode command line tools and Swift are available, then retry.") from exc
        self.helper_binary = helper_binary
        return helper_binary

    def _map_helper_error(self, stdout_text: str, stderr_text: str) -> CalendarBridgeError:
        if stdout_text:
            try:
                payload = json.loads(stdout_text)
            except json.JSONDecodeError:
                payload = None
            if isinstance(payload, dict):
                return CalendarBridgeError(
                    str(payload.get("error_code", "HELPER_EXECUTION_FAILED")),
                    str(payload.get("message", "Native helper execution failed.")),
                    payload.get("suggestion"),
                )
        return CalendarBridgeError(
            "HELPER_EXECUTION_FAILED",
            stderr_text or stdout_text or "Native helper execution failed.",
            "Inspect helper stderr and retry.",
        )

    def _should_use_read_fallback(self, error: CalendarBridgeError) -> bool:
        return error.error_code in {
            "PERMISSION_DENIED",
            "PERMISSION_REQUEST_FAILED",
            "PERMISSION_TIMEOUT",
            "PERMISSION_UNKNOWN",
            "HELPER_SOURCE_MISSING",
            "HELPER_COMPILE_FAILED",
            "HELPER_EXECUTION_FAILED",
        }

    @staticmethod
    def is_occurrence_id(event_id: str) -> bool:
        return event_id.startswith("occurrence::")

    def _should_use_fallback(self, error: CalendarBridgeError, event_id: str | None = None) -> bool:
        # Calendar automation cannot resolve native occurrence IDs, even if the helper is unavailable.
        if event_id is not None and self.is_occurrence_id(event_id):
            return False
        # CALENDAR_NOT_FOUND / EVENT_NOT_FOUND on top of the read-fallback
        # codes: when the native EventKit helper only has write-only access
        # (no can_read_events), every id the caller ever saw came from the
        # JXA read fallback below, i.e. a calendar NAME or a synthetic
        # "applescript::..." event id, never a real EKCalendar/EKEvent
        # identifier. The native helper can then never resolve it, no matter
        # how valid the id is, so the same request has to be retried through
        # the JXA fallback instead of surfacing a confusing "not found".
        # When the helper confirms full read access, the native "not found" is
        # authoritative for native ids and Calendar.app UIDs (the helper also
        # resolves EventKit external identifiers), so retrying through JXA would
        # only scan every calendar and time out. Legacy "applescript::" ids and
        # UIDs shared by several events still need automation.
        if self._should_use_read_fallback(error) or error.error_code == "EVENT_ID_AMBIGUOUS":
            return True
        if error.error_code not in {"CALENDAR_NOT_FOUND", "EVENT_NOT_FOUND"}:
            return False
        if event_id is not None and event_id.startswith("applescript::"):
            return True
        return not self._helper_read_confirmed()

    def _helper_read_confirmed(self) -> bool:
        try:
            payload = self.calendar_access_status()
        except CalendarBridgeError:
            return False
        return bool(payload.get("can_read_events", False))

    def _helper_read_blocked(self) -> bool:
        try:
            payload = self.calendar_access_status()
        except CalendarBridgeError:
            return False
        if payload.get("can_read_events", False):
            self._readable_helpers.add(self.helper_source)
            return False
        self._readable_helpers.discard(self.helper_source)
        return True

    def _helper_read(self, *command: str) -> dict[str, Any] | None:
        """Run a read command, or return None when Calendar automation must answer instead."""
        try:
            return self._run_helper(*command)
        except CalendarBridgeError as exc:
            if not self._should_use_read_fallback(exc):
                raise
            return None

    def _checked_helper_read(self, *command: str) -> dict[str, Any] | None:
        """Like _helper_read, but also None when the helper has no read access.

        The check costs about as much as a read, so once it has passed the two run together.
        The check cannot be skipped: with write-only access EventKit answers a read with an
        empty list, not an error.
        """
        if self.helper_source not in self._readable_helpers:
            return None if self._helper_read_blocked() else self._helper_read(*command)
        with ThreadPoolExecutor(max_workers=1) as pool:
            read = pool.submit(self._helper_read, *command)
            blocked = self._helper_read_blocked()
        return None if blocked else read.result()

    def _fallback_list_calendars(self) -> dict[str, Any]:
        script = """
function run(argv) {
  const app = Application("Calendar");
  const items = app.calendars().map(function(cal) {
    const name = cal.name();
    let writable = null;
    try { writable = cal.writable(); } catch (_) {}
    return {
      calendar_id: name,
      title: name,
      source_title: null,
      color_hex: null,
      allows_content_modifications: writable
    };
  });
  return JSON.stringify({items: items});
}
"""
        return self._run_jxa(script)

    def _fallback_list_events(self, start_iso: str, end_iso: str, calendar_id: str | None = None, limit: int = 100) -> dict[str, Any]:
        start = datetime.fromisoformat(start_iso)
        end = datetime.fromisoformat(end_iso)
        script = self._JXA_ID_HELPERS + self._JXA_ALARM_HELPERS + """
function isAllDay(startDate, endDate) {
  return startDate.getHours() === 0 &&
    startDate.getMinutes() === 0 &&
    startDate.getSeconds() === 0 &&
    endDate.getHours() === 23 &&
    endDate.getMinutes() === 59;
}

function run(argv) {
  const start = new Date(argv[0]);
  const end = new Date(argv[1]);
  const calendarFilter = argv[2] || "";
  const limit = parseInt(argv[3], 10);
  const app = Application("Calendar");
  const items = [];

  app.calendars().forEach(function(cal) {
    const calendarName = cal.name();
    if (calendarFilter && calendarName !== calendarFilter) {
      return;
    }
    const events = cal.events.whose({
      startDate: {
        // Calendar compares whole seconds. Fetch one extra second and trim it
        // before applying the limit so the lower bound is inclusive.
        _greaterThan: new Date(start.getTime() - 1000),
        _lessThan: end
      }
    })();

    events.forEach(function(evt, eventIndex) {
      const startDate = evt.startDate();
      if (startDate < start || startDate >= end) return;
      const endDate = evt.endDate();
      const title = evt.summary() || "";
      const eventId = eventIdentifier(cal, evt, eventIndex);
      items.push({
        event_id: eventId,
        title: title,
        calendar_id: calendarName,
        calendar_name: calendarName,
        start: startDate.toISOString(),
        end: endDate.toISOString(),
        all_day: isAllDay(startDate, endDate),
        location: evt.location ? (evt.location() || null) : null,
        alarms: eventAlarms(evt)
      });
    });
  });

  // Duplicate provider identities are display-only. Retain every row instead
  // of collapsing twins, but do not hand out an actionable ambiguous token.
  const counts = Object.create(null);
  items.forEach(function(item) { counts[item.event_id] = (counts[item.event_id] || 0) + 1; });
  items.forEach(function(item, row) {
    if (counts[item.event_id] <= 1) { return; }
    const token = decodeEventIdentifier(item.event_id);
    token.kind = "weak";
    token.value = null;
    token.row = row;
    token.start = item.start;
    token.end = item.end;
    token.title = item.title;
    item.event_id = "applescript::v2::" + encodeURIComponent(JSON.stringify(token));
  });

  items.sort(function(a, b) {
    const dateOrder = new Date(a.start) - new Date(b.start);
    if (dateOrder !== 0) {
      return dateOrder;
    }
    return a.title.localeCompare(b.title);
  });

  return JSON.stringify({items: items.slice(0, isNaN(limit) ? 100 : limit)});
}
"""
        return self._run_jxa(script, start.isoformat(), end.isoformat(), calendar_id or "", str(limit), timeout=self._JXA_TIMEOUT_SECONDS)

    # Fallback IDs name their backend, calendar scope, and UID/id namespace.
    # Legacy bare IDs are resolved only when their meanings agree; metadata-only
    # composites are read-only and cannot safely identify a mutation target.
    _JXA_ALARM_HELPERS = """
function readAlarmCollection(evt, kind) {
  // JXA's object-specifier proxy can stall on computed collection access.
  // Use the scripting dictionary's concrete accessors for nested alarms.
  switch (kind) {
    case "displayAlarms": return evt.displayAlarms();
    case "soundAlarms": return evt.soundAlarms();
    case "mailAlarms": return evt.mailAlarms();
    case "openFileAlarms": return evt.openFileAlarms();
  }
  throw new Error("UNSUPPORTED_ALARM_TYPE");
}
function eventAlarms(evt) {
  try {
    const alarms = [];
    ["displayAlarms", "soundAlarms", "mailAlarms", "openFileAlarms"].forEach(function(kind) {
      readAlarmCollection(evt, kind).forEach(function(alarm) {
        const absolute = alarm.triggerDate();
        if (absolute instanceof Date && Number.isFinite(absolute.getTime())) {
          alarms.push({type: "absolute", absolute: absolute.toISOString()});
        } else {
          const offset = alarm.triggerInterval();
          alarms.push({type: "relative", offset_minutes: Number.isSafeInteger(offset) ? offset : null});
        }
      });
    });
    return alarms;
  } catch (error) {
    // Older Calendar scripting dictionaries cannot expose every alarm type.
    return null;
  }
}
function prepareAlarmUpdate(app, evt, alarms) {
  if (alarms === null) { return null; }
  // Existing alarms cannot be removed reliably through Calendar automation on
  // supported host configurations. Refuse before changing any event fields.
  try {
    const kinds = ["displayAlarms", "soundAlarms", "mailAlarms", "openFileAlarms"];
    for (let index = 0; index < kinds.length; index++) {
      const existing = readAlarmCollection(evt, kinds[index]);
      if (!Array.isArray(existing) || existing.length > 0) {
        return {error: "ALARM_EDIT_REQUIRES_NATIVE"};
      }
    }
  } catch (_) {
    return {error: "ALARM_EDIT_REQUIRES_NATIVE"};
  }
  const replacements = alarms.map(function(alarm) {
    return alarm.minutes_before !== undefined
      ? {triggerInterval: -alarm.minutes_before}
      : {triggerDate: new Date(alarm.absolute_iso)};
  });
  return {app: app, replacements: replacements};
}
function applyAlarmUpdate(evt, update) {
  if (update === null) { return; }
  try {
    update.replacements.forEach(function(properties) { evt.displayAlarms.push(update.app.DisplayAlarm(properties)); });
  } catch (error) {
    // A push can persist an alert before reporting failure, and concurrent
    // provider-created alerts are not owned by this attempt. Never delete
    // individual alerts without provable ownership or claim rollback.
    throw new Error("ALARM_INSERT_STATUS_UNKNOWN: " + String(error));
  }
}

"""

    _JXA_ID_HELPERS = """
function readIdentifier(obj, field) {
  try { return typeof obj[field] === "function" ? obj[field]() : null; }
  catch (_) { return null; }
}
function usableId(value) {
  return (typeof value === "string" && value.trim().length > 0) ||
    (typeof value === "number" && Number.isSafeInteger(value));
}
function sameId(left, right) { return typeof left === typeof right && left === right; }
function calendarSelector(cal) {
  const id = readIdentifier(cal, "id");
  return usableId(id) ? {kind: "id", value: id} : {kind: "name", value: cal.name()};
}
function eventIdentifier(cal, evt, row) {
  const uid = readIdentifier(evt, "uid");
  const id = readIdentifier(evt, "id");
  const strongUid = typeof uid === "string" && uid.length > 0;
  const payload = {
    v: 2, calendar: calendarSelector(cal), calendar_name: cal.name(),
    kind: strongUid ? "uid" : (usableId(id) ? "id" : "weak"),
    value: strongUid ? uid : (usableId(id) ? id : null),
    uid: strongUid ? uid : null, id: usableId(id) ? id : null
  };
  if (payload.kind === "weak") {
    payload.row = row === undefined ? null : row;
    payload.start = evt.startDate().toISOString();
    payload.end = evt.endDate().toISOString();
    payload.title = evt.summary() || "";
  }
  return "applescript::v2::" + encodeURIComponent(JSON.stringify(payload));
}
function decodeEventIdentifier(value) {
  const prefix = "applescript::v2::";
  if (value.indexOf(prefix + "%7B") !== 0) { return null; }
  const payload = JSON.parse(decodeURIComponent(value.slice(prefix.length)));
  if (!payload || payload.v !== 2 || !payload.calendar ||
      ["id", "name"].indexOf(payload.calendar.kind) < 0 ||
      !usableId(payload.calendar.value) ||
      (payload.calendar.kind === "name" && typeof payload.calendar.value !== "string") ||
      ["uid", "id", "weak"].indexOf(payload.kind) < 0) {
    throw new Error("INVALID_EVENT_IDENTIFIER");
  }
  if ((payload.kind !== "weak" && !usableId(payload.value)) ||
      (payload.kind === "uid" && typeof payload.value !== "string")) {
    throw new Error("INVALID_EVENT_IDENTIFIER");
  }
  return payload;
}
function sameCandidate(left, right) {
  if (left.index !== right.index) { return false; }
  const leftId = readIdentifier(left.event, "id");
  const rightId = readIdentifier(right.event, "id");
  if (usableId(leftId) && usableId(rightId)) {
    return sameId(leftId, rightId) &&
      readIdentifier(left.event, "uid") === readIdentifier(right.event, "uid");
  }
  const leftUid = readIdentifier(left.event, "uid");
  const rightUid = readIdentifier(right.event, "uid");
  return typeof leftUid === "string" && leftUid.length > 0 && leftUid === rightUid;
}
function uniqueCandidates(items) {
  const unique = [];
  items.forEach(function(item) {
    if (!unique.some(function(prior) { return sameCandidate(prior, item); })) { unique.push(item); }
  });
  if (unique.length > 1) { throw new Error("AMBIGUOUS_EVENT_IDENTIFIER"); }
  return unique[0] || null;
}
function identifierMatches(calendars, field, value, strict) {
  const items = [];
  calendars.forEach(function(entry) {
    const query = {};
    query[field] = value;
    const matches = entry.calendar.events.whose(query)();
    if (matches.length > 1000) { throw new Error("IDENTIFIER_LOOKUP_LIMIT"); }
    let verified = 0;
    matches.forEach(function(evt) {
      const actual = readIdentifier(evt, field);
      if (!sameId(actual, value)) {
        if (strict) { throw new Error("UNVERIFIABLE_EVENT_IDENTIFIER"); }
        return;
      }
      verified += 1;
      if (verified > 1) { throw new Error("AMBIGUOUS_EVENT_IDENTIFIER"); }
      items.push({calendar: entry.calendar, event: evt, index: entry.index});
    });
  });
  return items;
}
"""

    _JXA_FIND_EVENT = _JXA_ID_HELPERS + _JXA_ALARM_HELPERS + """
function findEventByUid(app, identifier, calendarNameHint, requireStable) {
  if (identifier.length > 32768) { throw new Error("IDENTIFIER_LOOKUP_LIMIT"); }
  const snapshot = app.calendars();
  if (snapshot.length > 1000) { throw new Error("IDENTIFIER_LOOKUP_LIMIT"); }
  const calendars = snapshot.map(function(cal, index) { return {calendar: cal, index: index}; });
  const token = decodeEventIdentifier(identifier);
  if (token) {
    if (token.kind === "weak") { throw new Error("UNSUPPORTED_EVENT_IDENTIFIER"); }
    const scoped = calendars.filter(function(entry) {
      const actual = token.calendar.kind === "id"
        ? readIdentifier(entry.calendar, "id") : entry.calendar.name();
      return sameId(actual, token.calendar.value);
    });
    if (scoped.length !== 1) { throw new Error("AMBIGUOUS_OR_MISSING_CALENDAR"); }
    if (requireStable && token.calendar_name !== scoped[0].calendar.name()) {
      throw new Error("STALE_CALENDAR_IDENTIFIER");
    }
    const found = uniqueCandidates(identifierMatches(scoped, token.kind, token.value, true));
    // Legacy UID data can resemble the new protocol. Refuse conflicting meanings.
    const legacy = uniqueCandidates(identifierMatches(calendars, "uid", identifier, true));
    if (legacy && (!found || !sameCandidate(legacy, found))) {
      throw new Error("AMBIGUOUS_EVENT_IDENTIFIER");
    }
    return found;
  }
  const scoped = calendarNameHint
    ? calendars.filter(function(entry) { return entry.calendar.name() === calendarNameHint; })
    : calendars;
  const uidMatches = identifierMatches(scoped, "uid", identifier, true);
  const idValues = [identifier];
  const numeric = Number(identifier);
  if (Number.isSafeInteger(numeric) && String(numeric) === identifier) { idValues.push(numeric); }
  let unavailable = false;
  let candidates = uidMatches.slice();
  idValues.forEach(function(value) {
    try { candidates = candidates.concat(identifierMatches(scoped, "id", value, true)); }
    catch (error) {
      if (/AMBIGUOUS|UNVERIFIABLE|LOOKUP_LIMIT/.test(String(error))) { throw error; }
      unavailable = true;
    }
  });
  const strong = uniqueCandidates(candidates);
  if (unavailable) { throw new Error("UNSUPPORTED_IDENTIFIER_NAMESPACE"); }
  if (strong) { return strong; }
  if (identifier.indexOf("applescript::") === 0) {
    if (requireStable) { throw new Error("UNSUPPORTED_WEAK_EVENT_IDENTIFIER"); }
    const parts = identifier.split("::");
    const calName = parts[1];
    const start = new Date(parts[2]);
    const title = parts.slice(3).join("::");
    if (!Number.isFinite(start.getTime())) { throw new Error("INVALID_EVENT_IDENTIFIER"); }
    const found = [];
    calendars.filter(function(entry) { return entry.calendar.name() === calName; }).forEach(function(entry) {
      const matches = entry.calendar.events.whose({summary: title, startDate: start})();
      if (matches.length > 1000) { throw new Error("IDENTIFIER_LOOKUP_LIMIT"); }
      matches.forEach(function(evt) {
        if (evt.summary() !== title || evt.startDate().getTime() !== start.getTime()) {
          throw new Error("UNVERIFIABLE_EVENT_IDENTIFIER");
        }
        found.push({calendar: entry.calendar, event: evt, index: entry.index});
      });
    });
    // Weak identities cannot establish physical equality for duplicate matches.
    if (found.length > 1) { throw new Error("AMBIGUOUS_EVENT_IDENTIFIER"); }
    return found[0] || null;
  }
  return null;
}

// true, false, or null when Calendar's scripting dictionary can't say.
function eventRepeats(evt) {
  try { return Boolean(evt.recurrence && evt.recurrence()); }
  catch (_) { return null; }
}

// Automation writes to the whole series and cannot pick occurrences, so it
// must not write to an event known to repeat, whether or not the caller named
// a scope: an unscoped write would change or delete every occurrence without
// the user choosing that. A scoped write is also refused when Calendar can't
// say whether the event repeats.
function refusesRepeatingWrite(evt, scoped) {
  const repeats = eventRepeats(evt);
  return repeats === true || (scoped && repeats !== false);
}

function eventRecord(cal, evt) {
  const startDate = evt.startDate();
  const endDate = evt.endDate();
  return {
    event_id: eventIdentifier(cal, evt),
    title: evt.summary() || "",
    calendar_id: cal.name(),
    calendar_name: cal.name(),
    start: startDate.toISOString(),
    end: endDate.toISOString(),
    all_day: startDate.getHours() === 0 && startDate.getMinutes() === 0 &&
      endDate.getHours() === 23 && endDate.getMinutes() === 59,
    location: evt.location ? (evt.location() || null) : null,
    notes: evt.description ? (evt.description() || null) : null,
    alarms: eventAlarms(evt),
    recurring: eventRepeats(evt)
  };
}
"""

    def _fallback_get_event(self, event_id: str) -> dict[str, Any]:
        script = self._JXA_FIND_EVENT + """
function run(argv) {
  const app = Application("Calendar");
  const found = findEventByUid(app, argv[0], "");
  if (!found) {
    return JSON.stringify({__error__: "EVENT_NOT_FOUND"});
  }
  return JSON.stringify(eventRecord(found.calendar, found.event));
}
"""
        return self._run_jxa_event(script, event_id)

    def _fallback_create_event(
        self,
        *,
        title: str,
        calendar_id: str,
        start_iso: str,
        end_iso: str,
        notes: str | None,
        location: str | None,
        all_day: bool,
        alarms: list[dict[str, object]] | None = None,
    ) -> dict[str, Any]:
        script = self._JXA_FIND_EVENT + """
function run(argv) {
  const app = Application("Calendar");
  const calName = argv[0];
  const cal = app.calendars.byName(calName);
  if (!cal || !cal.exists()) {
    return JSON.stringify({__error__: "CALENDAR_NOT_FOUND"});
  }
  const newEvent = app.Event({
    summary: argv[1],
    startDate: new Date(argv[2]),
    endDate: new Date(argv[3]),
    location: argv[4],
    description: argv[5]
  });
  cal.events.push(newEvent);
  try {
    if (argv[6] === "true") { newEvent.alldayEvent = true; }
    const alarmUpdate = prepareAlarmUpdate(app, newEvent, JSON.parse(argv[7]));
    if (alarmUpdate !== null && alarmUpdate.error) {
      throw new Error(alarmUpdate.error);
    }
    applyAlarmUpdate(newEvent, alarmUpdate);
    return JSON.stringify(eventRecord(cal, newEvent));
  } catch (error) {
    // Only this newly created event belongs to the failed creation attempt.
    // Never remove inherited/default alerts individually during cleanup.
    try { newEvent.delete(); }
    catch (cleanupError) {
      throw new Error("EVENT_CREATE_CLEANUP_FAILED: " + String(error) + "; cleanup: " + String(cleanupError));
    }
    if (error.message === "ALARM_EDIT_REQUIRES_NATIVE") {
      return JSON.stringify({__error__: "ALARM_EDIT_REQUIRES_NATIVE"});
    }
    if (String(error).includes("ALARM_INSERT_STATUS_UNKNOWN")) {
      return JSON.stringify({__error__: "ALARM_INSERT_FAILED"});
    }
    throw error;
  }
}
"""
        return self._run_jxa_event(
            script,
            calendar_id,
            title,
            start_iso,
            end_iso,
            location or "",
            notes or "",
            "true" if all_day else "false",
            json.dumps(alarms),
            mutation=True,
        )

    def _fallback_update_event(
        self,
        event_id: str,
        *,
        title: str | None,
        calendar_id: str | None,
        start_iso: str | None,
        end_iso: str | None,
        notes: str | None,
        location: str | None,
        all_day: bool | None,
        alarms: list[dict[str, object]] | None = None,
        scoped: bool = False,
    ) -> dict[str, Any]:
        fields = {
            "scoped": scoped,
            "title": title,
            "calendar_id": calendar_id,
            "start": start_iso,
            "end": end_iso,
            "notes": notes,
            "location": location,
            "all_day": all_day,
            "alarms": alarms,
        }
        script = self._JXA_FIND_EVENT + """
function run(argv) {
  const app = Application("Calendar");
  const eventId = argv[0];
  const fields = JSON.parse(argv[1]);
  const found = findEventByUid(app, eventId, "", true);
  if (!found) {
    return JSON.stringify({__error__: "EVENT_NOT_FOUND"});
  }
  if (refusesRepeatingWrite(found.event, fields.scoped)) {
    return JSON.stringify({__error__: "RECURRING_SCOPE_NEEDS_NATIVE"});
  }
  let cal = found.calendar;
  let evt = found.event;

  const wantsMove = fields.calendar_id && fields.calendar_id !== cal.name();
  if (wantsMove) {
    return JSON.stringify({__error__: "UNSUPPORTED_OPERATION"});
  }


  // Calendar.app validates every single assignment, so the write order matters
  // whenever both boundaries move. Writing the new start first while the old
  // end is still in place yields start > end when the event is pushed later in
  // the day, and Calendar rejects it with -10025 ("start date must be before
  // end date"). Assign whichever boundary keeps the intermediate state valid.
  const newStart = fields.start !== null ? new Date(fields.start) : null;
  const newEnd = fields.end !== null ? new Date(fields.end) : null;
  const prospectiveStart = newStart || evt.startDate();
  const prospectiveEnd = newEnd || evt.endDate();
  if (!Number.isFinite(prospectiveStart.getTime()) || !Number.isFinite(prospectiveEnd.getTime()) || prospectiveEnd <= prospectiveStart) {
    return JSON.stringify({__error__: "INVALID_INPUT"});
  }
  const alarmUpdate = prepareAlarmUpdate(app, evt, fields.alarms === undefined ? null : fields.alarms);
  if (alarmUpdate !== null && alarmUpdate.error) {
    return JSON.stringify({__error__: alarmUpdate.error});
  }
  const writesFields = ["title", "start", "end", "location", "notes", "all_day"].some(function(field) {
    return fields[field] !== null && fields[field] !== undefined;
  });
  if (alarmUpdate !== null && writesFields) {
    // Even equal values express a field write. Do not combine fallible field
    // assignments with alert insertion when automation cannot roll them back.
    return JSON.stringify({__error__: "ALARM_EDIT_REQUIRES_NATIVE"});
  }
  if (fields.title !== null) { evt.summary = fields.title; }

  if (newStart !== null && newEnd !== null && newStart >= evt.endDate()) {
    // Moving later: widen the end first, then pull the start up behind it.
    evt.endDate = newEnd;
    evt.startDate = newStart;
  } else {
    // Moving earlier or overlapping: start first is always valid here, because
    // the new start stays before the old end.
    if (newStart !== null) { evt.startDate = newStart; }
    if (newEnd !== null) { evt.endDate = newEnd; }
  }

  if (fields.location !== null) { evt.location = fields.location; }
  if (fields.notes !== null) { evt.description = fields.notes; }
  if (fields.all_day !== null) { evt.alldayEvent = fields.all_day; }
  // Complete field writes and fallible record reads before adding initial
  // alarms. A later field error must not leave new alerts on this event.
  const record = eventRecord(cal, evt);
  applyAlarmUpdate(evt, alarmUpdate);
  record.alarms = eventAlarms(evt);
  return JSON.stringify(record);
}
"""
        return self._run_jxa_event(script, event_id, json.dumps(fields), mutation=True)

    def _fallback_delete_event(self, event_id: str, *, scoped: bool = False) -> dict[str, Any]:
        script = self._JXA_FIND_EVENT + """
function run(argv) {
  const app = Application("Calendar");
  const found = findEventByUid(app, argv[0], "", true);
  if (!found) {
    return JSON.stringify({__error__: "EVENT_NOT_FOUND"});
  }
  if (refusesRepeatingWrite(found.event, argv[1] === "scoped")) {
    return JSON.stringify({__error__: "RECURRING_SCOPE_NEEDS_NATIVE"});
  }
  found.event.delete();
  return JSON.stringify({deleted: true});
}
"""
        return self._run_jxa_event(script, event_id, "scoped" if scoped else "", mutation=True)

    def _run_jxa_event(self, script: str, *args: str, mutation: bool = False) -> dict[str, Any]:
        try:
            payload = self._run_jxa(script, *args, timeout=self._JXA_TIMEOUT_SECONDS)
        except CalendarBridgeError as error:
            if mutation and error.error_code in {"APPLESCRIPT_FALLBACK_FAILED", "APPLESCRIPT_FALLBACK_TIMEOUT", "INVALID_HELPER_OUTPUT"}:
                if error.apple_event_failure and error.apple_event_failure.kind == "timeout":
                    raise
                warning = "The mutation outcome is unknown. Inspect the affected event in Calendar.app before retrying."
                if error.apple_event_failure:
                    warning = f"{error.apple_event_failure.suggestion} {warning}"
                raise CalendarBridgeError(error.error_code, error.message, warning) from error
            raise
        if mutation and not payload:
            raise CalendarBridgeError("INVALID_HELPER_OUTPUT", "Calendar returned no mutation result.",
                "The mutation outcome is unknown. Inspect Calendar.app before retrying.")
        error_code = payload.get("__error__")
        if error_code == "RECURRING_SCOPE_NEEDS_NATIVE":
            raise _automation_scope_error()
        if error_code == "ALARM_EDIT_REQUIRES_NATIVE":
            raise CalendarBridgeError(
                "ALARM_EDIT_REQUIRES_NATIVE",
                "Calendar automation requires native EventKit for existing-alarm edits or combined alarm and field edits; no event fields were changed.",
                "Use native EventKit access for this alarm edit, or omit alarms to preserve existing alerts.",
            )
        if error_code == "ALARM_INSERT_FAILED":
            raise CalendarBridgeError("ALARM_INSERT_FAILED", "Calendar rejected initial alerts and the newly created event was removed.",
                "No new event remains. Use native EventKit access for this creation.")
        if error_code == "INVALID_INPUT":
            raise CalendarBridgeError("INVALID_INPUT", "The prospective event time window is invalid.", "Use valid dates with end after start; no fallback fields were changed.")
        if error_code == "UNSUPPORTED_OPERATION":
            raise CalendarBridgeError(
                "UNSUPPORTED_OPERATION",
                "Automation cannot safely preserve all event fields during calendar moves.",
                "Use native Calendar access to move this event.",
            )
        if error_code:
            raise CalendarBridgeError(
                str(error_code),
                f"No matching calendar item found via the AppleScript fallback (id/name '{args[0] if args else ''}').",
                "List calendars or events first to discover a valid current id.",
            )
        return payload

    def _fallback_events_payload(self, start_iso: str, end_iso: str, calendar_id: str | None = None, limit: int = 100) -> dict[str, Any]:
        if calendar_id:
            return self._fallback_list_events(start_iso, end_iso, calendar_id=calendar_id, limit=limit)
        return self._fallback_list_events_across_calendars(start_iso, end_iso, limit=limit)

    def _fallback_list_events_across_calendars(self, start_iso: str, end_iso: str, limit: int = 100) -> dict[str, Any]:
        seen_calendar_ids: set[str] = set()
        items: list[dict[str, object]] = []
        read_calendar = False
        skipped: CalendarBridgeError | None = None
        for calendar in self.list_calendars():
            calendar_key = calendar.calendar_id or calendar.name
            if not calendar_key or calendar_key in seen_calendar_ids:
                continue
            seen_calendar_ids.add(calendar_key)
            remaining = limit - len(items)
            if remaining <= 0:
                break
            try:
                payload = self._fallback_list_events(start_iso, end_iso, calendar_id=calendar_key, limit=remaining)
            except CalendarBridgeError as exc:
                # Every calendar would fail the same way, so say why instead of returning nothing.
                if exc.apple_event_failure and exc.apple_event_failure.kind in {"automation_denied", "automation_consent_required"}:
                    raise
                if exc.error_code in {"APPLESCRIPT_FALLBACK_FAILED", "APPLESCRIPT_FALLBACK_TIMEOUT"}:
                    skipped = exc
                    if calendar.name not in self.unread_calendars:
                        self.unread_calendars.append(calendar.name)
                    continue
                raise
            read_calendar = True
            items.extend(self._dedupe_event_items(payload.get("items", []), limit=remaining))
        if not read_calendar and skipped is not None:
            raise skipped
        items.sort(key=lambda item: (str(item.get("start", "")), str(item.get("title", ""))))
        return {"items": self._dedupe_event_items(items, limit=limit)}

    def _dedupe_event_items(self, items: object, *, limit: int | None = None) -> list[dict[str, object]]:
        dedupe_keys: set[tuple[str, str, str, str, str]] = set()
        unique_items: list[dict[str, object]] = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            dedupe_key = (
                str(item.get("event_id", "")),
                str(item.get("calendar_id", "")),
                str(item.get("start", "")),
                str(item.get("end", "")),
                str(item.get("title", "")),
            )
            if dedupe_key in dedupe_keys:
                continue
            dedupe_keys.add(dedupe_key)
            unique_items.append(item)
            if limit is not None and len(unique_items) >= limit:
                break
        return unique_items

    def _run_jxa(self, script: str, *args: str, timeout: int = _JXA_TIMEOUT_SECONDS) -> dict[str, Any]:
        try:
            completed = subprocess.run(
                ["osascript", "-l", "JavaScript", "-e", script, "--", *args],
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise CalendarBridgeError(
                "APPLESCRIPT_FALLBACK_TIMEOUT",
                "Calendar AppleScript fallback timed out.",
                "Use a narrower list window. For event lookup, grant native EventKit full Calendar access, list events again for native identifiers, then retry.",
            ) from exc
        except OSError as exc:
            raise CalendarBridgeError(
                "OSASCRIPT_UNAVAILABLE",
                f"Could not run 'osascript': {exc}.",
                "This server requires macOS with osascript available.",
            ) from exc
        output = completed.stdout.strip()
        if completed.returncode != 0:
            if "EVENT_CREATE_CLEANUP_FAILED" in completed.stderr:
                raise CalendarBridgeError("EVENT_CREATE_CLEANUP_FAILED", "Calendar could not remove the new event after fallback creation failed.", "The creation outcome is unknown. Inspect Calendar.app before retrying.")
            if "ALARM_INSERT_STATUS_UNKNOWN" in completed.stderr:
                raise CalendarBridgeError("ALARM_INSERT_STATUS_UNKNOWN", "Calendar could not confirm completion of initial alert insertion.",
                    "The alert outcome is unknown. No individual alerts were deleted. Inspect this event in Calendar.app before retrying.")
            if "ALARM_RESTORE_FAILED" in completed.stderr:
                raise CalendarBridgeError("ALARM_RESTORE_FAILED", "Calendar rejected the alert change and could not remove alerts added during the attempt.", "The alert outcome is unknown. Inspect this event in Calendar.app before retrying.")
            message = completed.stderr.strip() or output or "Calendar AppleScript fallback failed."
            failure = classify_apple_event_error(message, "Calendar")
            raise CalendarBridgeError(
                "APPLESCRIPT_FALLBACK_FAILED",
                message,
                failure.suggestion if failure else "Confirm Calendar.app automation is allowed, then retry.",
                apple_event_failure=failure,
            )
        if not output:
            return {}
        try:
            payload = json.loads(output)
        except json.JSONDecodeError as exc:
            raise CalendarBridgeError(
                "INVALID_HELPER_OUTPUT",
                f"Calendar AppleScript fallback returned invalid JSON: {exc.msg}.",
                "Inspect the fallback output and retry.",
            ) from exc
        if not isinstance(payload, dict):
            raise CalendarBridgeError(
                "INVALID_HELPER_OUTPUT",
                "Calendar AppleScript fallback output must decode to a JSON object.",
                "Inspect the fallback output and retry.",
            )
        return payload

    def _normalize_summary(self, raw_event: dict[str, Any]) -> EventSummary:
        return EventSummary(
            event_id=str(raw_event.get("event_id", "")),
            title=str(raw_event.get("title", "")),
            calendar_id=str(raw_event.get("calendar_id", "")),
            calendar_name=str(raw_event.get("calendar_name", "")),
            start=str(raw_event.get("start", "")),
            end=str(raw_event.get("end", "")),
            all_day=bool(raw_event.get("all_day", False)),
            location=self._optional_text(raw_event.get("location")),
            availability=None,
            alarms=raw_event.get("alarms"),
            recurring=raw_event["recurring"] if isinstance(raw_event.get("recurring"), bool) else None,
        )

    def _normalize_detail(
        self, raw_event: dict[str, object], *, identifier_provider: str | None = None,
    ) -> EventDetail:
        summary_dict = self._normalize_summary(raw_event).model_dump()
        summary_dict["notes"] = self._optional_text(raw_event.get("notes"))
        if raw_event.get("recurrence_rule") is not None:
            summary_dict["recurrence_rule"] = raw_event["recurrence_rule"]
        if raw_event.get("attendees") is not None:
            summary_dict["attendees"] = raw_event["attendees"]
        if raw_event.get("alarms") is not None:
            summary_dict["alarms"] = raw_event["alarms"]
        detail = EventDetail.model_validate(summary_dict)
        detail._identifier_provider = identifier_provider
        return detail

    def _optional_text(self, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None
