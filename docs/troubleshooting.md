# Troubleshooting

## Run doctor first

Start with `uvx apple-tools-mcp doctor`. It checks macOS, uv, Command Line Tools, helper builds, permissions for the app you ran it from, and client configs without changing anything, and its output is safe to paste into a bug report.

Inside an AI app, call `apple_health` (or `<app>_health`), `apple_permission_guide` (`<app>_permission_guide`), and `apple_recheck_permissions` after granting access. Standalone Mail, Calendar, Reminders, Messages, Contacts, and Notes also provide `<app>_recheck_permissions`. Shortcuts uses `shortcuts_refresh_state`, while Files, System, and Maps recheck through their health tool. `apple_overview` never opens apps, and `apple_detect_defaults` opens apps only when called with `probe_apps=true`, so `not_probed` means nothing has been read yet.

To upgrade, restart your AI app. `uvx` picks up a new release by itself within about ten minutes, unless the config pins a version. Check the `version` field in health output to confirm what is running.

## Automation permission prompts

Mail, Notes, Messages, the Calendar fallback, contact notes, optional Photos and Music tools, and some System actions need Automation access. macOS grants it to the host app running the server (such as Terminal, Claude Desktop, or an editor), so running from a second host app asks again. If you dismissed or denied a prompt, open System Settings > Privacy & Security > Automation, find the host app, and turn on the target app. You can force all Automation prompts to reappear with `tccutil reset AppleEvents`, which resets Automation consent for every app on the Mac.

## Calendar, Reminders and Contacts: who macOS asks about

Five servers build small Swift helpers on first use (Calendar, Reminders, Contacts, Maps, and System), which requires Xcode Command Line Tools (`xcode-select --install`). Calendar, Reminders, and Contacts cache signed bundles in `~/.apple-mcps/build` (or `APPLE_<DOMAIN>_MCP_HELPER_BUILD_DIR`), named Apple Calendar MCP Helper, Apple Reminders MCP Helper, and Apple Contacts MCP Helper.

If the host app already has permission, the helper uses it. Otherwise the helper asks macOS under its own name, which lets hosts without their own usage descriptions (such as Claude Desktop) get access. Choose Allow in the prompt (it can open behind other windows), or turn on the named helper under System Settings > Privacy & Security > Calendars, Reminders, or Contacts. If a helper is missing from System Settings, reset its entry and call any tool again:

```bash
tccutil reset Calendar io.github.jonathanrreed.apple-mcps.calendar-pim-bridge
tccutil reset Reminders io.github.jonathanrreed.apple-mcps.reminders-pim-bridge
tccutil reset AddressBook io.github.jonathanrreed.apple-mcps.contacts-bridge
```

Helpers are ad-hoc signed, so an update that changes a helper's Swift source rebuilds it and may prompt once more.

## Calendar: "Add Only" access behaves differently

Under Add Only access in System Settings > Privacy & Security > Calendars, the native EventKit helper cannot read events, so the server falls back to AppleScript. Listing, reading, creating, and editing or deleting non-repeating events still work, with calendar names and AppleScript UIDs as short-lived IDs. Changing or deleting a repeating event or passing `recurrence` on create returns `UNSUPPORTED_OPERATION`, and changing alerts returns `ALARM_EDIT_REQUIRES_NATIVE`. Grant Full Access, restart your client, and list calendars and events again for native IDs.

## Notes: timeouts and creating notes

Notes can stall while syncing with iCloud. Every AppleScript call is capped by `APPLE_NOTES_MCP_SCRIPT_TIMEOUT_SECONDS` (default `60`; values below `5` are ignored and use the default). If `notes_create_note` returns `NOTE_CREATE_STATUS_UNKNOWN`, Notes may still have saved the note, so list the target folder before creating it again.

## Mail: timeouts and sends

Every Mail AppleScript call is capped by `APPLE_MAIL_MCP_SCRIPT_TIMEOUT_SECONDS` (default `120`; values below `5` are ignored and use the default). Stopping a timed-out script does not cancel a send Mail already started. If `mail_send_message`, or a sending reply or forward, returns `SEND_STATUS_UNKNOWN`, list the newest mail in Sent (usually `Sent Messages`, often `Sent Items` on Exchange; `mail_list_mailboxes` shows the real name) with query `*` before retrying, since the message may still be waiting to go out.

`DRAFT_CREATE_FAILED` with `DRAFT_SAVE_UNCONFIRMED` in the message means Mail did not confirm saving a hidden draft, so check Drafts before composing again. If a new draft, reply draft, or forward draft times out (`DRAFT_CREATE_FAILED`, `REPLY_FAILED`, `FORWARD_FAILED`, or `THREAD_REPLY_FAILED`), call `mail_list_mailboxes`, quit and reopen Mail if it stalls, and check Drafts before retrying. Moved messages receive new IDs, so search again after moving mail.

### Replying to a message in Drafts with drafts hidden

With `APPLE_MAIL_MCP_VISIBLE_DRAFTS=false`, replying to a message inside Drafts hung Mail before 1.1.10 ([#110](https://github.com/JonathanRReed/Apple-MCPs/issues/110)). Below `full_access` with drafts hidden, the server refuses any reply or forward draft whose message ID names a recognized Drafts mailbox (`Drafts`, `Draft`, and common localized names) with `DRAFT_SOURCE_UNSUPPORTED` before calling Mail. Other mailbox names, or drafts fetched through `[Gmail]/All Mail`, are unrecognized and are not refused. If an account's Drafts mailbox has another name, keep `APPLE_MAIL_MCP_VISIBLE_DRAFTS=true` when replying to a message that is itself a draft. Reply to the received message instead, or compose a new draft with `mail_compose_draft`. To test the refusal safely on your Mac (sends nothing and leaves one test draft to delete), run:

```bash
uvx --from 'apple-mcp-mail>=1.1.10' python -m apple_mail_mcp.check_drafts_reply
```

## Common error codes

Mail tools return one `error_code` per tool (`MAILBOX_LIST_FAILED`, `MESSAGE_SEARCH_FAILED`, `MESSAGE_LOOKUP_FAILED`, `DRAFT_CREATE_FAILED`, `MARK_FAILED`, `MOVE_FAILED`, `DELETE_FAILED`, `THREAD_LOOKUP_FAILED`, `THREAD_ARCHIVE_FAILED`, `ATTACHMENT_SAVE_FAILED`, `SEND_FAILED`, `REPLY_FAILED`, `FORWARD_FAILED`, or `THREAD_REPLY_FAILED`) and place details such as `MAILBOX_NOT_FOUND`, `MAILBOX_AMBIGUOUS`, or timeout text inside `message`.

| Code | Meaning | What to do |
| --- | --- | --- |
| `PERMISSION_DENIED` (or a Mail `*_FAILED` code with `-1743` in `message`) | macOS blocked automation or data access | Call `apple_permission_guide` (or `<app>_permission_guide`), grant access, then recheck (`<app>_recheck_permissions`, `shortcuts_refresh_state`, or the health tool) |
| `UNKNOWN_ARGUMENT` | A made-up or misspelled argument, nothing ran | Use the valid argument names listed in the message |
| `APPLESCRIPT_TIMEOUT` (or a Mail `*_FAILED` code saying the script timed out) | Target app stalled past the deadline | Verify app state before retrying a write |
| `HELPER_TIMEOUT` | Native helper passed its deadline (90s for Calendar and Reminders) | Answer any open macOS prompt and verify state before retrying a write |
| `MAILBOX_NOT_FOUND` (in `message` of Mail `*_FAILED` codes such as `MESSAGE_SEARCH_FAILED` or `MOVE_FAILED`) | No mailbox by that name | Call `mail_list_mailboxes` |
| `AMBIGUOUS_LIST` | Two reminder lists share the name | Pass `list_id` |
| `INVALID_SENDER` | A person's name was passed as sender | Pass a phone number or address |
| `NOT_TEXT` | Target is a PDF or other binary file | Open it in its app |
| `NOTE_BODY_UNREADABLE` | Notes returned no text, nothing changed | Try again |
| `NOTE_CREATE_STATUS_UNKNOWN` | Note creation timed out without confirmation | List the target folder before creating again |
| `SEND_STATUS_UNKNOWN` (Mail) | Mail send, reply, or forward timed out and may go out | List newest mail in Sent (usually `Sent Messages`, often `Sent Items` on Exchange; `mail_list_mailboxes` shows the real name) with query `*` before retrying |
| `NO_RECIPIENTS` | Mail send had no To, Cc, or Bcc address, nothing sent | Add a recipient and retry |
| `SEND_NOT_CONFIRMED` | Mail returned false on send and may still send it | Check Sent and Outbox before retrying |
| `DRAFT_SOURCE_UNSUPPORTED` | Hidden reply or forward draft targeted a Drafts message, nothing sent | Reply to the received message or use `mail_compose_draft` |
| `SEND_STATUS_UNKNOWN` (Messages) | Attachment was not confirmed within 20 seconds, may still go out | Check the conversation before retrying |
| `AUTOMATION_TIMEOUT` (Messages) | Messages automation timed out after 30 seconds; the action may already have happened | Check the conversation before retrying |
| `STAGING_FAILED` | Messages could not stage the file under `~/Library/Messages/Attachments/apple-mcp` | Grant Full Disk Access, check permissions and disk space, then retry |
| `ATTACHMENT_NOT_DELIVERED` | Messages reported the file failed, no text sent | Follow `suggestion` and retry |
| `CONFIRMATION_UNAVAILABLE` | Action needs confirmation and this client cannot show MCP forms, nothing ran | Use a client that shows MCP forms (System always needs it, while for Mail and Messages the user can decide whether to turn confirmation off) |
| `CONFIRMATION_CHANGED` | The action or an attached file changed after approval | Ask again |
| `SHORTCUT_MISSING` | `messages_mark_conversation_read` cannot find its Shortcut | Follow [Mark conversations as read](../AppleMessages-MCP/README.md#mark-conversations-as-read) or set `APPLE_MESSAGES_MCP_MARK_READ_SHORTCUT` |
| `SHORTCUT_TIMEOUT` | Mark-as-read Shortcut exceeded 30 seconds | Allow any Shortcuts prompt, or rebuild it if it asks to pick a conversation |
| `CLI_TIMEOUT` (Shortcuts) | `shortcuts` command timed out; the shortcut may already have run | Check what it changed before retrying |
| `OPEN_REQUIRES_FULL_ACCESS` | `files_open_path` was asked to open an app, script, or launchable file below `full_access` | Use `files_reveal_in_finder`, or let the user decide whether to raise `APPLE_FILES_MCP_SAFETY_MODE` |
| `PATH_ALREADY_EXISTS` | Move target exists, or `files_create_folder` points at a file | Choose another path |
| `PATH_NOT_ALLOWED` | Path is outside allowed folders, or is or contains an allowed root | Follow `suggestion` (act inside the root, or let the user update the allowed folders setting) |
| `UNDO_FAILED` | `apple_undo_action` ran and the app reported no change | Check the item and undo in the app |
| `UNDO_NOT_SUPPORTED` | Action cannot be undone, including `apple_archive_message` | Search the named archive mailbox and move it back with `mail_move_message` |
| `CALENDAR_NOT_FOUND` / `EVENT_NOT_FOUND` | ID did not resolve | List calendars or events again (IDs change under Add Only) |
| `UNSUPPORTED_OPERATION` (Calendar) | Repeating write or `scope` without Full Access, nothing changed | Grant Full Access to Calendars, restart, re-list, and retry with the new `event_id` |
| `RECURRING_EVENT_SCOPE_REQUIRED` | Repeating event write omitted `scope`, nothing changed | Ask the user which occurrences to change, then pass `scope` |
| `ROUTE_NOT_FOUND`, `DIRECTIONS_FAILED` | No route found, or Apple refused | Try another transport mode or a fuller address |
| `OPEN_TIMEOUT` (Maps) | `open` did not return in 15 seconds | Check Maps before retrying |
| `WRITE_BLOCKED` / `SAFETY_RESTRICTION` / `SAFETY_POLICY_BLOCK` | Safety mode blocks the tool | Tell the user the setting named in `suggestion` and let them decide |
| `*_BLOCKED` | Target is outside an allowlist | Use an allowed target or tell the user which allowlist setting blocks it |

If health output contains `safety_mode_warning`, a safety value is blank or mistyped and the server is running read-only. Fix the named setting and restart your client.

## Report a bug

Open an issue with the output of `uvx apple-tools-mcp doctor` (or the health tool) and the exact error payload. Leave out note bodies, event details, and other personal content.
