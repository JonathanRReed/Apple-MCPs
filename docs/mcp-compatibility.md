# MCP compatibility for 1.3.0

The 1.3.0 checks used the [MCP 2026-07-28 specification](https://modelcontextprotocol.io/specification/2026-07-28) and [Python SDK 2.3.0](https://github.com/modelcontextprotocol/python-sdk/releases/tag/v2.3.0).

The suite uses the official Python SDK and requires `mcp>=2.3.0,<3`.
Resource notifications use the SDK's subscription methods for modern protocols and its session notification methods for legacy protocols. A wire test verifies both legacy resource-update and list-change messages. All servers
report version 1.3.0 and expose JSON Schema inputs and structured outputs.
Streamable HTTP preserves sessions for legacy clients so their GET notification
streams remain available. MCP 2026-07-28 requests still use the SDK's
self-contained stateless request path. HTTP remains restricted to loopback addresses,
and from 1.1.8 the `Host` and `Origin` checks are on for every loopback host, not only
the three spellings the SDK protects by default.
Remote access is not supported. Loopback HTTP requires a bearer token by
default before session creation, described in [Streamable HTTP authentication](../SECURITY.md#streamable-http-authentication).

Calendar asks the user which occurrences of a repeating event to change through
form elicitation. It uses the SDK's `Resolve`/`Elicit` resolvers, which send the
question as an `input_required` round trip on 2026-07-28 and as a mid-call
`elicitation/create` request on earlier revisions. Clients that do not declare
form elicitation are never asked; they get `RECURRING_EVENT_SCOPE_REQUIRED` instead.

## Protocol checks

The official [conformance runner](https://github.com/modelcontextprotocol/conformance)
is pinned to `0.2.0-alpha.12` with the frozen `2026-07-28` requirements. All
scored scenarios passed, for 1.1.10 in CI and not locally. The runner also executes 13 unscored extension
or pending scenarios. Eleven of those fail, accounting for all 31 failed
assertions in its aggregate output of 153 passed and 31 failed. They cover the
optional Tasks extension and pending schema/header behavior. This release does
not claim support for those unscored features.

The unified server enables synthetic fixtures only in conformance mode. These
exercise SDK behavior without reading local Apple data. Current conformance
mode uses SSE responses to test progress; production uses JSON responses.
Legacy checks use runner `0.1.16` and a separate documented baseline; every
failure in that run was an expected optional-feature failure.

`python scripts/protocol_smoke.py` checks all 11 real server entry points in
current and legacy modes. It validates tool discovery, input/output schemas,
structured results, missing-tool errors, and reported versions. The same checks
run against unpacked bundles through each manifest's launch command with
`python scripts/bundle_smoke.py` after building the bundles. All 22 runs of each
passed for 1.1.9. For 1.1.10 the protocol check ran in CI on the release commit. The bundle check was not run beforehand; the release workflow runs it on the tagged commit before anything is published, and the bundle manifests differ from 1.1.9 only in the version. For 1.1.11 both ran locally on the release commit, the protocol check against the installed wheels and the bundle check against freshly built bundles, and all 22 runs of each passed. Its bundle manifests differ from 1.1.10 only in the version, and its start scripts only in removed comments. The `start.sh` check with no `uv` on the PATH was run for 1.1.7 (unified server) and 1.1.6 (the others) and not repeated; 1.1.8, 1.1.9 and 1.1.10 do not change the start scripts.

CI runs current and legacy conformance separately, plus protocol and Inspector
checks. MCPB packaging uses `@anthropic-ai/mcpb@2.1.2` and Inspector uses
`@modelcontextprotocol/inspector@2.18.0`. Bundle manifests follow the
[MCPB manifest specification](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md)
(manifest 0.4) and declare their generated tools and prompts. Registry records
use the `2025-12-11` `server.json` schema, still the latest, and all 11 generated
records validate with `mcp-publisher` 1.8.23.

## Security review

Checked on December 9, 2026 for 1.1.11:

- All 38 third-party Python packages in the lockfile and in a clean install of
  the 12 wheels, and the three pinned build requirements, were looked up by
  exact version in the OSV database. None has a known vulnerability.
- `npm audit` on the bundle packer's lockfile found no vulnerabilities.
- The repository had no open Dependabot, code scanning or secret scanning
  alert.

Checked on December 3, 2026 for 1.1.10 and not repeated:

- All 38 third-party Python packages in the lockfile, including development
  tools, were looked up by exact version in the OSV database. None has a known
  vulnerability. The lockfile differs from 1.1.9 only in the version of the 12
  workspace packages.

Checked on December 2, 2026 for 1.1.9 and not repeated:

- The Inspector, MCPB, conformance and Python SDK repositories were checked for
  advisories published since 1.1.7. The Inspector has two, GHSA-3xgv-mvj6-g78r
  and GHSA-v2gx-m79c-pvxj, both fixed by 2.17.0, which the smoke checks now use.
  The others have none.

Checked on November 30, 2026 for 1.1.8 and not repeated:

- Every published advisory for the Python SDK is fixed in 2.2.0 or earlier,
  below the `mcp>=2.3.0` floor all packages require.
- For 1.1.7 the Mail server was started on Streamable HTTP and probed with curl. It
  listened on `127.0.0.1` only, answered a request with a foreign `Host` header
  with 421 and one with a foreign or `null` `Origin` with 403, accepted
  `localhost` and `127.0.0.1` origins, and refused a 6 MB body with 413. For 1.1.8
  the `Host` and `Origin` responses are checked by tests that build the same app
  in process, for `127.0.0.1`, `localhost`, `::1`, `127.0.0.2`, `127.42.0.9` and
  other spellings of them; the curl probe was not repeated. The SDK closes idle sessions after
  30 minutes. HTTP had no authentication in these releases, so other programs and
  user accounts on the same Mac could call it; `stdio` is the default.
- Both GitHub workflows pass `zizmor` 1.32.0 with no findings at low severity
  or above.

The draft specification after 2026-07-28 has two changes so far, to OAuth
Client ID Metadata and to `_meta` on client-side request types. Neither touches
these servers. The next specification release is planned for March 30, 2027.

## Upgrade check

On December 16, 2026, a clean install of all 12 published 1.2.0 packages
was upgraded in place to the 1.3.0 release candidate wheels. The 11 servers
kept all 371 previous tool registrations and added nine, including tools
available on both standalone and unified servers. All 22 current and legacy
protocol checks passed on the upgraded wheels and all 22 passed on fresh
bundles. Home Snapshot compiled for Mac Catalyst without signing. These
checks did not exercise a live HomeKit home.

On December 12, 2026, all 12 published 1.1.11 packages were installed in a
clean environment and upgraded in place to the 1.2.0 wheels. Both current and
legacy stdio clients found all 369 previous tool registrations across 11 servers.
`files_replace_text` in Files and Apple-Tools brought the total to 371.
`contacts_get_contact` gained an optional `include_note` input. Contact detail
and creation results gained an optional `note_error` field. Prompts, resources
and resource templates were unchanged.

All 22 protocol checks passed on the upgraded wheels and all 22 passed on
freshly built bundles. These checks cover discovery, schemas and responses.
The [upgrade notes](../CHANGELOG.md#120---2026-12-12) cover changes to which
calls the servers allow.

1.1.11 refuses some calls that 1.1.10 allowed, adds two output fields and two
opt-in settings, and reorders three servers' instructions. The 12 published
1.1.10 packages were installed from PyPI into a clean virtual environment, then
upgraded in place to the 1.1.11 wheels. Across all 11 servers (369 tools),
tools, input and output schemas, annotations, prompts, resources, resource
templates and instructions were compared over stdio in both protocol modes,
with the opt-in settings off. The only differences were the reported version;
the descriptions of `files_open_path`, `mail_send_message`,
`mail_reply_message`, `mail_forward_message`, `mail_reply_latest_in_thread`
and `mail_search_messages`; the `mailbox` description on
`mail_search_messages` and the `limit` description on
`mail_reply_latest_in_thread`; a new optional `body_unavailable` output field on
`mail_get_message` and `skipped_roots` on `files_recent_files`; and the
`instructions` of the unified, Messages and System servers, which keep the same
sentences and length in a new order. The Mail and Files changes show in both
the standalone and the unified servers. No tool, parameter or output field was
removed, renamed or retyped. The refusals themselves are covered by the test
suite, which ran with the app bridges replaced.

1.1.10 adds one refusal, a `suggestion` on a draft that times out, and one
manual check to the Mail package. It changes no AppleScript, tool, schema,
setting or default. The install-and-upgrade
comparison below was not repeated for it. What was checked instead:

- The generated tool definitions were regenerated from the 1.1.10 source and
  are identical to the checked-in ones, which 1.1.10 does not change. CI makes
  the same comparison.
- The Mail wheel was built and unpacked. Its ten AppleScripts match 1.1.9 byte
  for byte, and it contains the new `check_drafts_reply` module as reviewed.
  From the built wheels, `python -m apple_mail_mcp.check_drafts_reply --help`
  ran. The check itself was not run, since it talks to Mail.
- Outside the Mail package, the only source change since 1.1.9 is one added
  test in Apple-Tools-MCP.
- The refusal uses the `suggestion` field that error results already had, and
  adds one error code, `DRAFT_SOURCE_UNSUPPORTED`.

1.1.9 changed one Mail script and no tool, schema, setting or default. The 12
published 1.1.8 packages were installed from PyPI into a clean virtual
environment, then upgraded in place to the 1.1.9 wheels. Across all 11 servers
(369 tools), tools, input and output schemas, annotations, prompts, resources
and instructions were compared over stdio in both protocol modes. The only
difference was the reported version. The Mail wheel was unpacked and its
`get_message.applescript` matched the reviewed source byte for byte.

For 1.1.8, which narrowed several tool calls and changed no default, the 12
published 1.1.7 packages were installed from PyPI into a clean virtual
environment, then upgraded in place to the 1.1.8 wheels. Across all 11 servers
(369 tools), tools, input and output schemas, annotations, prompts and resources
were compared over stdio in both protocol modes. The only differences were the
reported version;
the `input_paths` description on `shortcuts_run_shortcut` and
`apple_route_or_run_shortcut`; and an optional `warnings` output field on
`apple_ensure_digest_folder`, `apple_set_digest_folder` and
`apple_detect_digest_folder`. No tool, parameter or output field was removed,
renamed or retyped, and no server's `instructions` changed. Imported from the
installed 1.1.8 wheels with the app bridges unreachable, `run_shortcut` returned
`PATH_NOT_ALLOWED` for an input file outside the allowed folders, a Mail move to
Outbox in `safe_manage` was refused, and a non-loopback HTTP host was refused.

For 1.1.7, which changed how Mail saves and hides drafts, the 12 published 1.1.6 packages
were installed from PyPI into a clean virtual environment, then upgraded in
place to the 1.1.7 wheels. Across all 11 servers (369 tools), tools, input and
output schemas, annotations, prompts, resources and instructions were compared
over stdio in both protocol modes. The only differences were the reported
version; a new optional `visible` output field on `mail_reply_message`,
`mail_reply_latest_in_thread` and `mail_forward_message`, in the Mail and
unified servers; and one added sentence about untrusted content in the
`instructions` of every server except Maps. No tool, parameter or output field was removed, renamed or
retyped.

For 1.1.6, which changed Messages attachment sending and Apple-Tools action history and
startup, the same check against the published 1.1.5 packages was run. Across all 11
servers (369 tools), tools, input and output schemas and annotations were
compared over stdio in both protocol modes. The only differences were the
reported version; the Messages server's `instructions`, which gained a sentence
on Full Disk Access; the `messages_send_attachment` and `file_path` descriptions;
the `attachments` description on `apple_send_communication` and
`apple_preview_communication`; an optional `warnings` output field on
`apple_send_communication` and `apple_undo_action`; and one added output variant
each on `apple_archive_message`, `apple_create_reminder_with_defaults` and
`apple_create_note_with_defaults`, returned only with a warning. No tool or
parameter was added, removed, renamed or retyped.

For 1.1.5, the same check against the published 1.1.4 packages found only the
`output_path` description on `shortcuts_run_shortcut`, and on
`mail_reply_message` and `mail_reply_latest_in_thread` a description sentence and
the `draft` and `note` output fields. Through the installed 1.1.5 servers,
`files_move_path` with an allowed root as its source returned `PATH_NOT_ALLOWED`
and left the folder in place, and `shortcuts_run_shortcut` returned
`PATH_NOT_ALLOWED` for an `output_path` outside the allowed folders, including
one that used `..` to leave them, in both the Shortcuts and unified servers.

For 1.1.4, the 12 published 1.1.3 packages were installed from PyPI into a clean virtual
environment, then upgraded in place to the 1.1.4 wheels. Every server's tools,
input and output schemas, annotations, prompts, resources and health output were
compared over stdio before and after. The only differences were the version
numbers and the intended Calendar changes: the new optional `scope` and
`occurrence_start_iso` inputs on `calendar_update_event` and
`calendar_delete_event`, their descriptions, and the new optional `recurring`,
`scope` and `occurrence_start` output fields. No tool, parameter or output field
was removed, renamed or retyped.

## Client and native-app checks

For 1.2.0, the macOS checks covered app lookup through NSWorkspace, text
replacement and Finder tags on temporary files, and both Contacts scripts
at compile time. Calendar used unsaved EventKit events with a test store
that recorded writes. The tests simulated app launches and contact changes.
They did not run personal shortcuts or change live calendars or contacts.

For 1.1.11 the maintainer ran these against the real apps on macOS 27.3:

- Read-only calls through wheels built from the commit before the version
  bump, one server at a time: Calendar and Reminders lists through Swift
  helpers built earlier at the paths 1.1.10 uses, with no rebuild; a
  Contacts list; a Maps search, which rebuilt the Maps helper first; a Mail
  search and `mail_get_message`, which returned `body_unavailable: false`; a
  Notes folder list; `files_recent_files`, which reported two large folders in
  `skipped_roots` after a timeout; `messages_list_conversations` with
  `unread_only`; and the Shortcuts and System health tools.
- Mail's `send` returns true for a message with no recipients, and the new
  check refuses that message with `NO_RECIPIENTS` before Mail is asked to send.
- Mail gives a message a new id when it moves it, which is why archive can no
  longer be undone.
- Notes answers error -1728 for a note that does not exist, the one error
  `notes_delete_note` still reports as `deleted: false`.

Not run against the real apps: `SEND_NOT_CONFIRMED`, because Mail could not be
made to return false; a helper that really hangs for 90 seconds; a denied
Notes delete; the Contacts AppleScript backend; the confirmation forms and
the HTTP token in a real client. Those are tested with the app, helper or
client replaced. The Files launch check is tested without opening anything.

Nothing was run against the real apps for 1.1.10. **Its Mail change was not
run against real Mail.** The change is a refusal: with drafts hidden, a reply
or forward saved as a draft to a message in a Drafts mailbox returns
`DRAFT_SOURCE_UNSUPPORTED` before any script runs
([#110](https://github.com/JonathanRReed/Apple-MCPs/issues/110)). Tests with
Mail's script runner replaced show that no `osascript` command is started for
the refused calls and that every other reply and forward runs the same script
with the same arguments as 1.1.9. Three things are not known:

- Whether the refusal ends the hang on a real Mac. It should, since Mail is
  never called, but nobody has run it. #110 stays open until someone runs
  `python -m apple_mail_mcp.check_drafts_reply` and reports the result.
- Which Mail call blocked in the first place. A hidden reply to a draft is
  refused, not repaired.
- Whether a Drafts mailbox under a name the server does not recognise, or a
  draft reached through another mailbox such as Gmail's All Mail, still hangs
  Mail. Those cases behave as they did in 1.1.9.

Nothing was run against the real apps for 1.1.9 by the maintainer either. Its one
change is how `mail_get_message` chooses between two mailboxes with the same
name in one account. That choice is covered by tests that run the real compiled
script with Mail's answer replaced: one mailbox holds the message, none does,
two do, and Mail fails for one of them. The contributor of the fix reported
running an earlier commit of it against a real iCloud account with two `INBOX`
mailboxes, where the read failed before and returned the message after. The
final script, which adds the error handling and moves the Mail query into its
own handler, has not been run against Mail.

Nothing was run against the real apps for 1.1.8 either. Its changes are refusals and
state handling that happen before an app is reached, and each is covered by a
test with the app bridge replaced. The Calendar automation guard was run as the
real generated script under Node against a stand-in for Calendar, which shows
the script stops before writing but not what Calendar itself reports for a
repeating event. Two things stay untested against live apps: whether Mail sends
a message moved into Outbox, and the Mail hang in issue #110.

For 1.1.7, only Mail changed among the native-app integrations. On macOS 27.2
with Mail 16, in `safe_manage`, `mail_compose_draft` (with and without
`from_account`), `mail_reply_message` and `mail_forward_message` were run
against real Mail through the stdio servers, with
`APPLE_MAIL_MCP_VISIBLE_DRAFTS` off and on, and each draft was read back from
the Drafts mailbox. Every draft was there with its text, sender, the quoted or
forwarded original and the forwarded attachment. With the setting off no window
was left on screen; with it on the window stayed open. A hidden new draft and a
hidden reply were repeated through the installed 1.1.7 wheels, the reply through
the unified server. Nothing was sent. Not exercised: the From pop-up fallback
(Mail took the sender directly every time), a failing save, which can't be
forced, and `mail_reply_latest_in_thread`, which shares the reply path.

For 1.1.6, only Messages changed among the native-app integrations. On macOS
27.2, a file in `~/Downloads` sent directly failed in Messages while the tool
reported success, which is the bug 1.1.6 fixes. Sent through 1.1.6 from the same
folder to the maintainer's own number, it was delivered and Messages reported
`finished`, with its caption following. Delivery to another person's device, and
sending without Full Disk Access, were not tested.

For 1.1.5, on macOS 27.2 with Mail 16, in `safe_manage`, `mail_reply_message`,
`mail_reply_latest_in_thread` and `mail_forward_message` were run against real
Mail through the stdio servers, including `reply_all` and `from_account` through
Apple-Tools. Each left a draft with its text, the quoted or forwarded original
and any attachment, and nothing reached Sent or the Outbox. In `full_access`, a
reply and a forward with a `body` were sent between two test accounts and
arrived with their text, the original and the attachment.

The other checks were run for 1.1.4 and not repeated for 1.1.5, 1.1.6, 1.1.7, 1.1.8, 1.1.9 or 1.1.10. On macOS 27, dedicated test data exercised Notes folder and note operations,
Reminders list and reminder operations, and Calendar event creation, reads,
updates and deletion. All test records and containers were removed and the
removal was verified. Repeating Calendar events were exercised in a throwaway
local calendar: refused unscoped writes, single-occurrence, following and
whole-series deletes, occurrences edited on their own (including one moved onto
another occurrence's start), series time shifts, and the elicitation flow through
an in-process MCP client in both protocol modes.

Not checked live for this release: iCloud, CalDAV and Exchange calendars, macOS
26 and earlier, and how Claude Desktop, Claude Code or other hosts render the
Calendar elicitation form. Real Mail and Messages sends were limited to the
maintainer's own accounts.

## Upgrade behavior

Mail attachments require `APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT`. Paths must
resolve to regular files inside that directory; traversal, escaping symlinks,
and attachment transport separators are rejected. See the Mail README for setup.

Every domain package requires `apple-mcp-common>=1.3.0,<2`. The unified package
also requires each domain package at `>=1.3.0,<2`, so an upgrade brings in the
fixes together. Publishing checks validate these floors, all version fields, and
the complete distribution and bundle set. Release metadata records the exact
bundle hashes uploaded to GitHub.

Calendar and Reminders rebuild their shared Swift helper on first use after
the 1.2.0 upgrade. If macOS granted access to the helper itself, it may ask
for access again.
