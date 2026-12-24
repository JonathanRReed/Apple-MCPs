<!-- mcp-name: io.github.JonathanRReed/apple-calendar-mcp -->

# Apple Calendar MCP

Read, search, find free time, create, update, and delete events in Apple Calendar on macOS.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/), Python 3.11 or later, and Xcode Command Line Tools (`xcode-select --install`) for the Swift helper. Run with `uvx apple-calendar-mcp`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-calendar -- uvx apple-calendar-mcp
```

```json
{
  "mcpServers": {
    "apple-calendar": {
      "command": "uvx",
      "args": ["apple-calendar-mcp"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_CALENDAR_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)). Requires Calendar access.

## Safety modes

Set `APPLE_CALENDAR_MCP_SAFETY_MODE`:

- `safe_readonly`, read calendars and events
- `safe_manage`, the default, also create, update, and delete events
- `full_access`, the same as `safe_manage`

Set `APPLE_CALENDAR_MCP_ALLOWED_CALENDARS` (reads and writes) or `APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS` (writes only, keeping other calendars readable) to comma-separated exact calendar names. When both are set, writes must pass both, moves check source and destination, and unresolved targets are refused. To read everything while writing only to one calendar, add this to `env`:

```json
{"APPLE_CALENDAR_MCP_SAFETY_MODE": "safe_manage", "APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS": "AI Planning"}
```

## Selecting calendar and event identifiers

Call `calendar_list_calendars` and pass its `calendar_id` unchanged to event tools. With native EventKit read access, calendar names resolve case-insensitively (`AMBIGUOUS_CALENDAR` if several match), while the Automation fallback uses calendar names and `applescript::` event IDs. After changing Calendar permissions, restart the server and re-list calendars and events to refresh native IDs, and always treat event IDs as opaque.

## Search, free time, alerts, and repeating events

- `calendar_list_events` accepts up to 366 days and 500 events per request, plus an optional `query` that falls back to matching any word (`some_words_only: true`) when no event matches every word. `calendar_find_free_time` returns gaps long enough inside optional `daily_hours` (every timed event counts as busy, all-day events are listed separately, and full Calendar access is required).
- Native helper calls stop after 90 seconds with `HELPER_TIMEOUT`. If a write timed out, fetch or list the event before retrying.
- `calendar_create_event` and `calendar_update_event` accept `alarms` as `{ "minutes_before": 15 }` (0 to 525600) or `{ "absolute_iso": "2030-10-11T10:00:00Z" }` (explicit UTC offset required), up to 100 per event. Omit `alarms` on update to keep existing alerts, or pass `[]` to clear them. Full alarm replacement and clearing require native EventKit access (`ALARM_EDIT_REQUIRES_NATIVE` under fallback). Thanks to LightSpeedSpirit for the original event-alarm contribution ([#26](https://github.com/JonathanRReed/Apple-MCPs/pull/26)).
- Creating, updating, or deleting repeating events requires native Calendar access (`UNSUPPORTED_OPERATION` under Automation fallback). `calendar_list_events` returns a separate `event_id` per occurrence. Pass `scope` as `"occurrence"`, `"following"`, or `"series"` (omitting `scope` prompts via MCP form when supported or returns `RECURRING_EVENT_SCOPE_REQUIRED` without changing anything, and older series IDs also accept `occurrence_start_iso`). Thanks to vlasovpe-sg for the report and root-cause analysis ([issue #79](https://github.com/JonathanRReed/Apple-MCPs/issues/79)).

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
