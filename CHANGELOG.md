# Changelog

All notable changes to this repository will be documented in this file.

The format is based on Keep a Changelog, and this project follows Semantic Versioning.

## [Unreleased]

### Upgrade notes

- The Calendar and Reminders helpers rebuild once, so macOS may ask for access to them again.

### Fixed

- Calendar and Reminders read a date without a time, such as `2026-12-29`, in the Gregorian calendar on every Mac. On a Mac set to the Islamic or Buddhist calendar, the year was taken from that calendar.
- Mail threads include replies and forwards from mail apps in German, Spanish, Chinese, and Arabic, such as `AW:`, `RV:`, `回复`, and `رد:`. This also applies when you archive a thread or reply to its latest message.
- The default Notes folder is found by asking Notes, so a Mac in another language no longer gets the first folder in the list.
- Two Hindi names with the same consonants, such as राम कुमार and मीरा कुमार, are no longer treated as the same person when choosing a recipient.
- Tags in notes and reminders keep every letter. `#Einkäufe` used to read back as `Eink`, and `#工作` not at all.
- Arabic and Hindi Drafts mailbox names are recognized when drafts are hidden.

## [1.4.0] - 2026-12-24

### Upgrade notes

Most people only need to restart their AI app to update. Existing settings keep working, and no tool, argument, default, or safety mode was removed or changed (192 tools became 194).

**Updating**

- Plain `uvx` picks up the new release on its own once PyPI's ten-minute cache expires, so restarting your AI app is enough.
- Pinning a 1.3.0 package such as `apple-tools-mcp@1.3.0` (or a standalone server such as `apple-mcp-mail@1.3.0`) does not freeze its parts, because 1.3.0 packages accept any 1.x sibling (`apple-mcp-common` and the app packages) and can still pick up 1.4.0 parts. From 1.4.0 on, a pin is exact.
- The Maps helper rebuilds once, and it holds no privacy permission. No other Swift helper changed, so macOS should not ask for permissions again.

**Calls that are now refused**

- Misspelled or unknown arguments now return `UNKNOWN_ARGUMENT` and run nothing, where before they were ignored. Extra fields added by n8n and Cursor (`sessionId`, `action`, `chatInput`, `toolCallId`, and `random_string`) are still ignored.
- Below `full_access`, `files_open_path` now also refuses link files (`.webloc`, `.url`), disk images, configuration profiles, screen savers, and Python files.
- `mail_search_messages` returns `MESSAGE_SEARCH_FAILED` (with `MAILBOX_NOT_FOUND` in the message) for an unknown `mailbox`, where it used to return nothing.
- `messages_search_messages` returns `INVALID_SENDER` when given a person's name as `sender`.
- A name that only matches part of a contact's name ("Ann" when the only match is Joanna) no longer picks a recipient. The error names the closest match, and whole words such as a first name alone still work.
- `files_read_text_file` refuses PDFs and other binary files with `NOT_TEXT`.
- Appending to, renaming, or tagging a note stops with `NOTE_BODY_UNREADABLE` when Notes returns no text. Before, the note's text could be overwritten.
- `notes_append_to_note` returns `NOTE_CHANGED` when the note was edited while the text was being added.
- `apple_route_or_run_shortcut` returns `SHORTCUT_AMBIGUOUS` when two shortcuts share the name. Pass the identifier.
- `apple_undo_action` returns `ITEM_CHANGED` when the reminder or note was edited after it was created.
- `apple_capture_follow_up_from_mail` fails, or returns `partial: true`, when an item is not saved. It used to report success.

**A setting that now allows more**

- `APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT` used to allow only attaching files from that folder. With `safe_manage` or `full_access`, agents can now also save received attachments into it. If you set it to a broad folder such as your home folder, pick a dedicated one. Attachments are never saved into hidden folders or `~/Library`, unless you chose a folder inside one of them.

**Results that look different**

- Mail search merges all accounts newest first, so a small `limit` can return different messages than before.
- Mail search adds a `recipient` filter that also matches Bcc.
- Archiving stays in the message's own account when no default is saved, and it no longer saves a guess.
- An archive default saved by an older version still applies. Clear it by calling `apple_update_preferences` with `default_archive_mailbox` and `default_archive_account` set to `""`.
- The weekly briefing leaves out completed reminders.
- Briefings put unread mail first, from every account.
- A message's `chat_id` now matches the format chat listings return. Older numeric IDs still work as input.
- Your own messages no longer name the recipient as `sender`.
- Searching Messages by `sender` returns only what that person sent.
- File `tags` can be `null` when they cannot be read.
- File search stops after 3 seconds if Spotlight found matches, or 8 seconds if not, and lists what it missed in `skipped_roots`. Folders not downloaded from iCloud are skipped and listed there too.
- A recent-files folder that takes 2 to 8 seconds to read may return Spotlight matches with a `timeout` note.
- `charging` is no longer `true` on battery.

**More questions from your AI app**

- Corrected tool hints mean some AI apps may ask before running `apple_open_file_path`, `apple_ensure_digest_folder`, `files_open_path` (now marked destructive), `shortcuts_view_shortcut` (no longer read-only because it opens Shortcuts), `messages_mark_conversation_read`, `calendar_update_event`, `calendar_delete_event`, `mail_move_message`, `mail_archive_thread`, `apple_archive_message`, and `reminders_complete_reminder`.
- Briefings read several apps at once, so first use may trigger several macOS permission prompts in a row.

**For developers**

- Requires MCP Python SDK 2.4.1 or later.
- Each package pins its sibling packages to the exact release version (`==X.Y.Z`), so standalone servers from different versions cannot share one Python environment. `uvx` gives each server its own environment and is not affected.
- Checked-in `generated/` catalogs and Python wrappers are gone. Anyone importing them from a clone should build bindings from live `tools/list` instead.

### Added

- `apple-tools-mcp setup` connects Claude Code, Codex, Claude Desktop, or Cursor, asks how much access to give, and walks through macOS permissions.
- `apple-tools-mcp doctor` checks your Mac and configs without changing anything. It also reports Claude Code entries saved for a single project.
- An optional plugin for Claude Code and Codex with one skill, `apple-setup`, which guides setup and permissions. `setup` still connects the server.
- `calendar_find_free_time` finds open gaps in a time window, optionally within `daily_hours`. It counts every timed event as busy and requires full Calendar access.
- `calendar_list_events` adds a `query` filter with `some_words_only` fallback.
- `mail_save_attachments` saves received attachments into your configured attachment folder without overwriting existing files. It marks saved files as quarantined and stays blocked in `safe_readonly`.
- Mail search adds `sender`, `recipient`, `since`, and `before` filters, `mailbox="*"` to search every mailbox, and `has_more`, `partial`, `not_searched`, and `searched` fields.
- `mail_mark_message` can set or clear flags.
- `messages_search_messages` no longer needs a `query` when you filter by `sender`.
- `mail_get_message` adds `body_offset` for reading long bodies in parts.
- Reminder tools accept reminder lists by name, returning `AMBIGUOUS_LIST` when two share a name (deleting a list still requires its ID).
- `APPLE_AGENT_MCP_TOOL_LIST` lets you shorten `tools/list` to `search` or comma-separated app names (default `all`, never a safety setting).
- `apple_generate_daily_briefing` adds `brief=true` for shorter briefings.
- Briefings and triage add `failed_sources` to list apps that could not be read.
- Notes adds `include_images=false` on `notes_get_note`, and `text_limit` on note lists and searches.
- `files_list_directory` takes `limit` and returns `total`.
- Duplicate contacts adds `limit` and `has_more`.
- Messages chat listings include `last_message_is_from_me`.
- The Mail, Messages, and Apple Tools bundles for Claude Desktop add "Ask before sending or deleting mail" and "Ask before sending messages". Both are off by default so upgrades change nothing, and if Claude Desktop cannot show the form, the action is refused.
- Maps returns distance and travel time for `transit` directions (no transit lines or stops).

### Changed

- Server instructions are much shorter and keep the warning about other people's text up front, even with a shorter tool list. They also tell agents to ask about a calendar event only when its date, time, length, or title is unclear.
- After a timed-out mail send (`SEND_STATUS_UNKNOWN`), the advice tells callers to list the newest mail in Sent with query `*` because it may still be waiting to go out. The user can then decide before sending again.
- The five timings below are the middle of three runs of each version on one busy Mac.
- A daily briefing dropped from 35.7 seconds in 1.3.0 to 3.5 seconds in 1.4.0.
- Recent files fell from 16.2 seconds to 1.2 seconds.
- Starting the server and listing its tools went from 1.16 seconds to 0.67 seconds.
- Listing Messages conversations went from 0.7 seconds to 0.5 seconds.
- Listing the newest mail across accounts is slower (1.0 second, now 3.4). In 1.3.0 the list filled from the first account and stopped, so newer mail in other accounts was missing. 1.4.0 reads every inbox and sorts newest first. Recipient searches still vary in time.
- The tool list text a model reads from the unified server is about 25% smaller than in 1.3.0 (126.8 KB, now 95.6 KB), even with two more tools.
- Servers report titles, descriptions, websites, icons, five-minute tool-list cache hints, and structured output schemas.
- MCP Registry records list the optional Health, Home, Photos, Music, and device inventory settings.
- Ambiguous contacts include organization, plus a phone ending or email when needed.
- `search_tools` handles natural phrasing such as "text someone" and comma-separated queries.
- Python 3.15 is tested and declared.

### Fixed

- Reminders uses your Mac's time zone for dates without an offset, explains invalid priorities, and notes when a full list may hide open reminders.
- Contacts no longer groups unrelated non-Latin names as duplicates, matches exact full names when others share a first name, and matches names in any order and without accents.
- A saved phone number for a contact still matches after Contacts reformats it.
- Messages matches phone numbers however they are written.
- Calendar reports unreadable calendars in `unread_calendars`.
- Files matches accented names with or without accents, reads real Finder tags, and finishes searches in large folders.
- Changing a note in a nested folder no longer reports the parent folder as the account (with an account allow-list, that made a saved change look refused).
- Appending to a note whose title contains `&` or `<` no longer adds the title again.
- Mail preserves backslashes such as `C:\new`, deduplicates messages across Gmail labels (with rare exceptions), and notes in `mail_get_thread` when newer messages or sent replies are left out. Archive previews refuse what archiving would refuse.
- Archiving a thread that stops part way says how many messages moved.
- A contact change, new draft, or shortcut that times out now says it may already have happened.
- Health exports whose main file has a translated name can be read.
- Maps transit requests no longer always fail and report `ROUTE_NOT_FOUND` or `DIRECTIONS_FAILED` in place of raw errors.

### Security

- Opening disk images, configuration profiles, screen savers, Python files, and link files (`.webloc`, `.url`) below `full_access` is now refused.
- Mail and Messages confirmation covers each local attachment's path, size, and contents, rechecking right before sending and returning `CONFIRMATION_CHANGED` if anything changed. This does not apply to forwards, whose confirmation lists only the names of the original message's attachments.
- `system_read_preference_domain` hides values whose keys look like secrets and reports `redacted_count`.
- Mail stops logging subjects, message IDs, and mailbox names, and recognizes disguised Outbox and Trash names (except ones using combining characters).
- Release publishing waits until every release asset is attested.

### Documentation

- Rewrote and shortened [README.md](README.md), [SECURITY.md](SECURITY.md), [docs/troubleshooting.md](docs/troubleshooting.md), [CONTRIBUTING.md](CONTRIBUTING.md), [llms-install.md](llms-install.md), the compatibility and publishing guides, and all package READMEs so each fact lives in one place, turned [docs/code-mode.md](docs/code-mode.md) into a short stub, removed `docs/launch/`, and added [evals/README.md](evals/README.md).
- Troubleshooting now notes that a timed-out `notes_create_note` returns `NOTE_CREATE_STATUS_UNKNOWN`, and the confirmation of refusing hidden replies to messages in Drafts is recorded on a Mac.
- Conformance steps now include the required HTTP bearer token, and the `.env.example` files no longer set `HTTP_AUTH=0`.
- `SECURITY.md`, the Messages README, and bundle settings list marking a conversation as read under `safe_manage` and `APPLE_MESSAGES_MCP_CONFIRM_SENDS`.
- The System and Apple-Tools READMEs note that Focus status is never available (`focus_supported: false`), and `SECURITY.md` documents what action history has stored since 1.2.0.
- The standalone app READMEs list their safety modes and defaults consistently, including `full_access` defaults for Messages, Notes, and Shortcuts.

## [1.3.0] - 2026-12-16

### Upgrade notes

Existing configurations keep their defaults. Home Snapshot ships as source only. Build it on your Mac with a HomeKit-enabled development profile. Health and Fitness use a local Apple Health export and need no companion app.

### Added

- Apple-Tools can search Photos, browse Music, control playback and read Home snapshots. Each integration starts disabled.
- The optional [Home Snapshot helper](Companions/README.md) saves HomeKit readings on your Mac.
- System and Apple-Tools can read this Mac's hardware details and match serial numbers against a local CSV with `system_get_device_info`.
- Apple-Tools can read [Apple Health and Fitness exports](Apple-Tools-MCP/README.md#apple-health-and-fitness), including Apple Watch workouts and Activity rings. Set `APPLE_HEALTH_EXPORT` to enable `apple_get_health_data`.
- Messages and Apple-Tools can mark a conversation as read with `messages_mark_conversation_read` on macOS 27. It runs a [Shortcut you create once](AppleMessages-MCP/README.md#mark-conversations-as-read), then confirms in chat.db. Thanks to José Vera for finding the Shortcuts route.

## [1.2.0] - 2026-12-12

### Upgrade notes

- The default stdio transport needs no changes. Streamable HTTP now requires a [bearer token](README.md#require-a-token-over-http) on every request.
- To open apps or use GUI controls, set `APPLE_SYSTEM_MCP_SAFETY_MODE=full_access`, list permitted bundle IDs in `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS` and confirm each action.
- To send attachments, set `APPLE_MESSAGES_MCP_ALLOWED_ROOTS` to the folders you want to share. Text messages work as before.
- Shortcuts refuses hidden paths, existing output files and paths under `~/Library` outside iCloud Drive or explicitly allowed Library folders. Choose a new output filename if you get `OUTPUT_PATH_EXISTS`.
- Calendar and Reminders rebuild their shared Swift helper on first use. macOS may ask for access again.

### Added

- Native Calendar gives each occurrence of a repeating event its own ID. Older series IDs still work. Updates and deletes require a scope and stop if a supplied date disagrees with the occurrence ID.
- Files and Apple-Tools can replace exact text in UTF-8 files with `files_replace_text`. This requires `full_access` and a file in an allowed folder. Set `replace_all` to change more than one match.
- Set `APPLE_CONTACTS_MCP_NOTES=1` to read and write notes through Contacts.app while keeping other contact fields on the native backend. This requires Automation permission. A failed note read or a partial create returns `note_error`.

### Changed

- System uses NSWorkspace for app lookups. Listing apps no longer needs Automation permission. The first lookup builds a Swift helper with the Xcode Command Line Tools.
- `system_open_application` shows the app path for confirmation and stops if the path or bundle ID changes. It accepts apps only in [supported install folders](AppleSystem-MCP/README.md#application-lookup).
- Calendar limits each listing request to 366 days and 500 events.

### Fixed

- Calendar automation includes events that start at midnight on a page boundary exactly once.
- Shortcuts treats a leading dash in a shortcut name, folder name or output type as part of the value.

### Security

- Notes and Reminders enforce account, folder and list restrictions on resources and changes. Mail checks the sender, recipients and thread before acting.
- Apple-Tools stores less data in action history and checks current permissions before showing it.

## [1.1.11] - 2026-12-09

### Upgrade notes
Most setups keep working unchanged. No default and no safety mode changed. Some calls that used to go through are now refused, and the ones that matter most come first.
- **Files, in the default `safe_manage` mode: `files_open_path` now refuses apps, installers, scripts and other files that run when opened**, with `OPEN_REQUIRES_FULL_ACCESS`. `apple_open_file_path` in Apple-Tools does the same. This is a security fix. Before, an agent could open a downloaded app or script and so run it. The rule goes by the name's ending. It covers bundles such as `.app`, `.pkg`, `.workflow` and `.prefpane`, files such as `.command`, `.jar`, `.scpt`, `.applescript`, `.shortcut`, `.terminal`, `.inetloc` and `.fileloc`, and files you can execute that end in `.sh`, `.zsh`, `.py`, `.rb`, `.js` or another script ending, or have no ending at all. Documents, pictures and folders open as before. `files_reveal_in_finder` still shows the file in Finder. To open it anyway, set `APPLE_FILES_MCP_SAFETY_MODE=full_access` and restart the client.
- **Apple-Tools: an archived message can no longer be undone with `apple_undo_action`.** The call returns `UNDO_NOT_SUPPORTED` and names the mailbox the message went to. Mail gives a message a new id when it moves it, so the old undo looked for the message under an id that no longer existed and never moved it back. Archive records already in your action history are marked the same way. To put a message back, find it in that mailbox with `mail_search_messages` and move it with `mail_move_message`.
- **Mail: a send, reply or forward with no recipients is refused** with `NO_RECIPIENTS`, and nothing is sent. A new code, `SEND_NOT_CONFIRMED`, means Mail returned false for the send. The message may still have gone out, so check Sent and Outbox before you try again. `sent: true` means Mail accepted the message for sending, and it does not confirm delivery. In `full_access`, `mail_reply_latest_in_thread` now refuses with `THREAD_REPLY_FAILED`, and sends nothing, when the newest message with that subject comes from an address that isn't on the message you gave. It also refuses when a message in the thread has no received date.
- Mail: `mail_search_messages` with no `mailbox` searches each account's inbox, as it always did. Only its description was wrong, since it said all mailboxes. A search where every mailbox Mail was asked about fails now returns Mail's error where it used to return no results. `mail_get_message` gains `body_unavailable`, which is `true` when Mail could not read the body.
- Mail: `mail_get_thread` and `mail_archive_thread` now order a thread by received time and take the oldest `limit` messages. 1.1.10 ordered by the text of the date, so with a `limit` smaller than the thread it picked messages in no time order. A saved call with a small `limit` can now return or archive different messages of the same thread.
- Notes: a delete that fails now returns the error. It used to return `deleted: false` for any failure, and now does that only when the note is already gone. With `APPLE_NOTES_MCP_ALLOWED_FOLDERS` set, a call on a note or folder whose folder name can't be read is refused with `FOLDER_BLOCKED`. Listing and searching without a folder still work and only return notes from allowed folders.
- Calendar and Reminders: a call to the Swift helper now stops after 90 seconds with `HELPER_TIMEOUT`. It used to wait with no limit. If the call was a change, the result says the outcome is unknown, so list or fetch the item before you retry.
- Calendar without native access: creating a repeating event now returns `UNSUPPORTED_OPERATION`, where it used to create a single event and drop the repeat. Grant full Calendar access, list calendars again and retry with the calendar ID from that list. A search across every calendar now returns the error when no calendar could be read, where it used to return no events, and it reports an Automation denial where it used to skip that calendar.
- Files: `files_create_folder` now creates missing parent folders inside the allowed folders. It used to return `PARENT_NOT_FOUND`. A file already at that path returns `PATH_ALREADY_EXISTS`. `files_recent_files` gains `skipped_roots`, which lists each allowed folder it skipped after a timeout or an error.
- Messages: `messages_list_conversations` with `unread_only` now fills the page with unread conversations. `%` and `_` in `messages_search_messages` now match those characters only.
- Confirmation before Mail and Messages sends and deletes, and a bearer token for Streamable HTTP, are new and stay off unless you turn them on. Both are described under Added.
- Server instructions: in the unified, Messages and System servers, the warning that email, message and other app content can be written by someone else now comes right after the first sentence. The sentences are the same as in 1.1.10, in a new order.
- No Swift helper changed. Calendar, Reminders and Contacts build their helpers at the same paths as 1.1.10, so macOS won't ask you to grant access again. The last release that asked was 1.1.4. Maps builds its helper once more at a new path on first use. That needs the Xcode Command Line Tools, as the first build did, and the Maps helper asks for no privacy permission.
- Helper build folders: a build folder you own is made private to your account in place. A build folder owned by another account, or a cached helper that another account can change, is now refused with `HELPER_CACHE_UNAVAILABLE` or `HELPER_CACHE_INSTALL_FAILED`. If several accounts on one Mac share a folder, give each account its own with the server's `*_HELPER_BUILD_DIR` setting, such as `APPLE_CALENDAR_MCP_HELPER_BUILD_DIR`.
- From this release on, every GitHub release file is attested by the release workflow. [Post-release verification](docs/publishing.md#post-release-verification) has the `gh attestation verify` command.

### Security
- Files: in `safe_manage`, `files_open_path` refuses a file that runs when opened, as described above. The check reads the resolved path, so a symbolic link to an app is refused too. It does not resolve Finder aliases.
- Files: `files_recent_files` and `files_list_recent_locations` now check that every result is inside the allowed folders before reading its size, date or type. A file name with a line break in it could make them report those details for a file outside the folders. The contents of files were never exposed. Names that start or end with a space or a quote now come back whole.
- Mail: in `full_access`, `mail_reply_latest_in_thread` matches a thread by subject, so anyone who knew the subject could mail in a newer message and receive the reply. It now refuses when the newest message is from an address that isn't the sender, a To or a Cc of the message you gave. The check reads the From address and not Reply-To.
- Swift helpers: the build folder is created private to your account, an existing one you own is made private, and a folder or cached helper owned by another account, or that another account can change, is refused. Maps now builds through the same code and installs its helper in one step.
- Release files: each GitHub release file is attested by the release workflow, Python build dependencies are pinned by hash, and the bundle packer's npm dependencies by a committed lockfile. See [post-release verification](docs/publishing.md#post-release-verification).

### Fixed
- Mail: `mail_reply_latest_in_thread` could reply to an older message. It compared Mail's displayed dates as text and looked only at the first page of the thread. It now orders the thread by received time and looks at every message with the same subject in the anchor's mailbox. `limit` is still accepted and no longer changes which message gets the reply. `mail_get_thread` lists messages oldest first, with undated ones last.
- Mail: a message with no recipients could be reported as sent. A failed query on every searched mailbox and a body Mail couldn't read both looked like empty results. See the upgrade notes for the new codes and field.
- Notes: a failed delete reported `deleted: false`, the same as a note that was already gone, so a denied permission looked like a missing note.
- Calendar and Reminders: a stuck helper could hold a call forever. On a timeout the helper now gets a stop signal and five seconds before it is killed, so a helper that relaunched itself stops too and can't finish a change after the timeout was reported.
- Calendar: a time without a UTC offset used the offset in effect today, so a summer event created in winter could land an hour off. It now uses your Mac's offset on the date you entered. Creating a repeating event through Calendar automation reported success after saving one event; it is now refused.
- Files: `files_recent_files` could lose a whole allowed folder when one item in it couldn't be read, and could return fewer results than `limit` because duplicates were removed after the limit. It now skips the unreadable item and removes duplicates first. `files_search_files` with a `limit` of 0 or less returned one match; it now returns none, like `files_recent_files`.
- Messages: `unread_only` dropped read conversations after taking a page, so a page could come back short or empty while unread conversations were further down. Search treated `%` and `_` as wildcards.
- Messages: `messages_health` could report history access for a database with no message table. It now reads one row from that table, and a read error becomes `PERMISSION_DENIED` or `DB_OPEN_FAILED`.
- Contacts, with `APPLE_CONTACTS_MCP_BACKEND=applescript`: a name with a quote or control character was saved and then reported as an error, because the reply was invalid JSON. Names and IDs are now escaped in every reply.
- Apple Event errors are now read by their number, so a denial in a Mac set to another language is recognised. A denial names the switch to turn on, under System Settings > Privacy & Security > Automation, for the app running the server. A timeout says the action may still finish and where to check before you retry. This covers Mail, Notes, Contacts through AppleScript, Calendar automation, Messages and System. A Messages attachment send that times out keeps its staged copy.
- Apple-Tools: `apple_send_message_interactive` and `apple_create_event_interactive` failed with a protocol error when a detail was missing and the client couldn't show a form. They now return `MISSING_INPUT`. A client that can show forms is asked through a form on both MCP 2026-07-28 and older versions. The generated Calendar create and list examples now use a one-hour window.
- Apple-Tools: a `limit` or `offset` such as `"many"` on `mail_search_messages`, `mail_get_thread`, `mail_reply_latest_in_thread`, `mail_archive_thread` and `messages_get_conversation` returned a bare tool error. It now returns `INVALID_INPUT`, as the standalone servers do.
- Swift helpers: a missing Swift compiler now says to run `xcode-select --install`, and the Maps helper gets five minutes to build where it had 20 seconds.

### Added
- Mail and Messages: confirmation before sending or deleting, off by default. Set `APPLE_MAIL_MCP_CONFIRM_ACTIONS=1` to be asked before a send, a reply or forward that would send, a delete, and a move into Trash or Outbox (`Trash`, `Bin`, `Deleted Messages`, `Deleted Items` or `Outbox`, in English only). Set `APPLE_MESSAGES_MCP_CONFIRM_SENDS=1` to be asked before a message, reply or file is sent. Drafts save without a question. A client that can't show forms gets `CONFIRMATION_UNAVAILABLE`, and a "no" returns `CONFIRMATION_DECLINED`. Apple-Tools uses the same settings.
- Every server: a bearer token for Streamable HTTP, off by default. Set `APPLE_<DOMAIN>_MCP_HTTP_AUTH=1`, such as `APPLE_MAIL_MCP_HTTP_AUTH=1`, and the server makes a token on first start in `~/.apple-mcps/http/APPLE_<DOMAIN>_MCP.token` and answers 401 to a request without it. Set `APPLE_<DOMAIN>_MCP_HTTP_TOKEN` to supply your own. stdio ignores both. See [how to require a token over HTTP](README.md#require-a-token-over-http).

### Changed
- Messages, System and Apple-Tools: the untrusted-content warning moved to the start of the server instructions, where clients that read only the first 512 characters will see it.
- Maintainer changes with no effect on installed servers: tests that gave no signal, comments that restated the code and code nothing called were removed; ty is 1.0.0; the GitHub Actions, maintainer tools and lockfile were refreshed; the bundle packer runs on a `tmp` and a `zod` past their advisories; and CI runs every script test and builds as the release does.

### Documentation
- `SECURITY.md` has a section on signatures and how this project stands against quantum attacks, and its stale lines were fixed.
- Troubleshooting lists `NO_RECIPIENTS`, `SEND_NOT_CONFIRMED`, `OPEN_REQUIRES_FULL_ACCESS` and `PATH_ALREADY_EXISTS`, says `HELPER_TIMEOUT` now covers Calendar and Reminders, and says why archive can't be undone.
- `docs/launch/compatibility.md`, `docs/launch/failure-modes.md` and `docs/launch/golden-workflows.md` were removed. The contributor guide was shortened to the commands CI runs and its rules, and five design specs for shipped work were deleted.

## [1.1.10] - 2026-12-03

### Upgrade notes
Most setups keep working unchanged. No setting or default changed.
- **Mail, with `APPLE_MAIL_MCP_VISIBLE_DRAFTS=false` and a safety mode below `full_access`: a reply or forward to a message that is itself in the Drafts mailbox is now refused** with `DRAFT_SOURCE_UNSUPPORTED`. That reply hung Mail on 1.1.7, and 1.1.8 and 1.1.9 use the same Mail scripts. The forward was not seen to hang and is refused as a precaution. A folder of your own named `Draft` or `Drafts` counts as Drafts here. Reply to the received message instead, or write the text as a new draft with `mail_compose_draft`. Replies and forwards to messages in every other mailbox, replies that are sent, and drafts whose window stays open are unchanged.

### Fixed
- Mail: with drafts hidden, `mail_reply_message` on a message in the Drafts mailbox is now refused instead of hanging Mail. On 1.1.7, on macOS 27.0.1 and 27.2.1, the call never returned and Mail had to be force quit. Which Mail call blocks is still not known, so this is a refusal and not a repair: the server now returns `DRAFT_SOURCE_UNSUPPORTED` before anything is sent to Mail, for `mail_reply_message`, `mail_reply_latest_in_thread` and `mail_forward_message`, and for the same tools in Apple-Tools-MCP. The Drafts mailbox is recognised by its name alone: `Drafts`, `Draft` or one of 13 names providers use in other languages (the troubleshooting guide lists them), on its own or under `[Gmail]/`, `[Google Mail]/`, `INBOX/` or `INBOX.`, in any letter case. One with another name behaves as before, and so does a draft reached through another mailbox such as Gmail's All Mail. **This was not run against real Mail.** It is tested with Mail replaced by a stand-in, and #110 stays open until someone confirms it on a Mac. (#110, reported by @MVMcris)
- Mail: a reply or forward saved as a draft that times out now says what to do. The error keeps its code (`REPLY_FAILED`, `FORWARD_FAILED` or `THREAD_REPLY_FAILED`) and gains a `suggestion`: do not retry yet, check that Mail still answers, quit and reopen it if not, and look in Drafts first. It used to mention only a permission prompt.

### Added
- Mail: `python -m apple_mail_mcp.check_drafts_reply`, a check a person runs against real Mail to confirm the refusal above. It creates one hidden draft with no recipients, sends nothing, and never tries the reply unless it has confirmed that this version refuses it. It exits with 0 for `PASS`, 1 for `FAIL` and 2 when it could not tell. The troubleshooting guide has the command and the expected output.

## [1.1.9] - 2026-12-02

### Upgrade notes
Nothing to change. No tool, setting or default changed in this release.

### Fixed
- Mail: `mail_get_message` no longer fails with `MAILBOX_AMBIGUOUS` when the message's account has two mailboxes with the same name, such as a second `INBOX` under an imported folder set. Search listed such a message but it could not be opened. The read now uses the one mailbox of that name that holds the message's ID, and `mail_get_thread` opens its anchor message the same way. If Mail can't answer for one of those mailboxes and none of the others holds the message, the read returns Mail's error instead of `MESSAGE_NOT_FOUND`. Marking, moving, deleting, replying and forwarding are unchanged and still refuse an ambiguous mailbox name. This also applies to the same tools in Apple-Tools-MCP, where `apple_preview_archive_message` can now show a plan for such a message that `apple_archive_message` will still refuse with `MAILBOX_AMBIGUOUS`. (#113, thanks @jakevis)

### Changed
- Maintainer tooling only, with no change to installed servers: the Inspector smoke checks use `@modelcontextprotocol/inspector@2.17.0`. 2.15.0 was affected by two advisories fixed in 2.16.0 and 2.17.0: GHSA-3xgv-mvj6-g78r and GHSA-v2gx-m79c-pvxj.

## [1.1.8] - 2026-11-30

### Upgrade notes
Most setups keep working unchanged. No default changed in this release.
- **Shortcuts: `input_paths` must now be inside the allowed folders**, as `output_path` already had to be. These are `APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS`, or `APPLE_FILES_MCP_ALLOWED_ROOTS` when that is unset, or Desktop, Documents, Downloads and iCloud Drive. An input file from anywhere else, such as `~/Pictures` or an external drive, now returns `PATH_NOT_ALLOWED`, and its `suggestion` names the folders and the setting. To keep using another folder, add it to that setting (Claude Desktop extensions: "Folders Shortcuts may use", which was called "Folders Shortcuts may write to"), then restart the client. Setting it replaces the Files folders for Shortcuts, so list every folder you need.
- **Calendar without Full Access: an event Calendar reports as repeating can no longer be changed or deleted.** This only affects writes that go through Calendar automation, which happens under "Add Only" access or with an older `applescript::` event id. With no `scope`, such a write acted on the whole series without asking. It now returns `UNSUPPORTED_OPERATION` and changes nothing. Grant Full Access to Calendars, restart the client, list the events again and use the new `event_id`. Events that don't repeat are unaffected. A `calendar_update_event` call that carries a `recurrence` and falls back to automation now returns `UNSUPPORTED_OPERATION` for the whole call; it used to apply the other fields and drop the recurrence.
- **Mail below `full_access`: a move into a mailbox named `Outbox` is refused.** Mail may send what is placed there. Nothing else about moving or archiving changes.
- Files: a path outside the allowed folders now always returns `PATH_NOT_ALLOWED`. A path that was outside and also missing used to return `PATH_NOT_FOUND`.
- Apple-Tools: `apple_ensure_digest_folder` with an `account_name` now looks only in that account. If the only Digests folder is in another account, it creates one in the account you named and makes it the default, where it used to return the other account's folder.
- Streamable HTTP on a host other than `127.0.0.1`, `::1` or `localhost`, such as `127.0.0.2`: a client must now reach the server by a loopback address. A request that arrives under another host name, for example through a proxy or a hosts-file alias, gets 421.

### Fixed
- Calendar: an update or delete of a repeating event through Calendar automation, with no `scope`, no longer goes through to the whole series. The README said such a write changes nothing and that the user chooses which occurrences are affected, and that held only with native EventKit access. An agent asked to cancel one meeting could delete every occurrence. Found while reviewing the fix for #79.
- Calendar: `calendar_update_event` with a `recurrence` no longer reports success when the native helper failed and the update fell back to automation, which can't write a recurrence rule. It returns `UNSUPPORTED_OPERATION` and automation makes no change.
- Apple-Tools: `apple_ensure_digest_folder` with a custom `folder_name` no longer creates a second folder when called again. It looked only for folders named Digests or Digest. It now finds the folder it made and looks past the first 100 folders. When `account_name` is given, only that account's folders are considered, so a Digests folder in another account is no longer adopted for it. If Notes can't list every folder, the tool returns that error and creates nothing, because the folder may be among the ones it couldn't see.
- Apple-Tools: `apple_ensure_digest_folder` no longer returns an error after it has created the folder. If the preference can't be saved, it reports the folder with `created: true` and a `warnings` entry that says not to create it again. An agent that saw the error retried and made a duplicate.
- Maps: `maps_open_directions_in_maps` no longer waits forever if the `open` command stalls. It returns `OPEN_TIMEOUT` after 15 seconds.
- Shortcuts and Messages: a path that can't be resolved, such as one with a NUL byte, returns `INVALID_INPUT` instead of an unhandled error. A roots setting that is only spaces is treated as blank and falls back to the Files folders.

### Security
- Shortcuts: `shortcuts_run_shortcut` now passes a shortcut only input files inside the allowed folders and returns `PATH_NOT_ALLOWED` otherwise. Before, in the default `full_access` mode, an agent could hand any file the server's user can read, such as `~/.ssh/id_ed25519`, to a shortcut that shares or uploads its input, including an agent steered by a message it had read. The path is resolved, so `..` and symbolic links cannot leave the folders. This also applies to `apple_route_or_run_shortcut` in Apple-Tools-MCP.
- Streamable HTTP, which is off by default: the `Host` and `Origin` checks are now on for every loopback host. The MCP SDK turns them on only when the host is exactly `127.0.0.1`, `localhost` or `::1`, so a server set to another loopback spelling or address, such as `Localhost` or `127.0.0.2`, bound locally but accepted requests with a foreign `Host` or `Origin`, which is what DNS rebinding needs. Those hosts still work and are now protected. A client that reached such a server under some other host name, for example through a proxy or a hosts-file alias, now gets 421 and must use the loopback address.
- Mail: in `safe_readonly` and `safe_manage`, `mail_move_message` and `mail_archive_thread` refuse a target mailbox named `Outbox`. Composing a draft and moving it there could get around the block on sending. Whether Mail sends a message moved there was not tested against the app, and the check matches the English name only.
- Files: a refused path no longer tells the caller whether it exists outside the allowed folders, or where a link inside them points. The scope check now runs before the existence check, the refusal names the path as it was given, and a folder listing is no longer ordered by what its links point to. The same change applies to the refusals from Shortcuts `output_path` and Messages attachments.
- Apple-Tools: `preferences.json` and `actions.json` in `~/.apple-tools-mcp` are now readable only by your account. They were created with the default permissions, which on most Macs let other accounts on the same machine read them, and the action history can hold recipients, titles and message text. An existing file is replaced with a private one the next time it is written, and writes now replace the file in one step, so a crash can't leave half a file.
- Tests: every server with a safety mode now has `tests/test_security_boundaries.py`. Each reads the server's real tool list, so an unclassified tool fails, and checks that a blocked call makes no write call to the app bridge. They cover every mode, every allowlist, path escapes through `..` and symbolic links, the unified server's workflow and undo tools, and the HTTP `Host` and `Origin` checks.

### Documentation
- `SECURITY.md` is now the security model: what each safety mode allows per app, what each allowlist limits, what the server can't prevent, how releases are built, and how the claims are tested. It states that Messages, Notes and Shortcuts default to `full_access`, that the Claude Desktop bundles default Mail to `full_access`, and gives a read-only config.
- Troubleshooting: added the Calendar limits under "Add Only" access, `DRAFT_SAVE_UNCONFIRMED`, how to check which version is running, and a known problem in 1.1.7 and later where replying to a message in the Drafts mailbox with `APPLE_MAIL_MCP_VISIBLE_DRAFTS=false` can hang Mail (#110, reported by @MVMcris). Keep that setting at `true` if you reply to drafts.
- PyPI: each package page now has working links (relative links pointed at pypi.org), app-specific keywords and classifiers, an author, and Documentation and Security links.
- `llms-install.md`: install steps for an agent setting the server up on a user's behalf, with the access question first.

## [1.1.7] - 2026-11-14

### Upgrade notes
Most setups keep working unchanged.
- **Mail: with `APPLE_MAIL_MCP_VISIBLE_DRAFTS=false`, drafts no longer stay on screen.** A draft created with `from_account`, and a reply or forward saved as a draft, used to leave its window open. They are now saved to the Drafts mailbox and hidden, so look for them in Drafts. Set `APPLE_MAIL_MCP_VISIBLE_DRAFTS=true` (Claude Desktop extensions: "Show Mail drafts on screen") to keep draft windows open.
- Mail keeps a hidden draft loaded until Mail next quits. The draft is already saved, so quitting loses nothing.

### Fixed
- Mail: `APPLE_MAIL_MCP_VISIBLE_DRAFTS=false` (Claude Desktop extensions: "Show Mail drafts on screen", turned off) now leaves no draft window on screen (#103, reported by @MVMcris). Before, `mail_compose_draft` with `from_account` ignored the setting and left the window open, and replies and forwards saved as drafts always left theirs open, so on a Mac nobody watches the windows piled up. A hidden draft was also never saved: it reached the Drafts mailbox only when Mail next autosaved, and was lost if Mail quit first. Every draft is now saved to Drafts straight away, and with the setting off its window is then hidden. A draft Mail could not save is left on screen instead; a new draft that has no window (no `from_account`) fails with `DRAFT_SAVE_UNCONFIRMED`, and Drafts should be checked before retrying. `mail_reply_message`, `mail_reply_latest_in_thread` and `mail_forward_message` now report `visible` for a draft, as `mail_compose_draft` does, and their `note` says where to find it. The default, drafts left open for review, is unchanged. This also applies to the same tools in Apple-Tools-MCP.

### Security
- All servers except Maps: the server instructions now tell the agent that text from Mail, Messages, Notes, Calendar, Reminders, Contacts, Files, Shortcuts and the clipboard can be written by other people, and to treat it as information and check with the user before acting on it. This is the usual route for steering an agent through a message it reads. It lowers the risk and does not remove it; the safety modes remain the limit on what an agent can do.
- Maintainer tooling only, with no change to installed servers:
  - Every GitHub Action in CI and the release workflow is pinned to an exact commit, checkouts no longer keep a token, and the build that publishes to PyPI uses no CI cache. CI now audits the workflows with zizmor.
  - The Inspector smoke checks use `@modelcontextprotocol/inspector@2.15.0`. 2.12.0 was affected by six advisories fixed in 2.14.0 and 2.15.0: GHSA-h9j8-vj8g-v3gg, GHSA-rwv7-mh2c-ff2p, GHSA-2fw8-7jmw-r937, GHSA-fvg8-f358-w2c8, GHSA-5572-x678-xmv8 and GHSA-9w48-x22j-rrm7.
  - CI and releases use `astral-sh/setup-uv` v10.3.3 (the `v7` tag it was pinned to no longer receives updates), Node.js 24, ty 0.0.104 and `mcp-publisher` 1.8.9.
- Documentation: `SECURITY.md` and the README now state that Streamable HTTP, which is off by default, has no authentication, so any program or user account on the same Mac can call the tools while it runs. Requests with a foreign `Host`, or a foreign or `null` `Origin`, are still rejected.

## [1.1.6] - 2026-11-05

### Upgrade notes
Most setups keep working unchanged.
- **Messages: attachments must now be inside the allowed folders.** These are `APPLE_MESSAGES_MCP_ALLOWED_ROOTS` (Claude Desktop extensions: "Folders Messages may send files from"), or `APPLE_FILES_MCP_ALLOWED_ROOTS` when that is unset, or Desktop, Documents, Downloads and iCloud Drive. Sending a file from anywhere else now returns `PATH_NOT_ALLOWED`, and its `suggestion` names the folders and the setting. To keep sending from another folder, set it to a comma-separated list of folders (`~` means your home folder), then restart the client.
- **Messages: `messages_send_attachment` now waits up to 20 seconds for Messages to confirm the file was sent**, and any text is sent only after that. A failed file returns `ATTACHMENT_NOT_DELIVERED`, and one Messages hasn't confirmed returns `SEND_STATUS_UNKNOWN`. In both cases no text is sent. Check the conversation before retrying after `SEND_STATUS_UNKNOWN`. If the file went out but the text failed, the error says so; send only the text. A missing file or a folder returns `FILE_NOT_FOUND`, and `file_path` in the result is now the resolved path.
- **Messages: if you send files, turn on Full Disk Access for the app running the server.** It lets the file be copied where Messages can read it. Without it the file is sent directly, which can fail with `ATTACHMENT_NOT_DELIVERED`. Messages history already needs this access.

### Fixed
- Messages: `messages_send_attachment` no longer reports `sent: true` for a file that wasn't sent. It trusted the `send` command, which returns before the transfer happens, so on macOS 27.2 a file from Downloads failed in Messages while the tool reported success and the text still went out. The result now comes from Messages' own transfer status. Files are also sent from a private copy inside Messages' attachments folder, because Messages is sandboxed and can fail to read user folders. Without access to that folder the file is sent directly, and a failure names Full Disk Access as the fix. This also applies to the same tool and to `apple_send_communication` in Apple-Tools-MCP.
- Apple-Tools: a failure to save action history no longer makes a finished action look failed. `apple_send_communication` sent the message, then returned `ok: false` and a suggestion to retry if `actions.json` was corrupt, unreadable or unwritable, so an agent following it sent the message again, to a real person, and a corrupt file did this on every send. It now returns `ok: true` with `action_id: null` and a `warnings` entry saying the message was sent and must not be sent again. `apple_archive_message`, `apple_create_reminder_with_defaults`, `apple_create_note_with_defaults`, `apple_capture_follow_up_from_mail` and `apple_undo_action` had the same fault and now also report success with a do-not-repeat warning. An `actions.json` that can't be parsed, such as one that isn't UTF-8 text, is now reported as `STATE_INVALID_JSON` instead of crashing the call.
- Apple-Tools: `start.sh` starts again on a Mac without `uv`. Since 1.1.3 it crashed with `ModuleNotFoundError`, because a module loaded the sibling packages before their paths were set up. Installs through `uv`, `uvx`, `pip` and the Claude Desktop bundles were not affected.
- Apple-Tools: `apple_undo_action` no longer marks an action undone when the delete or move reported that nothing changed. It now returns `UNDO_FAILED` and records the undo as failed.

### Security
- Messages: `messages_send_attachment` now sends only files inside the allowed folders and returns `PATH_NOT_ALLOWED` otherwise. Before, in the default `full_access` mode, an agent could send any file the server's user can read, such as `~/.ssh/id_rsa`, to any recipient, including an agent steered by a message it had read. The path is resolved, so `..` and symbolic links cannot leave the folders. This also applies to the same tool and to `apple_send_communication` in Apple-Tools-MCP.

## [1.1.5] - 2026-11-05

### Upgrade notes
Most setups keep working unchanged.
- Files now refuses to move or delete an allowed root, or a folder that contains one; items inside a root are unaffected.
- **Mail: in `safe_manage`, `mail_reply_message` and `mail_reply_latest_in_thread` now save the reply as an unsent draft in Mail**, as forwards already do. The result reports `sent: false`, `draft: true` and a `note`. Set `APPLE_MAIL_MCP_SAFETY_PROFILE=full_access` (Claude Desktop extensions: "Mail safety mode") to send replies directly. `full_access`, the bundles' default, is unchanged.
- **Shortcuts: `output_path` must now be inside the allowed folders.** These are `APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS`, or `APPLE_FILES_MCP_ALLOWED_ROOTS` when that is unset, or Desktop, Documents, Downloads and iCloud Drive. A run that wrote elsewhere now returns `PATH_NOT_ALLOWED`; set `APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS` (Claude Desktop extensions: "Folders Shortcuts may write to") to keep writing there.
- **Mail: a forward with a `body` now carries the original as plain text**, with its attachments, because Mail can't keep its own formatted copy once the note is added. Forward without a `body` to keep the original exactly as it is.

### Fixed
- Mail: replies and forwards with a `body` no longer come out blank. `mail_reply_message`, `mail_reply_latest_in_thread` and `mail_forward_message` read the new message's text before writing it, and on macOS 27 (Mail 16) that makes Mail ignore the write and clear the message: the text, the quoted original, and on a forward the forwarded message and its attachments. The tools still reported success, so in `full_access` an empty message could be sent. Replies now hold the body above a quote of the original, and forwards hold it above the original with its attachments added back. If an attachment can't be copied, a forward with a `body` returns `FORWARD_ATTACHMENT_FAILED` and nothing is forwarded. Found by testing replies against real Mail. This also applies to the same tools in Apple-Tools-MCP.
- Mail: `mail_get_message` now reports the message's `to` and `cc`. Both were always empty, so an agent couldn't see who else a `reply_all` would reach. This also applies to the same tool in Apple-Tools-MCP.

### Security
- Files: `files_move_path` and `files_delete_path` now refuse an allowed root, or a folder that contains one when roots are nested, with `PATH_NOT_ALLOWED`. Before, a root passed the scope check because it is inside itself, so in the default `safe_manage` mode a single call could move a whole root such as `~/Documents`, and `full_access` could delete an empty root. Items inside a root move and delete as before. This also applies to the same tools in Apple-Tools-MCP. (#86, thanks @mattabate)
- Mail: `safe_manage` no longer sends mail. `mail_reply_message` and `mail_reply_latest_in_thread` sent the reply immediately, so in a mode that blocks new messages an agent could still mail whoever wrote a message, or with `reply_all` everyone on it, including the author of a message written to steer the agent. Replies in `safe_manage` are now saved as drafts for the user to send, matching forwards. This also applies to the same tools in Apple-Tools-MCP. Reported privately.
- Shortcuts: `shortcuts_run_shortcut` now writes `output_path` only inside the allowed folders and returns `PATH_NOT_ALLOWED` otherwise. Before, in the default `full_access` mode, a run could write its output to any path the server's user can write, which no other server allows. The path is resolved, so `..` and symbolic links cannot leave the folders. This also applies to the same tool in Apple-Tools-MCP.

## [1.1.4] - 2026-10-26

### Upgrade notes
Most setups keep working unchanged.
- **Calendar and Reminders may ask once more for access** in the name of "Apple Calendar MCP Helper" or "Apple Reminders MCP Helper", because the helper changed in this release. Choose Allow. This only happens when the helper, not the app running the server, holds the access.
- **Calendar: updating or deleting a repeating event now needs `scope`.** Without it, nothing changes. If the client supports MCP forms, the user is asked; otherwise the call returns `RECURRING_EVENT_SCOPE_REQUIRED`, and its `suggestion` says exactly what to pass. Before, these calls changed or deleted only the series' first occurrence while reporting success. Events that don't repeat are unaffected.

### Fixed
- Calendar: repeating events can now be deleted and edited correctly (#79). `calendar_delete_event` and `calendar_update_event` take `scope` (`occurrence`, `following` or `series`) and `occurrence_start_iso`, the occurrence's `start` from `calendar_list_events`. Previously every write was pinned to the series' first occurrence, so a series could never be deleted, edits to a series detached the first occurrence, and a repeated delete kept answering `deleted: true` while the events remained. When the scope is missing and the client supports MCP elicitation, the server asks the user which occurrences they mean, so a model can't guess its way into deleting a whole series. `deleted` is now checked after the delete instead of assumed, and the response reports the `scope` and `occurrence_start` it applied. Listed events report `recurring`, and an occurrence edited on its own (which has its own `event_id`) is handled as part of its series. Thanks @vlasovpe-sg for the report and root-cause analysis.
- Calendar: a date-only recurrence `end_date` (for example `2026-11-24`) now includes occurrences on that day, matching Calendar.app's "End on" date. Previously the series stopped at midnight that morning, so a weekly event ending on the 24th lost its occurrence on the 24th. Timestamps are still used exactly as given. Found while reproducing #79.

### Security
- Maintainer tooling only, with no change to installed servers: the Inspector smoke checks now use `@modelcontextprotocol/inspector@2.12.0`, which fixes advisories GHSA-q978-78c7-phqw, GHSA-vcc9-3xgm-p9v4 and GHSA-m5pj-3536-3xcp in 2.0.0–2.11.0. Releases publish with `mcp-publisher` 1.8.5, and CI runs the conformance suite with `0.2.0-alpha.12` against the same frozen `2026-07-28` requirements.

## [1.1.3] - 2026-10-21

### Upgrade notes
Most setups keep working unchanged. These are the changes that may need a one-time action; each related error message also says exactly what to do.
- **Contacts, Reminders and Calendar may ask once for access** in the name of "Apple Contacts MCP Helper", "Apple Reminders MCP Helper" or "Apple Calendar MCP Helper". Choose Allow. If a tool returns `PERMISSION_DENIED`, turn the helper on in System Settings > Privacy & Security.
- **GUI input (typing, clicks, key presses, menus) is off until you allow-list apps** in `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS` (Claude Desktop: "Apps that accept GUI input"), for example `com.apple.TextEdit,com.apple.Safari`. Terminals and script editors are always refused.
- **In `safe_manage`, Mail forwards are saved as drafts** for you to review and send. Set Mail's safety mode to `full_access` to send forwards directly.
- **Replies in SMS threads need Text Message Forwarding**; without it they return `SERVICE_UNAVAILABLE` instead of silently going out as iMessage. Retry with `service_name="iMessage"` or turn forwarding on.
- **Failed tool calls now return `isError: true`** with the same structured content as before.

### Added
- Apple-Tools-MCP fills `display_name` and `contact_id` on Messages participants and senders from Contacts in `messages_list_conversations`, `messages_get_conversation`, `messages_search_messages` and `messages_get_message`, and titles an unnamed one-to-one conversation (whose `display_name` was its raw handle) with the contact's name. Only the handles in a response are looked up, in one call to the native Contacts helper. The lookup is passive: it never asks for Contacts access, never builds the helper and never uses the AppleScript backend, so a Messages read cannot raise a macOS prompt. Names appear once an explicit Contacts tool has built the helper and access is granted. Matching uses the same exact-owner rules as `contacts_resolve_message_recipient`: a missing country calling code is allowed, a different area code (`+1 312 555 1234` against `(212) 555-1234`) is not, and a handle owned by two different contacts gets no name. Each of these responses reports `contact_names_status`: `ok`, `permission_denied`, or `unavailable` (access not granted yet, helper not built, AppleScript backend, or a helper failure). The standalone Messages server is unchanged; its responses carry the new fields as `null`.
- Claude Desktop bundles now have settings. Open Settings > Extensions, choose an Apple extension and click Configure to change each app's safety mode, the Files folders, the Mail attachment folder, whether Mail drafts open on screen, and the Calendar, Reminders and Notes allowlists. Every setting defaults to what that bundle used before, so an upgrade changes nothing until you edit a setting. Before this, these values were fixed in the bundle and could not be changed.
- Every `*_health` tool except Maps, which has no safety mode (and the per-domain entries in `apple_health`), has a `safety_mode_warning` field. It explains when a safety setting is mistyped or blank and the server fell back to `safe_readonly`, so a typo isn't mistaken for a deliberate block. It is `null` otherwise.
- Mail error responses have a `suggestion` field, like the other servers. Apple-Tools-MCP now passes Mail's suggestion through instead of dropping it.
- Messages sends and replies accept an optional `service_name` (`iMessage`, `SMS` or `RCS`). One-to-one replies without it follow the service of the thread's latest successful message; failed ("Not Delivered") sends are ignored. For one-to-one sends and replies, `SendResponse.service_name` reports the service actually used; group replies leave it `null`. (#63)
- `reminders_health` reports Reminders authorization without requesting it: `access_status`, `can_access_reminders`, `permission_error` and `permission_suggestion`. `reminders_health`, `calendar_health` and `contacts_health` also report `permission_client`, the app macOS checks for access (the app running the server, or the helper itself).

### Changed
- **Behavior change (security):** GUI input now requires an allow-listed, frontmost target that is not a terminal, script editor or automation app. This covers `system_gui_click_menu_path`, `system_gui_press_keys`, `system_gui_type_text`, `system_gui_click_button` and `system_gui_choose_popup_value` (type, press, click, choose and menu), the same tools in Apple-Tools-MCP, and the input actions of `apple_control_frontmost_app`. Previously these tools could activate any app and type into it, including Terminal, so a prompt injection could turn into code execution. Now:
  - Input goes only to apps whose bundle id is in the new `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS` (comma-separated, for example `com.apple.TextEdit,com.apple.Safari`). It is empty by default, so GUI input is off until it is set. Other apps return `GUI_TARGET_NOT_ALLOWED`, with a `suggestion` naming the exact value and where to set it.
  - Every input call must pass `application` or `bundle_id`; input is never sent to whatever app is frontmost. `apple_control_frontmost_app` now needs `application` (or `bundle_id`) for every action except `list_menu_bar_items`.
  - Terminals (Terminal, iTerm2, Ghostty, Warp, kitty, WezTerm and others), script editors and automation apps (Script Editor, Automator, Shortcuts, Xcode, VS Code, Cursor, Windsurf, Zed, JetBrains IDEs, BBEdit, Raycast, Alfred and others) are always refused with `TERMINAL_TARGET_REFUSED`, even if allow-listed.
  - The target is brought to the front and the call fails with `GUI_TARGET_NOT_FRONTMOST`, sending nothing, if it does not get there. The tools are annotated as destructive, and `system_health` lists the GUI input capabilities only when the allowlist is set.
  - To recover, set `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS` in the server's `env` block (Claude Desktop extensions: "Apps that accept GUI input" in the Apple System or Apple Tools settings), restart the client, and pass `application` or `bundle_id`. (#57, thanks @JaumeAP)
- **Behavior change for clients:** a tool call that fails (any result whose payload reports `ok: false`, such as `PATH_NOT_ALLOWED` or `PERMISSION_DENIED`) now returns `isError: true`, as the MCP spec asks for tool execution failures. Previously these returned `isError: false`. The structured content and text content are unchanged, so clients that read `result.ok` and `error.error_code` keep working; clients that check `isError` now see failures as failures. This applies to all 11 servers through the shared `AppleMCPServer` in AppleMCPCommon.
- Tool annotations follow the MCP spec definitions consistently. Sends and replies (Messages and Mail), `shortcuts_run_shortcut`, `apple_route_or_run_shortcut` and the GUI control tools are now `destructiveHint: true` and `openWorldHint: true`. Tools that change or remove existing data (updates, moves, renames, mark read/unread, complete/uncomplete, setting changes, tag set/remove, clipboard writes) are now `destructiveHint: true`. Every tool states `openWorldHint` explicitly; local reads are `false`, Apple Maps lookups are `true`. Clients may ask for approval more often for these tools.
- Tool parameters now carry descriptions (recipients, `chat_id`, accounts, `service_name`, paths and roots, calendar and event IDs, alarms, limits and offsets, and the rest), so agents can fill them in correctly. `service_name` stays a case-insensitive string; its description lists `iMessage`, `SMS` and `RCS`.
- Tool titles that collided in Apple-Tools-MCP are now domain-specific: Mail's "Search Mail", "Get Email" and "Send Email", Notes' "Create Notes Folder" and "List Note Attachments", and Messages' "List Message Attachments". Tool names are unchanged.
- **Behavior change (security):** in `safe_manage`, `mail_forward_message` now saves the forward as an unsent draft in Mail instead of sending it, because a forward can reach any address and `safe_manage` otherwise blocks sending to new recipients. The result reports `sent: false`, `draft: true` and a `note` with the exact fix. To send forwards directly, set `APPLE_MAIL_MCP_SAFETY_PROFILE=full_access` (Claude Desktop extensions: "Mail safety mode"). `full_access` is unchanged.
- Safety-blocked tools now say exactly how to unblock them. The `suggestion` names the environment variable and the value to set (for example `APPLE_MAIL_MCP_SAFETY_PROFILE=full_access`), where to set it (the client's `env` block, or the setting's name in Claude Desktop), and that the client needs a restart. It also asks the agent to check with the user first. If the current mode came from a mistyped value, the suggestion says so first. Allowlist blocks (Calendar, Reminders, Notes) name their setting the same way. Error codes are unchanged; the `message` text now names the variable (for example "blocked because APPLE_NOTES_MCP_SAFETY_MODE is 'safe_readonly'").
- **Behavior change:** `APPLE_MAIL_MCP_SAFETY_PROFILE` now ignores surrounding whitespace, like the other servers' safety settings. A value such as `" full_access"` used to select `safe_readonly` and now selects `full_access`. To keep Mail read-only, set it to exactly `safe_readonly`.
- Docs: Claude Code examples use `--scope user`, so the server works in every project; `--scope project` is still shown as the option for sharing through a repository's `.mcp.json`. The Apple-Tools-MCP generic config example now shows Mail's real `uvx`/`pip` default (`safe_manage`) instead of `full_access`, and the README explains that only the Claude Desktop bundles default Mail to `full_access` (as they always have).
- **Behavior change:** replies to SMS threads (and RCS threads with no RCS or SMS account) on a Mac without Text Message Forwarding now return `SERVICE_UNAVAILABLE` and send nothing, instead of silently going out as iMessage. To recover, retry with `service_name="iMessage"`, or turn on Text Message Forwarding for this Mac on the iPhone (Settings > Apps > Messages > Text Message Forwarding). The error says whether the service was requested or inferred from the thread. (#63)
- Group replies reject a `service_name` that differs from the group's existing service with `INVALID_INPUT`. Messages sends group replies over the chat's own service, so the option cannot switch it. (#63)
- RCS requires macOS 15 or later, where Messages' scripting dictionary gained the RCS service. On older macOS an explicit RCS request returns `SERVICE_UNAVAILABLE` before any AppleScript runs, and RCS threads fall back to SMS. (#63)
- **Behavior change, one-time prompt:** the Calendar, Reminders and Contacts helpers can now ask for privacy access in their own name. Hosts that already have access keep working with no prompt. Hosts without access (common with Claude Desktop, other Electron apps and terminals, which often have no Contacts or Reminders usage description and so could never be prompted) now get a macOS prompt for **Apple Calendar MCP Helper**, **Apple Reminders MCP Helper** or **Apple Contacts MCP Helper** on the first tool call that needs it. Choose Allow. A tool call can wait up to 30 seconds for the answer, and the prompt can open behind other windows. If the prompt was dismissed or denied, turn the helper on in System Settings > Privacy & Security > Calendars, Reminders or Contacts. If it is not listed there, run `tccutil reset Reminders io.github.jonathanrreed.apple-mcps.reminders-pim-bridge` (or `AddressBook io.github.jonathanrreed.apple-mcps.contacts-bridge`, or `Calendar io.github.jonathanrreed.apple-mcps.calendar-pim-bridge`) and call any tool again.
- Helpers are rebuilt on first use after upgrading, under `~/.apple-mcps/build/<helper>-<hash>/<Helper Name>.app`. Older `apple-*-bridge*` entries in that directory are no longer used and can be deleted. The helpers are ad-hoc signed, so macOS ties a helper grant to the exact build; an update that changes a helper's Swift source can ask once more.
- `calendar_permission_guide`, `reminders_permission_guide`, `contacts_permission_guide` and `apple_permission_guide` explain which app macOS checks, name the helper, and give the exact System Settings pane and `tccutil` reset command.

### Fixed
- Serialize Notes timestamps with locale-independent Foundation number formatting. This prevents invalid JSON with decimal-comma regions (for example German) and preserves dates outside AppleScript's integer range. (#54)
- **Security:** `notes_list_folders` reported `parent_folder_id: null` for every folder because the parent-class check ran outside Notes' scripting context, so `notes_delete_folder` never applied the allowlist to subfolders it would delete with their parent. Parents are now reported, and deleting a folder whose subfolder is outside `APPLE_NOTES_MCP_ALLOWED_FOLDERS` is refused as intended.
- `contacts_resolve_message_recipient` could pick the wrong person, and the result feeds Messages and Mail sends. A phone number or email address now resolves only to its exact owner, never to a contact whose stored value merely contains it; no exact owner returns `CONTACT_NOT_FOUND`, two return `AMBIGUOUS_CONTACT`. The result is the phone or email that matched the query: resolving someone's mobile number returns that mobile number, and `ANN@work.com` returns that address (case-insensitive), where before it returned the contact's first phone or email. A number may leave out its country code only when the other number is written with `+` or `00` and the digits in front are a real country calling code (optionally followed by a trunk `0`), so a 7-digit local number such as `555-1234` no longer matches `(212) 555-1234` or `(310) 555-1234`. A North American number saved with its country code but no `+` (`1 (555) 123-4567`, `1-555-123-4567`) still matches `5551234567`. Numbers under 7 digits (short codes) match only the same digits; one that only matches part of a stored number returns `AMBIGUOUS_PHONE_NUMBER` instead of resolving to a person. If one contact has two different numbers matching the query, it also returns `AMBIGUOUS_PHONE_NUMBER`. The matching rules live in `apple_contacts_mcp.phone_matching` (`same_phone`, `same_email`, `phone_parts`, `normalize_phone`, `COUNTRY_CALLING_CODES`) for other servers to share. Blank phone or email values are refused on create and update. (#58)
- Apple-Tools-MCP exposes each delegated domain tool with the standalone server's real title, description, annotations and parameter descriptions instead of metadata guessed from the tool name. 121 tools, including `mail_send_message` and `messages_send_message`, had a placeholder description ("Delegated Apple domain tool ..."), so agents lost guidance such as when to pass `service_name`. Read-only tools such as `files_read_text_file`, `files_recent_files`, `system_status`, `system_read_preference_domain` and `maps_build_maps_link` were not marked read-only, and about 25 tools had open-world or idempotent hints that differed from the standalone server. A test now checks that every delegated tool matches its standalone server.
- Apple-Tools-MCP daily and weekly briefings no longer fail when Mail returns results or an error: mail highlights read the message's `is_read` flag (reported as `unread`) and Mail's error message. Resource completion for `shortcuts://folder/{folder_name}` returns folder names instead of failing. `apple_get_prompt` returns a `PROMPT_INPUT_REQUIRED` error for prompts that need client input before rendering, instead of an internal error.
- An unrecognized `*_LOG_LEVEL` value (for example `verbose`) no longer crashes a server at startup. Mail failed while building the server; Files, Maps, System and Apple-Tools-MCP failed when starting `streamable-http`. Unknown values, including names such as `BASIC_FORMAT` that are not log levels, now fall back to `INFO`, and `WARN` maps to `WARNING`.
- `messages_reply_in_conversation` returns the conversation's `chat_id` for one-to-one replies instead of `null`.
- `mail_search_messages` accepts an optional `account` filter (Mail server and Apple-Tools-MCP). Without it, accounts were searched in Mail's order until `limit` was reached, so a busy first account filled the results and same-named mailboxes in later accounts (for example a second account's `Inbox`) were never reached. An `account` that matches no Mail account now returns an `ACCOUNT_NOT_FOUND` error pointing to `mail_list_mailboxes` instead of empty results.
- `mail_get_thread`, and the `mail_reply_latest_in_thread` and `mail_archive_thread` flows built on it, now look for related messages only in the anchor message's account. Previously a message with the same subject in another account's same-named mailbox could be grouped into the thread, so reply-latest or archive could act on the wrong account.
- Messages returned empty `text` for most recent messages. Recent macOS versions often leave `message.text` NULL and store the body only in `attributedBody`, an NSArchiver-serialized `NSAttributedString`. The Messages server now decodes `attributedBody` when `text` is empty in conversations, single messages, search results and conversation previews. Search also matches bodies stored that way. It checks the decoded text before paging, so archive class and attribute names never match and `limit`/`offset` count only real matches. That check uses Unicode case folding, so non-ASCII text matches case-insensitively and `STRASSE` finds `Straße`. Attachment-only messages no longer return the U+FFFC placeholder as text. Databases without an `attributedBody` column keep working.
- Return a new note's identity from the create call without reading back its name, body or plaintext. On macOS 27.2/iCloud each readback of a just-created note could block for its full 10-second timeout, so a successful create could exceed the script deadline and report `NOTE_CREATE_STATUS_UNKNOWN`. (#32)
- Calendar lookups, updates and deletes of an event that no longer exists return `EVENT_NOT_FOUND` immediately when EventKit has full read access, instead of retrying through Calendar automation and timing out after about 30 seconds.
- **Behavior change:** resolve Calendar names to native EventKit calendars in `calendar_create_event` and `calendar_update_event` when native read access is available, so name-based writes keep full alarm replacement and clearing instead of falling back to automation. Duplicate names return `AMBIGUOUS_CALENDAR` with candidate IDs, unknown names return `CALENDAR_NOT_FOUND`, and read-only calendars return `CALENDAR_READ_ONLY` before any write. Automation remains the fallback without native read access. (#41)
- Reminders and Contacts tools returned `PERMISSION_DENIED` at once, with no prompt and no way to grant access, when the app running the server had no Reminders or Contacts usage description. macOS checks privacy access for the app that started the server, not for the helper it runs, and cannot prompt for an app that does not explain the access. When that app has no access, the helper now runs itself as its own responsible process, so macOS checks and prompts for the helper. Reminders now builds the same kind of app bundle as Calendar instead of a bare executable that could not be prompted for. All three helpers are signed with a stable identifier (`io.github.jonathanrreed.apple-mcps.<helper>`) and their Info.plist bound to the signature; before, the signing identifier was a random temporary file name. If signing fails, the tool returns `HELPER_SIGN_FAILED` and nothing is cached, so the next call rebuilds and signs again.
- `PERMISSION_DENIED` errors from these helpers name the app macOS checked, the System Settings pane to open, and what to do if the app is not listed. A refusal where macOS never showed a prompt is reported as such. Restricted access (configuration profile or Screen Time) is reported separately.
- Native Contacts helper timeouts return `HELPER_TIMEOUT` instead of `APPLESCRIPT_TIMEOUT`, with a hint to answer any open permission prompt; oversized helper output returns `HELPER_OUTPUT_TOO_LARGE`. The AppleScript backend keeps its codes.
- `mail_compose_draft`, `mail_send_message`, `mail_reply_message` and `mail_forward_message` with `from_account` now set Mail's own `sender` property to the resolved `Full Name <address>` of that account and only fall back to driving the From pop-up through System Events when Mail did not take it. Previously the sender was set to the raw account name (which Mail ignores) and the GUI path always ran, so on a Mac where the server's process lacks Automation consent for System Events or Accessibility the call hung until the client gave up, leaving drafts in the default account. Alias addresses passed in `from_account` are kept instead of being replaced by the account's first address. The read-back compares the address inside `<...>` exactly (case-insensitively), and if the account's address cannot be read the server uses the From pop-up or fails with `ACCOUNT_MENU_ITEM_NOT_FOUND` instead of reporting the account name as applied. Display names with commas or quotes are quoted. The account is resolved before the compose window opens, so `ACCOUNT_NOT_FOUND` no longer leaves a stray draft.
- Mail AppleScript calls now time out (`APPLE_MAIL_MCP_SCRIPT_TIMEOUT_SECONDS`, default 120, minimum 5) with an error naming the script and the likely consent prompt, instead of blocking the server indefinitely. A timeout while sending (`mail_send_message`, `mail_reply_message`, `mail_reply_latest_in_thread`, or `mail_forward_message` in `full_access`) returns `SEND_STATUS_UNKNOWN`, because stopping the script does not cancel a send Mail has started; its `suggestion` says to check the account's Sent mailbox before retrying so the message is not sent twice. Drafts and reads keep their usual error codes.
- `mail_reply_message`, `mail_forward_message` and `mail_mark_message` look the message up by id in one Apple event, like `mail_get_message`, instead of reading the id of every message in the mailbox. A missing id in a 2,607-message inbox went from more than 5 minutes (the old loop failed after 328 s at message 1,679 when the mailbox changed under it) to about 0.4 s. A missing id now returns `MESSAGE_NOT_FOUND` in every lookup script; Mail sometimes reports it as an invalid index (-1719), which was passed through as a raw AppleScript error.
- Apple Notes reads are much faster. `notes_list_notes`, `notes_search_notes` and the `notes://recent` resource read each property for all notes of a folder in one Apple event, instead of one event per property per note, and `notes_list_folders` does the same per account. `notes_get_note` and `notes_list_attachments` look the note up by id instead of reading the id of every note until a match. On macOS 27.2 with 54 notes in 13 folders, listing went from 5 to 22 seconds (and a first call could hit the 60-second `APPLE_NOTES_MCP_SCRIPT_TIMEOUT_SECONDS`) to about 1.3 seconds, a search from 5 to 25 seconds to about 1.3 seconds, and `notes_get_note` from 1.5 to 15 seconds, depending on where the note sat in the scan, to about 1 second. Results are unchanged. If a folder changes during the read, the script retries and then falls back to reading note by note.

### Security
- A helper granted access in its own name can be run by any process of the same macOS user, so that access is no longer limited to the app that started the MCP server. Hosts that already had access are unaffected because the helper only acts in its own name when the host has no grant. To keep access per-app, leave the helper switched off in System Settings and grant the host app instead, where macOS allows it.

### Compatibility and verification limits
- Verified live on macOS 27.2 (maintainer's Mac): iMessage sends and thread replies; Messages `attributedBody` decoding and search against a real 80k-message history; Contacts names on Messages reads (read-only, no wrong names); Calendar name resolution with alarm replace/clear; Mail account-scoped search, forward drafts in `safe_manage` and `from_account` on a non-default account (drafts only); Notes create, body reads, body-only search, encoding and the list/search/get speedup with byte-identical output; Contacts create/delete on both backends; Contacts and Reminders helper prompts; GUI allowlist refusals (no keystrokes sent). Upgrading an environment from the published 1.1.2 packages to 1.1.3 removed no tools or parameters and added no required parameters; a clean `uvx` install worked from Claude Code and Codex.
- Verified live by a contributor on macOS 26.6.2: SMS sends and inferred SMS thread replies through Text Message Forwarding (#63).
- Not exercised live: RCS sends, GUI keystrokes and clicks into an allow-listed app, installing the bundles through the Claude Desktop UI (manifests pass `mcpb validate` and the bundle smoke test), and macOS versions older than 26.
- Verified on macOS 27.2 without changing any permission: the helpers build as signed bundles with bound Info.plists, a host with Calendar access keeps using it, and when the host has no Reminders or Contacts grant the unified log shows macOS attributing the helper's status check to the helper's own bundle identifier. Live on macOS 27.2 with T3 Code as the host (no Contacts or Reminders usage description): macOS showed prompts naming Apple Reminders MCP Helper and Apple Contacts MCP Helper, and after Allow later calls returned data without prompting again. The relaunch uses a private but long-standing libSystem call (`responsibility_spawnattrs_setdisclaim`); if a future macOS removes it, the helper falls back to the host app's permission and the error says so.

## [1.1.2] - 2026-10-14

### Fixed
- Keep health and overview reads from launching apps or requesting new permissions. Messages reports unprobed or unknown automation access. Calendar health skips AppleScript fallback, Contacts health reads authorization status, and overview defers Shortcuts enumeration. (#50)
- Make live defaults discovery explicit with `apple_detect_defaults(probe_apps=true)`. The default call reads saved preferences without probing apps or writing state. Reminder and note destination discovery stays within the requested domain. (#50)
- Bound Messages diagnostic and automation subprocesses, and distinguish authorization denial from command failure. (#50)

### Changed
- Raise the MCP Python SDK minimum to 2.3.0 and align standalone requirements with package metadata. The workspace lock uses MCP/mcp-types 2.3.0 and Pydantic 2.13.5; bundles were also tested with Pydantic 2.14.1. (#51)

### Compatibility and verification limits
- Messages health keeps the existing boolean fields. Unverified automation access is false, with `not_probed` when closed and `unknown` when running. Explicit operations keep their safety and authorization checks. Probing and persisting missing defaults requires `probe_apps=true`. (#50)
- Complete Notes CRUD, large-store Notes/search performance and Contacts AppleScript parity remain unverified. Earlier controlled Notes creation returned `NOTE_CREATE_STATUS_UNKNOWN`; a Contacts scripting get timed out. Nonempty native Contacts notes require an unavailable entitlement and are rejected before mutation. Issues #32 and #42 stay open for unresolved cases and reporter confirmation.
- Full Calendar alarm replacement and clearing require native EventKit. Display names can still select automation, which refuses combined explicit-alarm/field updates and alert-removal edits. Strict legacy identifier checks can time out on large stores. The reporter's macOS 26.5.2/iCloud native results do not establish automation parity. Issue #41 remains partially addressed.
- Native passive-discovery observations cover only the app state present during read-only checks. Permission denial, subprocess failures/timeouts, sends and opt-in defaults writes use mocks or isolated fixtures when native tests would request permissions or change private data. Closed apps are checked natively only when already closed; this audit does not quit apps to create that condition. Issue #50 stays open for release reporting and further confirmation.

## [1.1.1] - 2026-10-13

### Fixed
- Keep archive, reminder, note, and Mail follow-up previews from saving preferences or action history, including when defaults are missing or destination resolution fails. (#48)
- Scope archive discovery to the selected account. Explicit account overrides no longer reuse another account's saved archive mailbox or replace saved defaults. (#48)
- Show explicit reminder-list and notes-folder IDs in previews when the saved destination labels belong to different IDs. (#48)

### Changed
- Clarify Calendar tool descriptions, parameter guidance, READMEs, and generated catalogs for selecting native calendar and event identifiers for full alarm editing. Tool names, parameter types, and defaults are unchanged. (#47)

## [1.1.0] - 2026-10-10

### Added
- A Contacts-framework backend for list, get, search, create, update, delete and permission checks. The previous backend remains available with `APPLE_CONTACTS_MCP_BACKEND=applescript`. Native writes preserve omitted phone/email collections and clear explicit empty collections. Nonempty notes require a macOS entitlement and are rejected before a native write. Adapted from Jaume Puig's work in [JaumeAP/Apple-MCPs](https://github.com/JaumeAP/Apple-MCPs/commit/cb60c29fc11a56c72d8817f3e5aa1126900bff13). (#44)
- Calendar relative and absolute alarms, with native EventKit create/read/list/preserve/replace/clear support. Responses retain location-alarm metadata. Relative inputs accept whole minutes from 0 through 525600; absolute inputs require a timezone. Thanks to LightSpeedSpirit for the original alarm contribution in #26. (#44)
- Calendar batch ID lookup that preserves request order and distinguishes confirmed absence from unknown outcomes, adapted from LightSpeedSpirit's proposal in #27. (#36)

### Security
- Reject unknown safety-mode settings as read-only, require safe Files moves to remain within their allowed roots, and restrict writable System preference domains. (#45)
- Reject embedded NULs before resolving file move paths or calling native rename code; refuse destination replacement through an atomic exclusive rename. (#46)
- Require PyJWT 2.15.1 or newer within the 2.x series and refresh the locked version, addressing advisory records affecting the previous 2.13.0 dependency. (#39)

### Fixed
- Reject fallback updates combining explicit alarms with other field edits before mutation; require native EventKit even for explicit unchanged field values or `[]`. Alarm-only insertion follows event-record reads. Failed alarm-only insertion can have an unknown outcome; no individual alerts are deleted without proven ownership. (#39)
- Compile Contacts, Calendar and Reminders from immutable source snapshots into separate source-hash executables or bundles. A concurrent build cannot overwrite an installed winner, and a source change during compilation is rejected. Helper caches can use atomic exclusive rename when hard links are unsupported; unsupported cache locations return actionable errors. (#44, #45, #46)
- Read Notes body/plaintext in the application's context, reuse folder lookups, and preserve control characters and complex Unicode in Notes/Contacts script output. (#34)
- Resolve Contacts deletion without stale positional references, avoid unnecessary full scans for name-only misses, and preserve phone-extension matching and matching-method reporting. (#34, #37)
- Scope fallback Calendar identities and verify native-ID aliases before accepting them. Ambiguous, unavailable and conflicting identities remain unknown and cannot authorize writes. (#38, #45)
- Keep Calendar/Reminders date conversion consistent with UTC and preserve deadline and entity/writability checks. Mail subjectless lookup stays isolated to the requested mailbox. Native helper timeouts remain explicit errors with unknown mutation outcomes. (#43, #45)

### Changed
- Require suite packages at version 1.1.0 or newer within the 1.x series so standalone installs receive the new shared native and atomic helpers. (#39)
- Refresh Ruff to 0.16.10 and retain the locked Pydantic 2.13.5 update. (#40, #33)

### Compatibility and verification limits
- Full alarm replacement and clearing require native EventKit access. Calendar automation supports initial display alerts and unchanged existing alerts. It rejects edits requiring removal of existing alerts, or unreadable alert collections, before changing other event fields. Creation refusal cleans up only the new event; failed cleanup reports an unknown outcome. Health, standalone/unified tool discovery and READMEs expose the native requirement. Issue #41 remains open and partially addressed. (#44)
- Strict legacy fallback identifier collision checks can exceed the 30-second deadline on large calendar stores. Timeouts do not establish absence or permit mutation. Grant full native Calendar access and list events again to obtain native identifiers. No negative lookup shortcut or typed-reference API is introduced. (#44, #45)
- A controlled Notes creation timed out on the maintainer's Mac and returned `NOTE_CREATE_STATUS_UNKNOWN`; scoped fixture cleanup was verified. One explicit Contacts AppleScript get also timed out; native Contacts CRUD passed. No complete Notes CRUD or Contacts fallback parity is claimed.
- Controlled native tests use owned disposable fixtures on the maintainer's Mac. They do not establish behavior on every provider or the reporters' macOS 26 setups. Issues #32, #41 and #42 remain open for post-release retesting. Physical exFAT/SMB helper-cache testing has not been run.

## [1.0.5] - 2026-09-25

### Security
- Calendar read tools and resources now consistently enforce the `APPLE_CALENDAR_MCP_ALLOWED_CALENDARS` read scope, and writes fail closed when an allowlisted target cannot be resolved. Single-event reads keep their preflight policy checks. (#25, #29)

### Added
- `APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS`: an optional write-only allowlist that restricts event create, update, and delete to named calendars without hiding other readable calendars. When both allowlists are set, writes must pass both; `safe_readonly` still blocks all writes. (#25, #29)

### Fixed
- Mail `mail_get_message`, `mail_move_message`, and `mail_delete_message` (including archive-anchor reads) now resolve targets through evaluated account/mailbox matches and numeric-ID-filtered message lookups instead of positional references, verify the resolved ID, and reject ambiguous targets. This addresses the AppleScript `-1728` deletion and archiving failures reported in #23 on a Gmail account with ~190 mailboxes. The fix passed CI, native AppleScript compilation, and handler tests, but has not been confirmed on the reporter's live Mail/Gmail setup — #23 stays open pending confirmation. (#30)
- The Calendar helper now runs with a real application-bundle identity (`apple-calendar-pim-bridge.app`) so macOS attributes Automation and EventKit permission prompts to the helper instead of a transient process; previously compiled bare-binary helpers are migrated to the bundle layout automatically. (#24, #28)

### Changed
- Updated the MCP Python SDK from 2.1.1 to 2.2.0 across every server and `apple-mcp-common`. (#22)
- Tightened setup, permissions, and usage documentation.

## [1.0.4] - 2026-09-04

### Security
- Pass notification text through AppleScript arguments instead of interpolating it into code. (#18)
- Require an explicit Mail attachment directory. Reject paths outside it, escaping symlinks, non-files, and transport separators. Return structured validation errors for rejected attachments. (#16)
- Bound Contacts subprocess time and output size. Scan larger directories in pages, and report incomplete scans instead of silently omitting contacts. (#17)
- Restrict unauthenticated Streamable HTTP servers to loopback addresses. Network and wildcard binds now fail at startup.

### Fixed
- Calendar `update_event` no longer fails with `-10025` ("start date must be before end date") when an event is moved so that its new start lies after its old end: the AppleScript fallback now assigns the two boundaries in whichever order keeps the intermediate state valid. (#15)
- Send resource notifications through the current MCP subscription API while preserving legacy client support.
- Report the suite version in MCP server metadata and align the Mail settings default.
- Delete Notes folders by stable ID and map the Swift Reminders list deletion response to the public tool schema. Both fixes were verified in the native apps.
- Require matching shared and domain package versions so upgrades cannot retain incompatible or vulnerable older components.

### Changed
- Test the frozen MCP 2026-07-28 requirements with a pinned conformance runner. Keep legacy conformance and its optional-feature baseline separate.
- Check discovery, schemas, structured tool calls, errors, and current/legacy negotiation across every server. Validate isolated bundle launches through their manifest commands.
- Validate source versions and artifact counts before publishing. Publish PyPI packages in dependency order, create the GitHub release after all uploads succeed, and publish registry records through GitHub OIDC. Attach distributions plus exact registry metadata alongside bundles and checksums.
- Pin MCPB and Inspector tooling, declare generated bundle capabilities, and document Codex setup and attachment restrictions.

## [1.0.3] - 2026-09-01

### Added
- CI now enforces the vendored Swift bridge sync (`scripts/check_bridge_sync.sh`) and type-checks every Swift source with `swiftc -typecheck` on macOS.
- Dependabot keeps the uv lockfile and GitHub Actions current with weekly grouped update PRs.
- `scripts/bump_version.py` bumps the suite version across every package's `pyproject.toml`, `config.py`, `manifest.json`, and `server.json` in one step.
- `docs/troubleshooting.md` covers macOS Automation prompts, Calendar "Add Only" access, Notes timeouts, and common error codes.

### Changed
- CI runs on every pull request, including docs-only changes, so required status checks can never leave a merge waiting on a skipped workflow.
- Minimum dependency floors raised to `mcp>=2.1.1` and `pydantic>=2.13.5`; refreshed compatible transitive dependencies in the workspace lockfile.

### Fixed
- Calendar `create_event`, `get_event`, `update_event`, and `delete_event` now retry through the AppleScript fallback under write-only ("Add Only") Calendar access, matching the existing read-path fallback; the native bridge's `deleteEvent` now reports a missing event as `EVENT_NOT_FOUND` instead of a silent `deleted: false`. (#7)
- Notes AppleScript calls are now bounded by a configurable timeout (`APPLE_NOTES_MCP_SCRIPT_TIMEOUT_SECONDS`, default 60s) instead of hanging indefinitely, and `notes_create_note` resolves the ambiguous case where Notes commits the note but stalls afterwards: the created note is recovered by a deterministic folder/title lookup, or a structured `NOTE_CREATE_STATUS_UNKNOWN` error warns the client not to retry blindly. Post-create readbacks inside the AppleScript are also capped so the note id still comes back when Notes stalls on body/plaintext. (#6)
- Archive mailbox auto-detection now inspects Mail only instead of probing unrelated Calendar, Reminders, and Notes defaults.
- Unified-server tests no longer call live Contacts or filesystem resource bridges when their test data is mocked.

## [1.0.2] - 2026-08-05

### Fixed
- MCP Registry ownership markers in package READMEs now use the exact GitHub username casing (`io.github.JonathanRReed/...`) that the registry validates against.

## [1.0.1] - 2026-08-05

### Changed
- **Three packages renamed on PyPI** because their names were already taken by unrelated projects: the Mail server publishes as `apple-mcp-mail`, Notes as `apple-mcp-notes`, and Reminders as `apple-mcp-reminders` (matching the `apple-mcp-common` naming pattern). Module names, tool names, folders, and the original console scripts are unchanged; each package also installs a console script matching its new dist name, so `uvx apple-mcp-mail` works directly.
- Health tools now report the real package version (previously hardcoded to 0.1.0).

## [1.0.0] - 2026-08-05

Modernization release: the whole suite moves to the current MCP specification (2026-07-28, the first Linux Foundation-era spec release) and Python SDK 2.x, with a modern packaging and distribution story.

### Changed
- **MCP SDK v2 / spec 2026-07-28** across every server and `apple-mcp-common`. Servers now require `mcp>=2.0.0,<3`. SDK v2 servers still interoperate with clients speaking older protocol revisions.
- **Full tool surface by default.** `tools/list` now returns every tool (modern clients defer-load large tool surfaces themselves). `search_tools` and `get_tool_info` remain available as ordinary tools for context-constrained clients. The previous minimized-list behavior and its private-SDK-API implementation are gone.
- The repository is now a **uv workspace**: `uv sync --all-packages` builds one environment with every server's console script; `uv.lock` is committed. `start.sh` prefers `uv run` and falls back to a plain venv bootstrap with a Python 3.11+ guard.
- Task-capable briefing tools (`apple_generate_daily_briefing`, `apple_generate_weekly_briefing`, `apple_triage_communications_task`) are now standard tools with the same names and results. The experimental tasks API they used was removed from the MCP spec (SEP-1686) and SDK.
- Per-resource subscribe/unsubscribe handlers were removed (spec 2026-07-28 replaced them with `subscriptions/listen`, which the SDK handles).
- Conformance-mode fixtures were trimmed to features that still exist in spec 2026-07-28 (sampling, logging/setLevel, and legacy elicitation fixtures removed).
- Generated code-mode wrapper index keys are now namespaced (`"mail/mail_send_message"` instead of colliding bare tool names).
- All packages are version 1.0.0, declare `license = "MIT"` metadata, and ship a LICENSE file.

### Fixed
- **Standalone Mail server tool names.** 17 of 20 tools were registered under wrong wire names (`health`, `mail_send_message_registered`, `mail_get_prompt_prompt`, ...). They now match the documented `mail_*` names used by the unified server, and Mail's health tool is visible again.
- **Transport env vars were silently ignored** by AppleFiles, AppleMaps, AppleShortcuts, and AppleSystem: `server.py` hardcoded stdio and bypassed `main()`. All launchers now go through `main()`, so `APPLE_<DOMAIN>_MCP_TRANSPORT=streamable-http` works everywhere (Calendar, Contacts, Notes, Messages, and Reminders gained the same env-driven transport support).
- **`start.sh` bootstrap was cwd-dependent**: it ran `pip install -r requirements.txt` without changing into the server directory, so the `-e ../AppleMCPCommon` line resolved against the MCP client's working directory and every documented install was broken. It also created venvs with whatever `python3` resolved to, with no version check.
- Drifted duplicate AppleScript directories removed (Mail's root-level copy had drifted from the packaged scripts the code actually loads); Contacts/Notes script-compilation tests now validate the packaged copies.
- Dead code removed: unused `cache.py` and `logging_utils.py` in Calendar, a no-op permissions stub in Apple-Tools, a stale `apple-aio-mcp` egg-info, and the orphaned `SharedAppleBridge/` copy of the Swift bridges.

### Migration notes
- If you pinned tool results by shape: tool wire names for the standalone Mail server changed (see above) — the unified server's names are unchanged.
- If your client relied on the minimized `tools/list`: all tools are listed now; use client-side deferred loading (Claude clients do this automatically) or the `search_tools`/`get_tool_info` pattern.
- If you launched servers through per-server `.venv`s: delete them and use `uv sync --all-packages` (or the new `start.sh`, which self-repairs).

## [0.1.0] - 2026-04-03

### Added
- Unified `Apple-Tools-MCP` server covering Mail, Calendar, Reminders, Messages, Contacts, Notes, Shortcuts, Files, System, and Maps.
- Standalone MCP servers for each supported Apple domain.
- Assistant defaults, contact-aware communication routing, preview helpers, undo helpers, and audit history in `Apple-Tools-MCP`.
- MCP prompt fallback tools for thinner clients.
- MCP completion, elicitation, resource subscription handling, and task-capable briefing tools in the unified server.
- Streamable HTTP support and protocol validation support where applicable.
- Inspector smoke checks and MCP conformance coverage for the unified server.

### Changed
- Renamed the unified server brand from `Apple-AIO-MCP` to `Apple-Tools-MCP`.
- Renamed the calendar server brand from `ICal-MCP` to `Apple-Calendar-MCP`.
- Standardized README routing guidance, permissions guidance, and launch instructions across the suite.

### Fixed
- Notes create and update AppleScript failures that dropped or failed to write body content.
- Contacts lookup and method extraction issues affecting recipient resolution.
- Messages and Calendar health reporting so blocked permissions are surfaced clearly.
- Unified routing behavior for communication, preview flows, and contact resolution.
