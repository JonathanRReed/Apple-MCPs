<!-- mcp-name: io.github.JonathanRReed/apple-tools-mcp -->

# Apple-Tools-MCP

Unified MCP server for Apple apps on macOS.

Use Mail, Calendar, Reminders, Messages, Contacts, Notes, Shortcuts, Files, System and Maps through one server. You can also enable Photos, Music, Apple Health exports and Apple Home snapshots.

## What It Does

- Read context across multiple Apple apps
- Unified actions across all apps
- Prompts for day planning, communications triage, and meeting prep
- Persistent defaults for mail, calendar, reminders, notes, and communication routing
- Per-contact preferences for people who always route a specific way
- Helper workflows for communication routing, archiving mail, capturing follow-ups, and collaboration summaries
- Mail thread helpers and Contacts method editing in one place
- Preview, audit, and undo for reversible actions. Archiving a message can't be undone automatically
- Files-aware attachment and document workflows within scoped roots
- System-aware workflows using the frontmost app, clipboard, notifications, running apps, and assistant-relevant macOS settings
- Combined system snapshots for briefing and routing
- Explicit macOS settings writes for appearance, Finder, Dock, and key accessibility preferences
- Bounded GUI fallback tools when a native app-domain MCP cannot complete a task directly
- Finder-aware file workflows, Finder tags, recent locations, and iCloud Drive awareness through Apple Files
- Travel-aware workflows using Apple Maps for place search and route estimates
- Daily briefing, weekly briefing, and communications-triage tools
- Prompt fallback via `apple_list_prompts` and `apple_get_prompt`
- Mark a Messages conversation as read on macOS 27, through a Shortcut you create once
- One install target instead of ten separate configurations

## About This Mac

Call `system_get_device_info` without arguments for the model, chip, memory and macOS version. To match serials against your own records, configure a [local CSV inventory](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleSystem-MCP/README.md#about-this-mac-and-device-lookup). The server makes no online lookup.

## Photos, Music and Home

These tools start disabled. Set the options you need in the server environment or Claude Desktop extension settings, then restart. Photos and Music can open on first use and ask for macOS Automation permission.

| Tool | Setting | Example arguments |
| --- | --- | --- |
| `apple_search_photos` | `APPLE_PHOTOS_ENABLED=1` | `{"action":"search","query":"July 2025","limit":5}` |
| `apple_get_music` | `APPLE_MUSIC_MODE=read` | `{"action":"search","query":"Miles Davis"}` |
| `apple_control_music` | `APPLE_MUSIC_MODE=playback` | `{"action":"pause"}` |
| `apple_get_home` | `APPLE_HOME_SNAPSHOT` set to an absolute file path | `{"section":"accessories","room":"Kitchen"}` |

Photos uses the app's search field. Use `albums` to list albums, then `album` with the ID in `query`. Results include IDs, filenames, dates and favorite status. The tool returns no image bytes or coordinates.

Music supports `status`, `search`, `playlists` and `playlist`. For one playlist, pass its numeric ID as a string in `query`. Playback mode also allows `play`, `pause`, `next` and `previous` on the current queue. It does not edit your library.

[Home Snapshot](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Companions/README.md#read-a-home) saves one home's rooms, accessories, selected readings and scene names. Choose `rooms`, `accessories` or `scenes`. Check `captured_at` before using a reading. Refresh in Home Snapshot on your Mac for new data.

## Apple Health and Fitness

Use `apple_get_health_data` on your Mac to read an export from Apple Health. No additional app is required on your iPhone. [HealthKit on macOS](https://developer.apple.com/documentation/healthkit/hkhealthstore/ishealthdataavailable()) can't read your Health store. To refresh the snapshot, replace the export.

1. Open Health on your iPhone. Tap Summary, then your picture or initials, then [Export All Health Data](https://support.apple.com/guide/iphone/iph5ede58c3d/ios).
2. Transfer the ZIP to a private folder on your Mac outside the folders your agent can browse. You can also use the extracted `export.xml`.
3. Set `APPLE_HEALTH_EXPORT` in the unified server's environment to the absolute file path, such as `/Users/you/Health/export.zip`. In the Claude Desktop bundle, use **Apple Health export file**. Restart the server. Clear the setting and restart to disable access.

For example, call `apple_get_health_data` with these arguments to see up to five workouts recorded in May, including Apple Watch workouts and workouts saved by other apps.

```json
{"metric": "workouts", "limit": 5, "start_date": "2026-05-01", "end_date": "2026-05-31"}
```

Use `activity_rings` for daily Move, Exercise and Stand values and goals. For individual samples, choose `steps`, `heart_rate`, `resting_heart_rate`, `walking_running_distance`, `active_energy` or `sleep`. Samples can overlap across devices. Adding them can overcount.

Both dates are optional and inclusive. The tool uses each entry's local start date and returns the newest entries first. The default limit is 10 and the maximum is 100. Check `exported_at` for the snapshot date and `truncated` to see whether more entries matched. New queries scan the export, so large files can take time. The server keeps up to eight recent results in memory and discards them when a query detects a changed or missing file. Restart to clear them immediately.

The tool omits names, device details and GPS routes. Your client can send results to its model provider. The separate `apple_health` tool reports server status.

## When to use

- Personal assistant workflows across multiple Apple apps
- Cross-app operations (e.g., Calendar and Reminders together)
- Simpler setup without wiring each standalone MCP separately

## Tool Discovery

Apple-Tools-MCP exposes its full tool surface through `tools/list`, with `readOnlyHint`/`destructiveHint` annotations and structured output schemas. For context-constrained clients:

- `search_tools` finds tools by name, aliases, and domain tags
- `get_tool_info` loads the full schema and examples for one tool on demand
- generated code-mode wrappers are exported under `generated/tool_wrappers/python`

## Install On This Mac

<details>
<summary>Quick start (uvx, from PyPI)</summary>

With [uv](https://docs.astral.sh/uv/getting-started/installation/) installed:

```bash
uvx apple-tools-mcp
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

This builds one uv workspace environment with the unified entrypoint at `.venv/bin/apple-tools-mcp` plus every standalone server's console script (`bash scripts/install_all.sh` does the same, with a venv fallback for machines without uv). You can also point an MCP client at `Apple-Tools-MCP/start.sh`, which prefers `uv run` and falls back to a plain venv bootstrap (Python 3.11+ required).

</details>

## Install In AI Agents

<details>
<summary>Generic MCP client config</summary>

```json
{
  "mcpServers": {
    "apple-tools": {
      "command": "uvx",
      "args": ["apple-tools-mcp"],
      "env": {
        "APPLE_MAIL_MCP_SAFETY_PROFILE": "safe_manage",
        "APPLE_CALENDAR_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_REMINDERS_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_FILES_MCP_ALLOWED_ROOTS": "/Users/you/Desktop,/Users/you/Documents,/Users/you/Downloads,/Users/you/Library/Mobile Documents/com~apple~CloudDocs",
        "APPLE_FILES_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_SYSTEM_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_CONTACTS_MCP_SAFETY_MODE": "safe_manage",
        "APPLE_NOTES_MCP_SAFETY_MODE": "full_access",
        "APPLE_MESSAGES_MCP_SAFETY_MODE": "full_access",
        "APPLE_SHORTCUTS_MCP_SAFETY_MODE": "full_access"
      }
    }
  }
}
```

These values are the defaults for `uvx` and `pip` installs, so you only need the lines you want to change. With these values, replies and forwards are saved as drafts for you to send. To let the assistant send email itself, set `APPLE_MAIL_MCP_SAFETY_PROFILE` to `full_access`. The Claude Desktop bundle defaults Mail to `full_access`, as earlier bundles did; change it under Settings > Extensions > Apple Tools > Configure. Restart the client after changing `env`.

Add `"APPLE_MAIL_MCP_CONFIRM_ACTIONS": "1"` to the server's `env` block to ask before sending or deleting email. Add `"APPLE_MESSAGES_MCP_CONFIRM_SENDS": "1"` to ask before sending a message, reply or file, or marking a conversation as read. The unified server uses these same settings for its routing tools. In the Claude Desktop bundle, use "Ask before sending or deleting mail" and "Ask before sending messages". [If Claude Desktop can't show the question](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md#confirm-mail-and-messages-actions), the action is refused.

[SECURITY.md](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md#what-each-mode-allows) lists what each mode allows, and the settings that [limit folders, calendars, reminder lists and Notes accounts](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md#what-the-allowlists-limit).

Running from a clone instead? Use `/path/to/Apple-MCPs/Apple-Tools-MCP/start.sh` as the command with empty `args`.

</details>

<details>
<summary>Claude Code example</summary>

```bash
claude mcp add --transport stdio --scope user apple-tools -- uvx apple-tools-mcp
```

`--scope user` makes the server available in every project. To share it with one repository through its `.mcp.json` instead, use `--scope project`.

</details>

## What It Exposes

- Health and overview tools across all apps
- Cross-app prompts
- Delegated tools from Mail, Calendar, Reminders, Messages, Contacts, Notes, Shortcuts, Files, System, and Maps
- Suggestions and permission guides
- Files, System, and Maps resources and prompts
- Unified wrappers for system context, Finder reveal, file open, and file tagging
- Preference tools: get, detect, and update defaults and contact preferences
- Communication tools: prepare, send, preview
- Workflow tools: archive, create reminders and notes with defaults, preview those defaulted writes, capture follow-ups, preview follow-up capture, and summarize event collaboration
- Maps wrappers that return an error when the Maps helper is unavailable, duplicate-contact detection, digest-folder helpers, and Shortcut routing
- Audit tools: list recent actions and undo. Undo covers reminders and notes created with defaults, and returns `UNDO_NOT_SUPPORTED` for an archived message
- Briefing tools: daily, weekly, and communications triage
- Prompt fallback: `apple_list_prompts` and `apple_get_prompt`
- Mail thread tools: get, reply, archive
- Contacts mutation: create, update, delete with labeled methods
- Calendar and Messages permission diagnostics
- Contacts names on Messages: participants and senders carry `display_name` / `contact_id` when Contacts access is already granted, and every Messages response says why names are missing in `contact_names_status` (`ok`, `permission_denied`, `unavailable`). Only exact owners are named; a number in a different area code never borrows a contact's name.
- Launch and recovery: `apple_health`, `apple_permission_guide`, `apple_recheck_permissions`

## Assistant Defaults

Apple-Tools-MCP can save a state file with defaults for:

- default mail account
- default archive mailbox
- default calendar
- default reminders list
- default notes folder
- preferred communication channel, `messages`, `mail`, or `auto`
- preferred message target type, `phone`, `email`, or `auto`
- per-contact preferred channel and target overrides for specific people

`apple_detect_defaults()` returns saved preferences with `probe_status: "not_probed"` and does not write the state file. To discover and persist missing targets, call `apple_detect_defaults(probe_apps=true)` after the user requests that discovery. This explicit probe may open Mail or Notes and request macOS permissions. The tool advertises that it can write preferences. Use `apple_get_preferences` to inspect defaults and `apple_update_preferences` to set them directly.

`apple_health`, `apple_recheck_permissions`, `apple_overview`, and `apple://overview` do not send Apple Events to apps or request new permissions. Overview keeps its resource keys but returns `ok: false` and `status: "not_probed"` for permission-sensitive app data. Read the named domain resource or tool when the user requests that data. Recent-file scans are also deferred because protected folders can require permission. Shortcuts library enumeration is also deferred. Its explicit `shortcuts://all` resource can run several CLI commands with a default 300-second timeout per command. Maps availability metadata remains included. Explicit app operations retain their permission checks and may launch the requested app.

When a reminder or note operation needs a missing destination, it discovers defaults only for that domain.

By default the state file is stored at `~/.apple-tools-mcp/preferences.json`. Override it with `APPLE_AGENT_MCP_STATE_FILE`.

Apple-Tools-MCP records action identifiers and limited metadata in `~/.apple-tools-mcp/actions.json` for history and undo. It checks current permissions before showing past actions.

Archive, reminder, note, and Mail follow-up previews leave saved preferences and action history unchanged, including when defaults must be discovered or a destination cannot be resolved. An explicit reminder-list or notes-folder ID uses its saved label only when it matches the default; other IDs appear directly in the preview.

Archive discovery stays within the selected account. An explicit account override does not reuse another account's saved archive mailbox or replace saved defaults. If that account has no discoverable archive, pass its mailbox explicitly.

## How to Work With It

- Resolve people through Contacts first, then decide between Messages or Mail based on saved defaults.
- Set per-contact preferences for people who always prefer a specific channel.
- Preview risky actions and defaulted create flows when the client wants confirmation.
- Use Mail thread helpers when the user refers to a conversation, not a single message.
- Set defaults early (archive mailbox, calendar, reminders list, notes folder) so the assistant doesn't keep asking.
- Keep contact info current so communication routing works reliably.
- Use Files before Mail, Messages, Notes, or Shortcuts when the request involves local documents.
- Check System context before interruptive actions, especially when the frontmost app, clipboard, or battery state matters.
- Do not guess the current Focus mode. The server can't read it.
- Use `apple_update_system_setting` for macOS preference changes and `apple_control_frontmost_app` only when a native app-domain tool cannot complete the task.
- Prefer explicit System settings tools over generic GUI automation when the request is really a macOS preference change.
- App launch (`apple_open_application`, `system_open_application`) and GUI tools (`apple_control_frontmost_app`, `system_gui_*`) require `APPLE_SYSTEM_MCP_SAFETY_MODE=full_access`, an explicit target listed in `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS`, per-action MCP form confirmation, and Accessibility access for GUI tools (see [GUI input](#gui-input)).
- Use native Maps MCP tools for maps search and directions. Do not substitute shell, web, or external map providers when validating supported Maps behavior.
- Use Shortcuts as the explicit bridge when native domain support is missing, rather than ad hoc shell or GUI work.
- Use the dedicated digest folder helpers before saving daily or weekly briefings into Notes.
- Use Maps when routing or travel time affects scheduling or communication.
- Use `apple_list_recent_actions` and `apple_undo_action` for reversible operations. To undo an archive, move the message back with `mail_move_message`.
- When Mail must use a specific sender identity, pass the exact sender email in `from_account`, not just an account nickname.

## macOS Permissions

- Mail needs Automation access to Mail
- Calendar needs Calendar access. Native Calendar gives each occurrence its own `event_id`. Use that ID unchanged and specify `scope` when editing or deleting a repeating event.
- Reminders needs Reminders access
- Messages needs Automation access to Messages, plus Full Disk Access for history and private attachment staging
- Contacts needs Contacts access. Set `APPLE_CONTACTS_MCP_NOTES=1` to [use Contacts.app for notes](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleContacts-MCP/README.md#contact-notes). Communication tools skip note reads.
- Contacts names on Messages responses need an explicit Contacts tool to run first (it builds the Contacts helper and asks for access); Messages reads never build the helper or ask for access, they report `contact_names_status` instead
- Notes needs Automation access to Notes
- Shortcuts usually works without a separate privacy prompt; it reads input files and writes run output only inside `APPLE_FILES_MCP_ALLOWED_ROOTS` unless `APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS` is set
- Messages attachments are disabled by default until `APPLE_MESSAGES_MCP_ALLOWED_ROOTS` is set
- `messages_mark_conversation_read` needs macOS 27 and a [Mark as Read Shortcut](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleMessages-MCP/README.md#mark-conversations-as-read)
- Files access is limited to `APPLE_FILES_MCP_ALLOWED_ROOTS`. Editing a UTF-8 file with `files_replace_text` requires `APPLE_FILES_MCP_SAFETY_MODE=full_access`.
- System actions may trigger System Events, Accessibility, or automation prompts depending on the host app
- `apple_get_focus_status` and `system_get_focus_status` always return `focus_supported: false`, because the server has no reliable way to read the current Focus
- Notification Center history is not claimed where macOS does not expose it cleanly
- Maps does not need a privacy prompt, but search and directions require the local Swift helper to compile

## Launch Checklist

- Add `uvx apple-tools-mcp` (or a clone's `Apple-Tools-MCP/start.sh` / installed `.venv/bin/apple-tools-mcp` entrypoint) to your MCP client
- Reload or reconnect the client so the Apple-Tools-MCP tool surface is loaded into context
- Call `apple_health` first to verify every domain
- If a domain is blocked, call `apple_permission_guide`
- After changing macOS permissions, call `apple_recheck_permissions`

## Transports and Protocol Verification

`stdio` is the default and recommended transport. Set `APPLE_AGENT_MCP_TRANSPORT=streamable-http` (with optional `APPLE_AGENT_MCP_HOST` and `APPLE_AGENT_MCP_PORT`) to serve Streamable HTTP instead.

See [how to require a token over HTTP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http).

### Official MCP conformance

Run the suite with the commands in the [repository README](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#develop). They set a bearer token, because the server answers 401 to any HTTP request without one.

`APPLE_AGENT_MCP_CONFORMANCE_MODE=1` adds an opt-in MCP conformance surface covering content types, resources, resource templates, prompts, progress, and completion (fixtures for features removed by spec 2026-07-28 are intentionally absent). It is intended for CI and protocol testing, not normal assistant use.

## Launch Docs

- [Code Mode](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/code-mode.md)
- [Demo Script](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/launch/demo-script.md)
- [Checklist Template Prompt](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/launch/prompts/checklist-template.md)

### Inspector CLI smoke check

From this server directory:

```bash
npx -y @modelcontextprotocol/inspector --cli bash ./start.sh --method tools/list
npx -y @modelcontextprotocol/inspector --cli bash ./start.sh --method prompts/list
npx -y @modelcontextprotocol/inspector --cli bash ./start.sh --method resources/list
```

For the full repo-wide smoke pass, run:

```bash
cd /path/to/Apple-MCPs
bash scripts/inspector_smoke.sh
```

## Agent Routing Prompt

```xml
<apple_tools>
`tools/list` returns the full tool surface. If context is constrained, use `search_tools` first, then `get_tool_info` only for the tools you plan to call.

<routing>
  <imessage trigger="text, message, msg, iMessage">
    Resolve recipient via Contacts first. Confirm if multiple matches.
    Omit service_name to send as iMessage. Pass SMS or RCS only when the user asks for it.
  </imessage>

  <contacts trigger="lookup, phone number, email, contact">
    Run before any iMessage or Mail action.
  </contacts>

  <mail trigger="email, mail, inbox, draft, reply">
    Search requires a query string (sender, subject, or "*" as wildcard). No list-all endpoint.
    If text vs. email is ambiguous, ask once.
  </mail>

  <calendar trigger="calendar, event, schedule, appointment, meeting, block time">
    Confirm date, time, duration, and title before writing.
  </calendar>

  <reminders trigger="remind me, task, to-do, don't forget">
    Reminders are organized into lists. Identify available lists on first use and set a default.
    due_date requires timezone offset: yyyy-MM-ddTHH:mm:ss-HH:00
  </reminders>

  <notes trigger="note, jot down, write this down, save this">
    Multiple accounts may have a "Notes" folder. Identify them on first use and set a default.
    Use for reference only. Time-sensitive items go to Reminders or Calendar.
  </notes>

  <shortcuts trigger="shortcut, automation, run shortcut">
    List available shortcuts before running if request is vague.
  </shortcuts>

  <files trigger="file, folder, attachment, document, download, desktop">
    Use Files before Mail, Messages, Notes, or Shortcuts when the request references local paths or attachments.
    Confirm the exact path before mutation or send actions.
  </files>

  <system trigger="clipboard, frontmost app, battery, notification, open app">
    Use System when local desktop context affects the next action.
    Keep writes scoped unless the user clearly asked for a notification, clipboard update, or app launch.
  </system>

  <maps trigger="map, directions, route, commute, eta, address, place">
    Use Maps when place lookup or travel time affects scheduling or communication.
    Confirm origin, destination, and transport mode for time-sensitive plans.
  </maps>
</routing>

<disambiguation>
  1. Has due date/time -> Reminders
  2. Reference material, no action -> Notes
  3. Involves another person -> iMessage or Mail (Contacts first)
  4. Text vs. email unclear -> ask once
</disambiguation>

<known_gotchas>
  - service_name SMS or RCS needs Text Message Forwarding for this Mac. Without it the call returns SERVICE_UNAVAILABLE and sends nothing.
  - Bare timestamps without timezone offset fail on Reminders.
  - Mail has no "list recent" endpoint. Always pass a search query.
  - Use `search_tools` plus `get_tool_info` to inspect tools without loading every schema into context.
  - Multiple Notes folders exist across accounts. Pick one default.
  - Files access is limited to APPLE_FILES_MCP_ALLOWED_ROOTS.
  - Some System actions depend on host app automation approval.
  - App launch and GUI tools require APPLE_SYSTEM_MCP_SAFETY_MODE=full_access, an allow-listed target in APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS, and per-action confirmation. Terminals, script editors, launchers, password managers, and authorization dialogs are always refused.
  - Maps search and directions depend on the local Swift helper and Xcode command line tools.
</known_gotchas>
</apple_tools>
```

## Related Servers

- [Apple Files MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleFiles-MCP/README.md)
- [Apple System MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleSystem-MCP/README.md)
- [Apple Maps MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleMaps-MCP/README.md)
- [Apple Mail MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleMail-MCP/README.md)
- [Apple Calendar](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Calendar-MCP/README.md)
- [Apple Reminders MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleReminders-MCP/README.md)
- [Apple Messages MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleMessages-MCP/README.md)
- [Apple Contacts MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleContacts-MCP/README.md)
- [Apple Notes MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleNotes-MCP/README.md)
- [Apple Shortcuts MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleShortcuts-MCP/README.md)

## GUI input

`apple_open_application`, `system_open_application`, `apple_control_frontmost_app`, and all delegated `system_gui_*` tools are blocked in `safe_readonly` and `safe_manage`. They require `APPLE_SYSTEM_MCP_SAFETY_MODE=full_access`, an operator allowlist in `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS`, and per-action user confirmation through MCP form elicitation. `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS` is empty by default, so app launch and GUI actions stay off until configured.

- Format: comma-separated bundle ids, for example `com.apple.TextEdit,com.apple.Safari`. To find an app's bundle id, run `osascript -e 'id of app "TextEdit"'`.
- Where to set it: add `"APPLE_SYSTEM_MCP_SAFETY_MODE": "full_access"` and `"APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS": "com.apple.TextEdit,com.apple.Safari"` to the `env` block of this server in your MCP client config. In Claude Desktop, open Settings > Extensions, configure Apple Tools, set "System safety mode" to `full_access`, and fill in "Apps that accept GUI input". Restart the client afterwards.
- Every app launch and GUI call (`open_application`, `list_menu_bar_items`, `click_menu_path`, `press_keys`, `type_text`, `click_button`, `choose_popup_value`) requires `application` or `bundle_id`. Actions never target the frontmost app implicitly.
- App launch confirmation shows the exact path. If the path or bundle ID changes, the server stops. See [Application lookup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/AppleSystem-MCP/README.md#application-lookup) for supported install folders and the Swift helper.
- Clients without MCP form elicitation fail closed with `CONFIRMATION_UNAVAILABLE`, and declined or mutated confirmations fail closed before any action runs.
- Terminals, script editors, automation apps, launchers, password managers, and authorization dialogs (Terminal, iTerm2, Ghostty, Warp, Script Editor, Automator, Shortcuts, Xcode, VS Code, Cursor, JetBrains IDEs, Raycast, Alfred, Spotlight, Passwords, Keychain Access, 1Password, Bitwarden, SecurityAgent, System Settings, and similar) are always refused, even in `full_access` and even if allow-listed.

## Mail attachments

Set `APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT` to a dedicated directory before
attaching local files to a draft or outgoing message. Attachments are disabled
when this variable is unset. The same directory restriction applies to the
standalone Mail server and the unified Apple Tools server.

Select a calendar by its displayed name and source in `calendar_list_calendars`, then pass its returned `calendar_id` unchanged. Re-list calendars after changing Calendar permissions and restarting the MCP server. For full alarm edits, list events with a native calendar ID and use the returned native event ID; existing `applescript::` IDs continue to use automation. See [Selecting calendar and event identifiers](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Calendar-MCP/README.md#selecting-calendar-and-event-identifiers).

Calendar alarm edits follow the standalone server contract: full editing and combined explicit-alarm/field updates require native EventKit. In the automation fallback, omit alarms for ordinary field edits. Alarm-only initial alerts and empty-list no-ops require every alert collection to be readable and empty. Failed insertion or an interrupted mutation can have an unknown outcome; inspect the event before retrying. See [Calendar alarm support](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Calendar-MCP/README.md).
