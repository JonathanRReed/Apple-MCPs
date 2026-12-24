<!-- mcp-name: io.github.JonathanRReed/apple-tools-mcp -->

# Apple-Tools-MCP

Unified MCP server for ten Apple apps on macOS (Mail, Calendar, Reminders, Messages, Contacts, Notes, Shortcuts, Files, System, and Maps), plus daily and weekly briefings, communications triage, contact-aware routing, saved defaults, and action history with undo (archiving cannot be undone automatically). Optional integrations also cover Photos, Music, Home snapshots, and Apple Health exports.

Call `system_get_device_info` without arguments for this Mac's model, chip, memory, and macOS version, or configure a [local CSV inventory](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleSystem-MCP/README.md#about-this-mac-and-device-lookup) with no online lookup.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/), Python 3.11 or later, and Xcode Command Line Tools (`xcode-select --install`). Run `setup` to connect Claude Code, Codex, Claude Desktop, or Cursor, pick an access level, and walk through macOS permissions, and run `doctor` any time to check your Mac without changing anything:

```bash
uvx apple-tools-mcp setup
uvx apple-tools-mcp doctor
```

To configure an MCP client by hand, include only the `env` settings you want to change from defaults:

```json
{
  "mcpServers": {
    "apple-tools": {
      "command": "uvx",
      "args": ["apple-tools-mcp"],
      "env": {
        "APPLE_MESSAGES_MCP_SAFETY_MODE": "safe_readonly",
        "APPLE_MAIL_MCP_CONFIRM_ACTIONS": "1"
      }
    }
  }
}
```

See [README.md](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md) for the optional skills plugin and Claude Desktop bundles, and [SECURITY.md](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) for [safety modes](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md#what-each-mode-allows), [confirmation](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md#confirm-mail-and-messages-actions), and [allowlists](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md#what-the-allowlists-limit).

## Shorter tool lists

`tools/list` returns every tool by default, with `search_tools` and `get_tool_info` always available. Set `APPLE_AGENT_MCP_TOOL_LIST` to `all` (default), `search` (exposes discovery tools plus `apple_run_read_tool` and `apple_run_tool`), or comma-separated app names such as `calendar,mail`. Unlisted tools can still be called by name, so this shortens context and is never a safety setting.

## Assistant defaults and state

Apple-Tools-MCP saves defaults for mail account, archive mailbox, calendar, reminders list, notes folder, preferred communication channel (`messages`, `mail`, or `auto`), preferred target type (`phone`, `email`, or `auto`), and per-contact overrides in `~/.apple-tools-mcp/preferences.json` (override with `APPLE_AGENT_MCP_STATE_FILE`).

- `apple_detect_defaults()` returns saved preferences without probing apps (`probe_status: "not_probed"`). Call `apple_detect_defaults(probe_apps=true)` to discover and save missing defaults (which may open Mail or Notes and ask for permissions), or manage them directly with `apple_get_preferences` and `apple_update_preferences`.
- `apple_health`, `apple_recheck_permissions`, `apple_overview`, and `apple://overview` never open apps or ask for permissions.
- Action history and undo live in `~/.apple-tools-mcp/actions.json`, checked against current permissions before display. Preview tools leave preferences and history unchanged.
- Archiving stays in the message's selected account and does not save a guess. To clear an archive default saved by an older version, call `apple_update_preferences` with `default_archive_mailbox` and `default_archive_account` set to `""`.

## Photos, Music and Home

These tools start off until you set the options below in the server environment or Claude Desktop extension settings and restart. Photos and Music can open on first use and ask for macOS Automation permission.

| Tool | Setting | Example arguments |
| --- | --- | --- |
| `apple_search_photos` | `APPLE_PHOTOS_ENABLED=1` | `{"action":"search","query":"July 2025","limit":5}` |
| `apple_get_music` | `APPLE_MUSIC_MODE=read` | `{"action":"search","query":"Miles Davis"}` |
| `apple_control_music` | `APPLE_MUSIC_MODE=playback` | `{"action":"pause"}` |
| `apple_get_home` | `APPLE_HOME_SNAPSHOT` set to an absolute file path | `{"section":"accessories","room":"Kitchen"}` |

Photos searches through the app's search field (`albums` lists albums, and `album` takes an album ID in `query`) and returns IDs, filenames, dates, and favorite status with no image bytes or coordinates. Music supports `status`, `search`, `playlists`, and `playlist` (passing a numeric ID string in `query`), while `playback` mode also runs `play`, `pause`, `next`, and `previous` on the current queue without editing your library. [Home Snapshot](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Companions/README.md#read-a-home) saves one home's rooms, accessories, selected readings, and scene names (`rooms`, `accessories`, or `scenes`), so check `captured_at` and refresh in Home Snapshot on your Mac for new readings.

## Apple Health and Fitness

Use `apple_get_health_data` on your Mac to read an Apple Health export without any extra iPhone app, since [HealthKit on macOS](https://developer.apple.com/documentation/healthkit/hkhealthstore/ishealthdataavailable()) cannot read your Health store. Replace the export file to refresh it.

1. Open Health on your iPhone, tap Summary, tap your picture or initials, and choose [Export All Health Data](https://support.apple.com/guide/iphone/iph5ede58c3d/ios).
2. Move the ZIP (or extracted `export.xml`) to a folder outside the folders your agent can browse.
3. Set `APPLE_HEALTH_EXPORT` to that absolute path (for example `/Users/you/Health/export.zip`, or "Apple Health export file" in Claude Desktop) and restart. Clear the setting and restart to revoke access.

Example query for up to five workouts recorded in May, including Apple Watch and third-party workouts:

```json
{"metric": "workouts", "limit": 5, "start_date": "2026-05-01", "end_date": "2026-05-31"}
```

Supported metrics are `workouts`, `activity_rings` (daily Move, Exercise, and Stand values and goals), `steps`, `heart_rate`, `resting_heart_rate`, `walking_running_distance`, `active_energy`, and `sleep`. Samples can overlap across devices, so adding them can overcount. Dates are optional and inclusive using each entry's local start date, results return newest first (default limit 10, max 100), and `exported_at` and `truncated` show freshness and whether more matched. New queries scan the export, up to eight recent results stay cached in memory until the file changes or the server restarts, and names, device details, and GPS routes are omitted (your client may send results to its model provider). Server status uses `apple_health`.

## Permissions, GUI input, and transport

- Contact names on Messages responses (`display_name` and `contact_id`, exact owners only) require an explicit Contacts tool call first to build the helper and request access. Messages reads never build the helper or prompt for Contacts and report `contact_names_status` instead. See [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md) for permissions and error codes.
- `apple_open_application`, `apple_control_frontmost_app`, and `system_gui_*` require `APPLE_SYSTEM_MCP_SAFETY_MODE=full_access`, bundle IDs in `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS`, and per-action MCP form confirmation. See [Apple System MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleSystem-MCP/README.md) and [Application lookup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleSystem-MCP/README.md#application-lookup).
- Mail attachment rules are in [Apple Mail MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleMail-MCP/README.md), and calendar IDs and alerts are in [Selecting calendar and event identifiers](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Calendar-MCP/README.md#selecting-calendar-and-event-identifiers).
- Uses `stdio` by default. Set `APPLE_AGENT_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)). For official MCP conformance (`APPLE_AGENT_MCP_CONFORMANCE_MODE=1`, for CI and protocol testing only), see [CONTRIBUTING.md](https://github.com/JonathanRReed/Apple-MCPs/blob/main/CONTRIBUTING.md).
