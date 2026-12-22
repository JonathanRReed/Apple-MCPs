# Troubleshooting

Answers for the questions macOS permissions generate. If an issue is not
covered here, please open a bug report. The template asks for the health
tool output, which is the fastest way to diagnose anything below.

## Start with the health tools

Every server exposes diagnostic tools; call them before anything else:

- `<server>_health` (for example `notes_health`, `calendar_health`) reports
  version, safety mode, and capability state.
- `<server>_permission_guide` explains exactly which macOS permission is
  missing and how to grant it.
- `<server>_recheck_permissions` checks again after you grant a permission, so
  you don't need to restart the client. Mail, Calendar, Reminders, Messages,
  Contacts and Notes have it. For Shortcuts call `shortcuts_refresh_state`. For
  Files, System and Maps call the health tool again.
- The unified server uses `apple_health`, `apple_permission_guide` and
  `apple_recheck_permissions`.

The `version` in the health output is the version actually running. After an
upgrade, restart the client and check it: `uvx` can keep serving a cached older
version until then. To fetch one version, add it to the command, as in
`uvx apple-tools-mcp@1.3.0`.

`apple_overview` and `apple_detect_defaults` don't open apps or ask for
permissions, so they report `not_probed` for app data they haven't read. That
is not a denial. Call the app's own health or read tool to find out.

## Automation permission prompts

Notes, Mail, Messages, the Calendar fallback, contact notes, the optional
Photos and Music tools, and some System actions need **Automation** consent.
macOS grants it to the *host application* that runs the server (Terminal,
Claude Desktop, your IDE), not to the server itself.

- The prompt appears once, on first use. If it was dismissed or denied:
  System Settings → Privacy & Security → **Automation** → find the host app →
  enable the target app (Notes, Calendar, ...).
- Running the same server from a different host app triggers a fresh prompt.
  That is expected.
- To force the prompt to reappear: `tccutil reset AppleEvents` (resets
  Automation consent for all apps, so other tools will re-prompt too).

## Calendar, Reminders and Contacts: who macOS asks about

These servers read your data through small Swift helpers that they compile on
first use into `~/.apple-mcps/build` (or the directory in
`APPLE_CALENDAR_MCP_HELPER_BUILD_DIR`, `APPLE_REMINDERS_MCP_HELPER_BUILD_DIR`,
`APPLE_CONTACTS_MCP_HELPER_BUILD_DIR`). Each helper is a signed app bundle:
**Apple Calendar MCP Helper**, **Apple Reminders MCP Helper** and **Apple
Contacts MCP Helper**.

macOS checks privacy access for the app that started the MCP server (Claude
Desktop, Terminal, an editor), not for the helper. If that app already has
access, it is used. If it does not, the helper runs itself as its own app, so
macOS asks about the helper by name. That matters because many hosts,
including Electron apps such as Claude Desktop, have no Contacts or Reminders
usage description. macOS cannot prompt for those apps, and they never appear
in System Settings.

- Answer **Allow** in the prompt that names the helper. It can open behind
  other windows.
- If a tool returns `PERMISSION_DENIED`, open System Settings → Privacy &
  Security → **Contacts**, **Reminders** or **Calendars** and turn on the app
  named in the error, which is usually the helper.
- If the helper is not listed, reset its answer and call any tool again:
  `tccutil reset Reminders io.github.jonathanrreed.apple-mcps.reminders-pim-bridge`,
  `tccutil reset AddressBook io.github.jonathanrreed.apple-mcps.contacts-bridge`
  or `tccutil reset Calendar io.github.jonathanrreed.apple-mcps.calendar-pim-bridge`.
- `reminders_health`, `calendar_health` and `contacts_health` report the
  current status and the app macOS checks (`permission_client`), without
  asking for access.
- The helpers are ad-hoc signed, so macOS ties a grant to the exact build. An
  update that changes a helper's Swift source rebuilds it, and macOS may ask
  once more for the new build.

## Calendar: "Add Only" access behaves differently

macOS offers two grant levels for Calendar (System Settings → Privacy &
Security → **Calendars**): Full Access and **Add Only**. Under Add Only the
native EventKit helper cannot read calendars or events, so the server
transparently falls back to AppleScript:

- Listing, reading and creating events work, and so do updating and deleting
  events that don't repeat. Calendar ids are calendar **names** and event ids
  are AppleScript uids rather than EventKit identifiers. Treat ids as opaque
  and short-lived: list first, then act.
- A repeating event can't be changed or deleted this way. AppleScript acts on
  the whole series and can't pick occurrences, so the write returns
  `UNSUPPORTED_OPERATION` and changes nothing.
- Replacing or clearing an event's alerts returns `ALARM_EDIT_REQUIRES_NATIVE`.
- A `recurrence` passed to `calendar_create_event` returns
  `UNSUPPORTED_OPERATION`, and no event is created.
- To lift these limits, grant Full Access, restart the client, and list
  calendars and events again. Ids from before the change still go through
  AppleScript, so use the newly listed ones.
- `calendar_health` shows the current tier (`can_read_events` /
  `can_write_events`). For full-fidelity ids and faster operations, grant
  Full Access.

## Notes: timeouts and creating notes

Notes.app can stall mid-request while syncing (especially iCloud accounts).
Every AppleScript call the Notes server makes is bounded by
`APPLE_NOTES_MCP_SCRIPT_TIMEOUT_SECONDS` (default `60`, minimum `5`), so a
stalled request returns a structured error instead of hanging your client.

If `notes_create_note` times out, it returns `NOTE_CREATE_STATUS_UNKNOWN`.
Notes may have saved the note anyway, and the server does not look for it,
because a matching title can't show which call created a note. **Do not retry
blindly**: list notes in the target folder and check for the title first, or
you may create a duplicate.

## Mail: timeouts and sends

Every AppleScript call the Mail server makes is bounded by
`APPLE_MAIL_MCP_SCRIPT_TIMEOUT_SECONDS` (default `120`, minimum `5`). Sending
is not idempotent, and stopping a timed-out script does not cancel a send Mail
has already started. So a timeout in `mail_send_message`, or in a sending `mail_reply_message`,
`mail_reply_latest_in_thread` or `mail_forward_message`, returns
`SEND_STATUS_UNKNOWN`. **Do not retry blindly**: search the account's Sent
mailbox (`Sent Messages`, or `Sent Items` on Exchange) for the subject first.

Drafts: `DRAFT_SAVE_UNCONFIRMED` means Mail did not confirm it saved a hidden
draft. Mail can still save it on its next autosave, so check the Drafts mailbox
for the subject before composing it again.

A reply or forward that is saved as a draft and times out returns
`REPLY_FAILED`, `FORWARD_FAILED` or `THREAD_REPLY_FAILED` with a `suggestion`.
Mail may have stopped responding, and stopping the script does not stop Mail.
**Do not retry blindly**: call `mail_list_mailboxes`. If that times out too,
quit Mail (force quit if it will not quit) and open it again. Then check the
Drafts mailbox before trying again, or you can end up with two drafts.

If a message id stops resolving, the message has probably moved. Search again
and use the id from the new result instead of editing the old one.

### Replying to a message in Drafts with drafts hidden

With `APPLE_MAIL_MCP_VISIBLE_DRAFTS=false`, a reply saved as a draft to a
message that is itself in the Drafts mailbox hung Mail, and Mail had to be
force quit ([#110](https://github.com/JonathanRReed/Apple-MCPs/issues/110)).
That was reported on 1.1.7, on macOS 27.0.1 and 27.2.1. 1.1.8 and 1.1.9 use
the same Mail scripts, so assume they do it too. A hidden reply or forward to
a message in the Inbox worked on 1.1.10 on macOS 27.2.1.

Since 1.1.10 the server refuses that reply with `DRAFT_SOURCE_UNSUPPORTED`.
The refusal happens before anything is sent to Mail, so Mail can't hang on
it. A forward of such a message is refused the same way. No forward has been
seen to hang; it takes the same steps in Mail, so it is refused as a
precaution. Reply to or forward the received message instead, or write the
text as a new draft with `mail_compose_draft`.

What this does and does not cover:

- It is a refusal, not a repair. Which Mail call blocked is still not known,
  so a hidden reply to a draft does not work yet.
- It applies when the reply or forward would be saved as a draft (any Mail
  safety mode below `full_access`), drafts are hidden, and the message id
  names a Drafts mailbox. The server tells by the mailbox name alone. These
  names count: `Drafts`, `Draft`, `Entwürfe`, `Brouillons`, `Borradores`, `Bozze`, `Rascunhos`, `Concepten`, `Utkast`, `Kladder`, `Luonnokset`, `Черновики`, `下書き`, `草稿` or `임시보관함`.
  Each counts on its own or under `[Gmail]/`, `[Google Mail]/`, `INBOX/` or
  `INBOX.`, in any letter case, with spaces around it ignored.
- A Drafts mailbox with any other name is not recognised and behaves as it
  did in 1.1.9. If yours has another name, keep the setting at `true` when you
  reply to drafts, and report the name in #110.
- A draft found through another mailbox is not recognised either. Gmail lists
  drafts in `[Gmail]/All Mail` too, and a message id from there names All
  Mail, so the reply is not refused. Use ids from Inbox searches for replies.
- A folder of your own with one of those names, such as `Draft`, is treated
  as Drafts. Rename it, or keep the setting at `true`, to reply from it.
- With the setting at `true` the reply is not refused and its window stays
  open. Nobody has confirmed that this works for a message in Drafts on 1.1.7
  or later. One untested possibility is that the draft you reply to is still
  loaded and hidden from an earlier call, so quit and reopen Mail before you
  try it.
- The person who reported #110 ran the check below on 1.1.10, on macOS 27.2.1
  with Mail 16.0, and it passed. The maintainer has tested the refusal only
  with Mail replaced by a stand-in.

To check it on your Mac, run this in Terminal. It creates one hidden draft
with no recipients and sends nothing. Before it tries the reply it confirms
that this version will refuse it, and it skips the reply if not, so it can't
cause the hang:

```bash
uvx --from 'apple-mcp-mail>=1.1.10' python -m apple_mail_mcp.check_drafts_reply
```

Expected output, with your own version, counts and subject:

```text
apple-mcp-mail 1.1.10, safe_manage, drafts hidden. Nothing is sent.
1. Mail answers: 14 mailboxes. Recognised as Drafts: Drafts
2. Created a hidden draft with the subject apple-mcp-110-check-0a1b2c3d (visible: false)
3. Found it in the mailbox 'Drafts'
4. Hidden reply to that draft: refused with DRAFT_SOURCE_UNSUPPORTED in 0.0s
5. Hidden forward to that draft: refused with DRAFT_SOURCE_UNSUPPORTED in 0.0s
6. Mail still answers: 14 mailboxes in 0.4s
7. That mailbox still holds the test draft and no reply or forward to it
PASS
Delete the draft 'apple-mcp-110-check-0a1b2c3d' from Drafts by hand. Mail keeps it loaded until Mail next quits.
```

The command exits with 0 on `PASS` and 1 when any line says `FAIL` (after
the step number, if it has one). Otherwise it exits with 2, and a line says
`INCONCLUSIVE`. That means the check could not tell: no mailbox has a name it
recognises as Drafts, Mail left the test draft's window open, the test draft
never showed up in Drafts, a search failed, the last search no longer
returned the test draft, or the account has two mailboxes with the Drafts
name. Only the first of those happens before the test draft is created, so
read the last line: it says whether there is a draft to delete. Step 7 covers
the mailbox that holds the test draft. The search skips a mailbox Mail can't
read, so step 7 says nothing about a Drafts mailbox in another account. The
output
has counts, error codes and the name of the Drafts mailbox, and no account
names or addresses. Look it over before you paste it anywhere all the same.
In a checkout, run
`uv run --project AppleMail-MCP python -m apple_mail_mcp.check_drafts_reply`.

## Common error codes

| Code | Meaning | What to do |
| --- | --- | --- |
| `PERMISSION_DENIED` | macOS blocked automation or data access | Call `<server>_permission_guide`, grant the permission, then `<server>_recheck_permissions` |
| `APPLESCRIPT_TIMEOUT` | The target app stalled past the deadline | The app may be busy or syncing; verify state before retrying a mutation |
| `HELPER_TIMEOUT` | The native Calendar, Reminders, Contacts or Maps helper passed its deadline. Calendar and Reminders wait 90 seconds | Answer any open macOS permission prompt, then retry. If the call was a change, list or fetch the item first, because the change may have happened |
| `NOTE_CREATE_STATUS_UNKNOWN` | Create timed out and could not be verified | Check the target folder for the title before creating again |
| `SEND_STATUS_UNKNOWN` | A Mail send, reply or forward timed out; it may have gone out | Check the account's Sent mailbox before sending again |
| `NO_RECIPIENTS` | A Mail send, reply or forward had no To, Cc or Bcc address. Nothing was sent | Add a recipient and try again |
| `SEND_NOT_CONFIRMED` | Mail returned false for a send, reply or forward. It may still have gone out | Check the Sent and Outbox mailboxes before sending again |
| `DRAFT_SOURCE_UNSUPPORTED` | A hidden Mail reply or forward draft was asked for on a message that is itself in Drafts. That reply has hung Mail, and the forward is refused as a precaution. Nothing was sent to Mail | Reply to the received message, or write a new draft with `mail_compose_draft`. See "Replying to a message in Drafts with drafts hidden" above |
| `SEND_STATUS_UNKNOWN` (Messages) | Messages hasn't confirmed an attachment within 20 seconds; it may still go out | Check the conversation before sending again |
| `STAGING_FAILED` | Messages could not stage the verified file privately under `~/Library/Messages/Attachments/apple-mcp`; nothing was sent | Follow the `suggestion` (grant Full Disk Access, verify `~/Library/Messages/Attachments` is writable and not a symlink, check disk space), then retry |
| `ATTACHMENT_NOT_DELIVERED` | Messages reported that the file failed; no text was sent | Follow the `suggestion`, then retry |
| `CONFIRMATION_UNAVAILABLE` | The action needs confirmation, and this client can't show MCP forms. Nothing was done | Use a client that shows MCP forms. For Mail and Messages you can also turn the confirmation setting off. System app launches and GUI tools always need it |
| `SHORTCUT_MISSING` | `messages_mark_conversation_read` can't find its Shortcut | Create it with the steps in the [Messages README](../AppleMessages-MCP/README.md#mark-conversations-as-read), or set `APPLE_MESSAGES_MCP_MARK_READ_SHORTCUT` to the name of yours |
| `SHORTCUT_TIMEOUT` | The mark-as-read Shortcut didn't finish within 30 seconds, often because it is waiting for you to pick a conversation | Allow any Shortcuts privacy prompt. If it shows a list of conversations, rebuild it with the **Find Conversation** and **If** steps in the same README |
| `OPEN_REQUIRES_FULL_ACCESS` | `files_open_path` was asked to open an app, installer, script or other file that runs when opened, below `full_access` | Use `files_reveal_in_finder` to show it. To open it, ask the user to set `APPLE_FILES_MCP_SAFETY_MODE=full_access` and restart the client |
| `PATH_ALREADY_EXISTS` | A Files move points at a path that is already taken, or `files_create_folder` points at a file. An existing folder is not an error | Choose another path |
| `PATH_NOT_ALLOWED` | A Files, Shortcuts or Messages path is outside the allowed folders, or is an allowed root itself (for Files moves and deletes, also a folder that contains one) | Follow the `suggestion`. Shortcuts and Messages name the folders and the setting to change, then restart the client. For Files, call `files_list_allowed_roots`, or change `APPLE_FILES_MCP_ALLOWED_ROOTS` and restart the client. A root itself can't be moved or deleted, so act on the items inside it |
| `UNDO_FAILED` | `apple_undo_action` ran but the app reported nothing changed | Check whether the item still exists, then undo it in the app |
| `UNDO_NOT_SUPPORTED` | The action can't be undone. This includes every `apple_archive_message`, because Mail gives a moved message a new id | The error names the archive mailbox. Find the message there with `mail_search_messages` and move it back with `mail_move_message` |
| `CALENDAR_NOT_FOUND` / `EVENT_NOT_FOUND` | Id did not resolve | List calendars or events first. IDs change shape under Add Only access |
| `UNSUPPORTED_OPERATION` (Calendar) | The event repeats and the write went through AppleScript, a repeating event was created without native access, or a `scope` was passed without Full Access; nothing changed | Grant Full Access to Calendars, restart the client, list the events again and retry with the new `event_id` |
| `RECURRING_EVENT_SCOPE_REQUIRED` | A write to a repeating event didn't say which occurrences; nothing changed | Ask the user: this occurrence, this and following, or the whole series. Then call again with `scope` |
| `OPEN_TIMEOUT` (Maps) | The `open` command didn't return in 15 seconds | Check the Maps app before retrying |
| `WRITE_BLOCKED` / `SAFETY_RESTRICTION` / `SAFETY_POLICY_BLOCK` | The server's safety mode does not allow this tool | The error's `suggestion` names the setting and value. Ask the user, change it in the client's `env` block (Claude Desktop: Settings > Extensions > the extension > Configure), then restart the client |
| `*_BLOCKED` (calendar, list, account, folder) | The target is outside a configured allowlist | The `suggestion` names the allowlist setting; use an allowed target or ask the user to change the setting |

If a health tool returns `safety_mode_warning`, the safety value is mistyped or
blank and the server is running read-only. Fix the value it names and restart
the client.

## Still stuck?

Open an issue with the health tool output and the exact error payload. Please
do not include note bodies, event details, or other personal content. Error
codes and tool names are enough to diagnose almost everything.
