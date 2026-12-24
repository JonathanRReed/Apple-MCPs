---
name: apple-apps
description: Use when the user asks to read or change something in Mail, Messages, Calendar, Reminders, Contacts, Notes, Files, Shortcuts, Maps, or System on this Mac, such as sending or drafting an email or text, adding an event or reminder, finding a note or file, checking free time, or getting directions. Skip for a full catch-up across apps (use apple-triage) or connection and permission problems (use apple-setup).
---

# Apple Apps

## Before sending

- Messages has no drafts and sends immediately on tool call by default. If you chose the wording, or the recipient is not certain, show the exact text and recipient and wait for a yes first.
- For email drafts, call `mail_compose_draft`. It saves a draft for the user to send and works in `safe_manage`, where `mail_send_message` is blocked.
- `apple_send_communication` picks the app itself. Call read-only `apple_prepare_communication` first to see the resolved person, channel, and address.
- `apple_send_communication` sends email directly and never saves a draft. Use `mail_compose_draft` whenever the user asked for a draft.
- On `AMBIGUOUS_CONTACT`, show the matching contacts and ask which one. On `CHANNEL_UNAVAILABLE`, tell the user that contact has no address for that app.
- `sent: true` means the app accepted the message and does not confirm delivery.

## After an unclear result

Check current state before retrying any write that returned an unknown outcome.

| Error code | Check first |
| --- | --- |
| `SEND_STATUS_UNKNOWN`, `SEND_NOT_CONFIRMED` (Mail) | List newest mail in Sent with `mail_search_messages`, query `*`, mailbox `Sent Messages` (or that account's Sent mailbox). Body words return nothing. The message may still be queued to go out, so report what you find and let the user decide on a second send. |
| `SEND_STATUS_UNKNOWN`, `AUTOMATION_TIMEOUT` (Messages) | Read the conversation to see whether the text appeared. |
| `DRAFT_SAVE_UNCONFIRMED` | Check the Drafts mailbox. |
| `NOTE_CREATE_STATUS_UNKNOWN` | List the target folder. |
| `HELPER_TIMEOUT`, `APPLESCRIPT_TIMEOUT`, `ALARM_INSERT_STATUS_UNKNOWN` | Fetch the event, reminder, contact, or note after the change. |

## Reminders

- `due_date` alone sets no alert. To be sure of an alert when the user says "remind me at 5", pass `remind_at` as well.
- `apple_create_reminder_with_defaults` has no `remind_at` parameter. Use `reminders_create_reminder` when an alert is needed.
- `reminders_list_reminders` includes completed items unless you pass `include_completed=false`.

## Moving and undoing

- Moving a mail message assigns a new id. Search again before acting on it.
- `apple_undo_action` cannot undo an archive (`UNDO_NOT_SUPPORTED`). Move the message back with `mail_move_message`.

## When nothing comes back

Check the gap fields below before telling the user there is nothing.

| App | Fields to check |
| --- | --- |
| Mail | `searched`, `partial`, `not_searched`, `has_more` |
| Calendar | `unread_calendars`, `some_words_only` |
| Files | `skipped_roots` |
| Reminders | `note` |
| Briefings | `failed_sources` |

## When a tool is blocked

If a safety mode or allowlist blocks an action, tell the user which setting the error names and stop. The user decides whether to change it, and you must not try another tool to work around the block.
