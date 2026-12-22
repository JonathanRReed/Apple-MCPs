<!-- mcp-name: io.github.JonathanRReed/apple-calendar-mcp -->

# Apple Calendar

MCP server for Apple Calendar on macOS.

Provides access to calendars and events through EventKit. Keep Calendar as the system of record while enabling agents to read, create, update, and delete events.

## When to use

- Calendar-only workflows
- EventKit-backed calendar access without the all-in-one server
- Tighter app-level separation for scheduling

## What It Does

- Discover and list calendars
- Create, read, update, and delete events
- Tool discovery helpers `search_tools` and `get_tool_info` for context-constrained clients
- Today resources and planning prompts
- Health checks that distinguish empty results from blocked access
- Read fallback through Calendar.app automation when native EventKit reads are blocked on supported local setups
- Permission recovery: `calendar_permission_guide`, `calendar_recheck_permissions`

## Install On This Mac

<details>
<summary>Quick start (uvx, from PyPI)</summary>

With [uv](https://docs.astral.sh/uv/getting-started/installation/) installed:

```bash
uvx apple-calendar-mcp
```

No clone, no venv management.

</details>

<details>
<summary>From a clone</summary>

```bash
git clone https://github.com/JonathanRReed/Apple-MCPs.git
cd Apple-MCPs
uv sync --all-packages
```

This builds one workspace environment with every server's entry point in `.venv/bin` (for example `.venv/bin/apple-calendar-mcp`). You can also point an MCP client at `Apple-Calendar-MCP/start.sh`, which prefers `uv run` and falls back to a plain venv bootstrap (Python 3.11+ required).

</details>

## Install In AI Agents

<details>
<summary>Generic MCP client config</summary>

```json
{
  "mcpServers": {
    "apple-calendar": {
      "command": "uvx",
      "args": ["apple-calendar-mcp"],
      "env": {
        "APPLE_CALENDAR_MCP_SAFETY_MODE": "safe_manage"
      }
    }
  }
}
```

Running from a clone instead? Use `/path/to/Apple-MCPs/Apple-Calendar-MCP/start.sh` as the command with empty `args`.

</details>

<details>
<summary>Claude Code example</summary>

```bash
claude mcp add --transport stdio --scope user apple-calendar -- uvx apple-calendar-mcp
```

`--scope user` makes the server available in every project. To share it with one repository through its `.mcp.json` instead, use `--scope project`.

</details>

## Selecting calendar and event identifiers

Ask `calendar_list_events` for at most 366 days and up to 500 events per request. Split longer searches by date.

Call `calendar_list_calendars`, select the intended calendar by its displayed name and source, and pass its returned `calendar_id` unchanged to `calendar_list_events`, `calendar_create_event` or the destination of `calendar_update_event`. Native EventKit listings return native identifiers; automation listings use calendar names as identifiers. When EventKit can read calendars, a calendar name passed to `calendar_create_event` or `calendar_update_event` is resolved to its native calendar, ignoring case and extra whitespace, so the write keeps full alarm support. A name shared by several calendars returns `AMBIGUOUS_CALENDAR` with the candidates; pass the intended `calendar_id` instead. Unknown names return `CALENDAR_NOT_FOUND` and read-only calendars return `CALENDAR_READ_ONLY`. Without native calendar read access, names still use automation.

After changing Calendar permissions, restart the MCP server and call `calendar_list_calendars` again to refresh identifiers. For full alarm replacement or clearing, list events with the native `calendar_id` and pass the returned native `event_id` to `calendar_update_event`. Existing `applescript::` event IDs still use automation after permissions change. Treat event IDs as opaque: re-list to obtain native IDs instead of rewriting an existing token. Calendar writability, safety modes and allowlists still apply.

## Bridge Batch Lookup

The internal Python `CalendarBridge.get_events(event_ids)` method batches native lookups without adding an MCP tool. Pass a sequence of non-empty strings, at most 10000 input IDs. Duplicate input IDs are resolved once. Requests are chunked to an exact 32768-byte UTF-8 JSON argv budget, including JSON escaping; an individual oversized ID is rejected before any lookup.

The returned mapping distinguishes:
- An event value: a validated response for the requested ID
- None: an explicit native miss confirmed through the existing single-get/JXA fallback, or a definitive miss on that fallback path
- An absent key: unknown, including unanswered, malformed, contradictory, duplicate-response, mismatched, or unsupported entries

JXA-issued IDs are opaque versioned tokens that identify the Automation backend, calendar scope, and exact UID or id() namespace/value. Do not parse or construct them. UID-less events keep their actual typed id() value; distinct events with identical metadata no longer collapse. Rows without usable identifiers, or duplicate provider identities, receive display-only weak tokens. Weak tokens cannot prove absence or authorize writes.

Versioned tokens resolve directly through verified, server-filtered JXA lookups. A single matching calendar and event are required; ambiguous, unavailable, malformed, or mismatched lookups remain unknown. No unfiltered event-directory scan is used. Lookup snapshots are capped at 1000 calendars and 1000 returned matches per query, and identifiers at 32768 characters. Legacy bare UID/id values still resolve when their namespaces unambiguously identify the same event. Legacy calendar/start/title composites remain readable when unique, but cannot authorize mutations or definitive batch absence. Legacy values that resemble versioned tokens are rejected if their meanings conflict.

Legacy fallback identifiers, including encoded identifiers that could also be literal provider UIDs, require collision checks across calendars. Those exact queries can exceed the 30-second fallback deadline on large calendar stores. A timeout is an explicit error and does not establish absence or permit a mutation. Full native EventKit access avoids that fallback lookup for native identifiers: grant the host app full Calendar access, list events again to obtain native IDs, then retry. Existing fallback identifiers retain their strict collision checks.

Native misses retry the single-get/JXA path. If the whole native batch cannot answer, a fallback miss for an opaque native ID remains unknown because JXA may use a different identifier format. A verified versioned JXA miss can establish absence. Permission or per-ID confirmation failures remain unknown; non-fallback whole-helper transport failures remain explicit errors. A valid native reply with a different canonical ID requires a separate single-get lookup confirming that canonical ID. Conflicting or unconfirmed aliases remain unknown. Unsupported legacy `uid:` IDs remain unknown without a lookup. Callers must not delete mappings for absent keys.

JXA in-place updates and deletion require a strong, unique identity and reject stale calendar names before writing. Calendar moves through the JXA fallback are explicitly unsupported because cloning cannot safely preserve every event field. Native Calendar moves remain available. Recurrence updates through versioned JXA IDs are also unsupported.

The native batch command itself reports EventKit-only lookup outcomes. Synthetic IDs produce UNSUPPORTED_IDENTIFIER; native EVENT_NOT_FOUND alone is not a confirmed absence across both backends.

## Safety Modes

Set `APPLE_CALENDAR_MCP_SAFETY_MODE`:

- `safe_readonly`, read calendars and events
- `safe_manage`, the default, also create, update and delete events
- `full_access`, the same as `safe_manage`

### Calendar allowlists

Set these environment variables in your MCP client's configuration, then restart the server:

| Variable | Effect |
| --- | --- |
| `APPLE_CALENDAR_MCP_ALLOWED_CALENDARS` | Comma-separated calendar names the server may read or modify. Calendar listings, event listings, event details, and Calendar resources respect this scope. |
| `APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS` | Additional comma-separated calendar names the server may create, update, or delete events in. It does not hide other readable calendars. |

For an assistant that may read your schedule but only write to a dedicated calendar:

```json
{
  "APPLE_CALENDAR_MCP_SAFETY_MODE": "safe_manage",
  "APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS": "AI Planning"
}
```

Leaving either allowlist unset or empty applies no restriction from that list. When both are set, writes must pass both; `safe_readonly` blocks all writes regardless of either list. Moving an event checks both the source and destination calendar. A write with an unresolved target is rejected when an allowlist is configured.

Names are exact, case-sensitive matches after trimming configuration whitespace. Every calendar with a matching name is included, so use unique calendar names for security-sensitive scopes. `calendar_health` reports the configured write allowlist.

These are policies enforced by the Python MCP server, not a macOS sandbox. Direct use of the native helper or bridge library does not enforce them. macOS permissions still apply, and your MCP client may send returned data to its model provider.

## Transport

`stdio` is the default and recommended transport. Set `APPLE_CALENDAR_MCP_TRANSPORT=streamable-http` (with optional `APPLE_CALENDAR_MCP_HOST` and `APPLE_CALENDAR_MCP_PORT`) to serve Streamable HTTP instead.

See [how to require a token over HTTP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http).

## macOS Permissions

- Calendar access is required
- A call to the native helper stops after 90 seconds with `HELPER_TIMEOUT`. If it was a change, list or fetch the event before retrying, because the change may have happened.
- `calendar_health` reports native `access_status`, read access, and write access without trying AppleScript fallback or requesting permissions. Explicit Calendar reads can still use the existing automation fallback.

## Launch Checklist

- Add `uvx apple-calendar-mcp` (or a clone's `Apple-Calendar-MCP/start.sh`) to your MCP client
- Reload or reconnect the client so the Calendar tool surface is loaded into context
- Call `calendar_health` first
- If access is blocked or `access_status` is `not_determined`, call `calendar_permission_guide`
- After changing macOS permissions, call `calendar_recheck_permissions`

## Prompting Notes

- `tools/list` returns the full Calendar tool surface. Context-constrained clients can use `search_tools` first, then `get_tool_info` for the Calendar tool they need.
- Before creating events, confirm the date, time, duration, and title with the user
- When you create an event or list events in a time window, times without a UTC offset use your Mac's local time zone on the dates you enter.
- Use Calendar for scheduled time blocks, meetings, and appointments

## Related

- [Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md)

### Event alerts

`calendar_create_event` and `calendar_update_event` accept `alarms`: an array of `{ "minutes_before": 15 }` or `{ "absolute_iso": "2030-10-11T10:00:00Z" }` objects. Absolute dates require an explicit `Z` or UTC offset; timezone-naive dates are rejected. Relative offsets must be whole minutes from 0 through 525600; each event accepts at most 100 alarms. Omit `alarms` to preserve existing alerts on update, or pass `[]` to clear them.

Event detail and list responses include alarm metadata. EventKit reports relative, absolute, and location alerts. Full alarm replacement and clearing require native EventKit access. The Calendar scripting fallback can create initial display alerts and read the alert types exposed by Calendar's scripting dictionary. If an alarm edit requires removing existing alerts, or the existing alert collections cannot be read, it returns `ALARM_EDIT_REQUIRES_NATIVE` before changing any event fields. Omit `alarms` to preserve existing alerts while updating other fields. Fallback updates that combine explicit `alarms` (including `[]`) with any non-null title, time, location, notes or all-day field require native EventKit, even if that field already has the supplied value. An unchanged `calendar_id` is not a field write; moves remain unsupported. Alarm-only updates can add initial display alerts when all four alert collections are readable and empty; `[]` is then a no-op. Fallible event-record reads finish before insertion. If an insertion fails or a mutation times out, the outcome may be unknown: no individual alerts are deleted, and the event must be inspected before retrying.

`calendar_health` reports `alarm_edit_backend: "native_eventkit"` and `can_edit_existing_alarms`, based on native read/write permission. Calendar writability and server safety rules still apply to each edit.

Thanks to LightSpeedSpirit for the original event-alarm contribution in [PR #26](https://github.com/JonathanRReed/Apple-MCPs/pull/26).

### Repeating events

Creating a repeating event requires native Calendar access. If Calendar automation is the only option, the server returns `UNSUPPORTED_OPERATION` before attempting to create the event through automation.

With native access, `calendar_list_events` returns a distinct `event_id` for each occurrence of a repeating event. Pass the ID unchanged to get, update or delete that occurrence. Calendar automation cannot resolve native occurrence IDs. If an ID stops resolving after a move or sync, list the events again.

- Set `scope` to `"occurrence"` for one occurrence, `"following"` for that occurrence and every later one, or `"series"` for the whole series.
- With an occurrence ID, omit `occurrence_start_iso`. If you supply it, it must match the listed start. A mismatch returns `OCCURRENCE_MISMATCH` without changing the event.
- An older series ID still returns the first occurrence. To update or delete one occurrence or those following it, also pass the listed `start` as `occurrence_start_iso`.

A write to a repeating event without `scope` changes nothing. If the client supports MCP forms (elicitation) and the call names an occurrence, the server asks the user to choose: only this occurrence, this and all following, or the whole series. Otherwise it returns `RECURRING_EVENT_SCOPE_REQUIRED`, telling the agent to ask the user and call again. The user, not the model, makes the choice, so an agent can't delete a whole series by guessing. A user who declines the question gets `CANCELLED_BY_USER`. Events that don't repeat work exactly as before.

An occurrence edited on its own gets its own `event_id`; writes through it accept the same `scope`. With `"series"`, a new `start_iso`/`end_iso` moves every occurrence by the same amount. `deleted` in the response reports whether the targeted occurrences are actually gone. Writes to a repeating event need native EventKit access. Calendar automation acts on the whole series and can't pick occurrences, so for an event it reports as repeating it returns `UNSUPPORTED_OPERATION` and changes nothing, with or without a `scope`. If Calendar can't say whether an event repeats, a write with a `scope` is refused and a write without one goes ahead, so grant full access when repeating events matter.

Thanks to vlasovpe-sg for the detailed report and root-cause analysis in [issue #79](https://github.com/JonathanRReed/Apple-MCPs/issues/79).
