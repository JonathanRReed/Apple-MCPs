# Security

These servers let an AI agent read and change your Mail, Messages, Calendar, Reminders, Contacts, Notes, files, and system settings. This page explains what the server limits, what it cannot limit, and how to report a problem.

## The risk this is built around

An agent reads text that other people wrote, such as an email, a message, a calendar invite, a shared note, or a file. That text can contain instructions aimed at the agent, like asking it to forward a thread to another address, and the agent may follow them. No prompt instruction fixes this reliably, and the server cannot tell which tool call came from you and which came from something the agent read.

Because of that, the server limits what any tool call can do through safety modes (`safe_readonly`, `safe_manage`, or `full_access`), allowlists for folders, calendars, reminder lists, Notes accounts and folders, and System GUI apps, and confirmation forms (required for System app launches and GUI controls, optional for Mail sends and deletes and for Messages sends). These settings limit tool calls and are never a sandbox, since the server process runs as you with whatever macOS granted the host app. Every server except Maps also tells the model in its instructions to treat app content as information and check with you before acting on it, which lowers risk while never acting as a boundary.

## What each mode allows

A mistyped or blank mode runs as `safe_readonly`, and the health tool reports it in `safety_mode_warning`. A blocked tool returns an error naming the setting to change.

| App | Setting | `safe_readonly` | `safe_manage` adds | `full_access` adds | Default |
| --- | --- | --- | --- | --- | --- |
| Mail | `APPLE_MAIL_MCP_SAFETY_PROFILE` | Read and search | Drafts (including replies and forwards saved as drafts), save attachments to the folder you set, mark, move, delete, archive. **No tool sends** | Send new mail, send replies and forwards directly | `safe_manage` with `uvx` or `pip`, `full_access` in Claude Desktop bundles |
| Messages | `APPLE_MESSAGES_MCP_SAFETY_MODE` | Read history | **Send** messages, replies, and files, mark a conversation as read | Nothing more | `full_access` |
| Calendar | `APPLE_CALENDAR_MCP_SAFETY_MODE` | Read | Create, change, and delete events | Nothing more | `safe_manage` |
| Reminders | `APPLE_REMINDERS_MCP_SAFETY_MODE` | Read | Create, change, and complete reminders, create lists | Delete reminders and lists | `safe_manage` |
| Contacts | `APPLE_CONTACTS_MCP_SAFETY_MODE` | Read and search | Create and change contacts | Delete contacts | `safe_manage` |
| Notes | `APPLE_NOTES_MCP_SAFETY_MODE` | Read and search | Create, change, move, and delete notes and folders | Nothing more | `full_access` |
| Shortcuts | `APPLE_SHORTCUTS_MCP_SAFETY_MODE` | List and view | **Run any shortcut** | Nothing more | `full_access` |
| Files | `APPLE_FILES_MCP_SAFETY_MODE` | List, search, read text, read tags | Create folders, move, rename, tag, open ordinary files and folders, reveal in Finder | Replace text, delete files permanently (`files_delete_path` does not use the Trash), open apps, scripts, disk images, profiles, screen savers, Python files, and link files (`.webloc`, `.url`, and similar) | `safe_manage` |
| System | `APPLE_SYSTEM_MCP_SAFETY_MODE` | Battery, running apps, system settings, app preferences (values whose keys look like secrets are hidden), clipboard | Set clipboard, show notifications, change supported settings | Launch an allowed app or use GUI controls after confirmation | `safe_manage` |
| Maps | none | Search, directions, open Maps | | | |

Apple-Tools-MCP applies each app's mode to its tools, workflows, and undo. Four defaults are wider out of the box because Messages can send, Notes can delete, Shortcuts can run anything, and Claude Desktop bundles let Mail send. They stay that way in 1.x so upgrades do not break existing setups and because Messages has no draft mode. Set every mode to `safe_readonly` to read without changing your apps or folders (the unified server can still save its own preferences), or set Mail to `safe_manage` for drafts you send yourself. Music playback has its own switch, `APPLE_MUSIC_MODE`, which the safety modes do not control; it is off unless set. In Claude Desktop, configure these under Settings > Extensions > the extension > Configure.

```json
"env": {
  "APPLE_MAIL_MCP_SAFETY_PROFILE": "safe_readonly",
  "APPLE_MESSAGES_MCP_SAFETY_MODE": "safe_readonly",
  "APPLE_NOTES_MCP_SAFETY_MODE": "safe_readonly",
  "APPLE_SHORTCUTS_MCP_SAFETY_MODE": "safe_readonly",
  "APPLE_CALENDAR_MCP_SAFETY_MODE": "safe_readonly",
  "APPLE_REMINDERS_MCP_SAFETY_MODE": "safe_readonly",
  "APPLE_CONTACTS_MCP_SAFETY_MODE": "safe_readonly",
  "APPLE_FILES_MCP_SAFETY_MODE": "safe_readonly",
  "APPLE_SYSTEM_MCP_SAFETY_MODE": "safe_readonly"
}
```

## Confirm Mail and Messages actions

Set `APPLE_MAIL_MCP_CONFIRM_ACTIONS=1` to confirm direct email sends and deletes, including sending replies and forwards. Set `APPLE_MESSAGES_MCP_CONFIRM_SENDS=1` to confirm Messages sends, replies, files, and marking a conversation as read. Apple-Tools uses the same settings. Both default to off, `0` turns them off, and a mistyped or blank value keeps confirmation on. In Claude Desktop bundles the settings are "Ask before sending or deleting mail" and "Ask before sending messages". Claude Desktop on Windows [has been reported](https://github.com/anthropics/claude-code/issues/114333) not to let bundled extensions show forms; where a client cannot show forms, turning confirmation on blocks those actions instead of asking. To review mail in any client, set Mail to `safe_manage` and send drafts yourself.

The server shows the action in an MCP form and blocks it if the client cannot show forms. For replies, the form lists the addresses the reply may go to, and Mail leaves it unsent if addressed to anyone else. Long text is cut off with a count of hidden characters. For local attachments, approval covers each file's path, size, and contents, checked again right before sending so a change returns `CONFIRMATION_CHANGED` (a file swapped after that final check would still be sent). This does not apply to forwards, whose confirmation lists only the names of the original message's attachments. Use a client that shows the form, since an auto-approving client or another tool such as a shortcut bypasses this check. A move into a mailbox named Trash, Bin, Deleted Messages, Deleted Items, or Outbox asks too, while any other trash mailbox name is unrecognized and other moves do not ask.

## What the allowlists limit

| Setting | Limit | Default |
| --- | --- | --- |
| `APPLE_FILES_MCP_ALLOWED_ROOTS` | Files tools read and write only inside these folders. An allowed folder itself cannot be moved or deleted | Desktop, Documents, Downloads, iCloud Drive |
| `APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT` | Mail attaches local files only from this folder and saves received attachments only into it, never into hidden folders or `~/Library` below a broader folder. A forward still carries the original message's own attachments | Unset (local attachments off) |
| `APPLE_MESSAGES_MCP_ALLOWED_ROOTS` | Messages sends regular files only from these folders, staged privately before handoff | Unset (attachments off) |
| `APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS` | Shortcut input files and output paths must sit inside these folders, with no hidden segment and outside `~/Library` unless listed (iCloud Drive is allowed). Existing output paths are refused | The Files folders |
| `APPLE_CALENDAR_MCP_ALLOWED_CALENDARS` | Reads and writes only in these calendars | Unset (all calendars) |
| `APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS` | Writes only in these calendars. A write with no resolvable calendar is refused | Unset |
| `APPLE_REMINDERS_MCP_ALLOWED_LISTS` | Reads and writes only in these lists, including new list names and move targets | Unset (all lists) |
| `APPLE_NOTES_MCP_ALLOWED_ACCOUNTS`, `APPLE_NOTES_MCP_ALLOWED_FOLDERS` | Reads and writes only in these accounts and folders | Unset (all) |
| `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS` | Only listed bundle IDs can receive launch or GUI requests, requiring `full_access` and confirmation. Restricted targets stay blocked | Unset (app launch and GUI off) |

Paths are resolved before checking so `..` and symlinks cannot escape an allowed folder, though a link swapped in the instant between checking and handoff is outside coverage. Calendars, lists, accounts, and folders match by name, so two with the same name are treated alike, and a Notes folder allowlist matches a nested folder by its own name.

## Optional media, Home, and Health tools

These tools stay off until configured. Photos (`APPLE_PHOTOS_ENABLED=1`) and Music (`APPLE_MUSIC_MODE`) use macOS Automation on explicit calls, so treat album names, filenames, capture times, and metadata as untrusted text, and use `APPLE_MUSIC_MODE=read` unless you want clients to control playback. Home (`APPLE_HOME_SNAPSHOT`) reads one snapshot written by Home Snapshot into an owner-only Application Support folder, which can reveal household activity. Keep it outside folders the agent can browse, and [remove access](Companions/README.md#remove-access) to delete the saved file. Health (`APPLE_HEALTH_EXPORT`) reads supported metrics from one export independently of Files settings, and repeated calls can read more dates or metrics. Keep the archive outside folders reachable by Files, attachments, or other agents because it can hold sensitive data such as workout routes, and clear the setting and restart to revoke access.

## Streamable HTTP authentication

`stdio` is the default transport and has no network exposure. To enable Streamable HTTP, set `APPLE_<DOMAIN>_MCP_TRANSPORT=streamable-http` with matching `_HOST` and `_PORT` variables. HTTP binds only to loopback (`127.0.0.1`, `::1`, or `localhost`), refuses network or wildcard binds, requires a bearer token before creating or serving a session, and rejects foreign `Host` headers and foreign or `null` `Origin` headers to stop ordinary websites and DNS rebinding. Prefer `stdio`, and never expose HTTP through a tunnel or public proxy.

On first start, each HTTP server writes a `0600` token file at `~/.apple-mcps/http/APPLE_<DOMAIN>_MCP.token` inside a `0700` folder and reuses it on restart. Send `Authorization: Bearer <token>` on every HTTP request, or pass your own token (at least 32 random bytes, such as `openssl rand -hex 32`) in `APPLE_<DOMAIN>_MCP_HTTP_TOKEN`. Leaving `APPLE_<DOMAIN>_MCP_HTTP_AUTH=1` stays valid, while `0` refuses to start. `stdio` ignores these settings. Keep `~/.apple-mcps/http` outside anything exposed through Files tools. For Codex, run `export APPLE_TOOLS_BEARER_TOKEN="$(cat ~/.apple-mcps/http/APPLE_AGENT_MCP.token)"` in the launch shell and add this to `~/.codex/config.toml` (see the [Codex MCP configuration reference](https://learn.chatgpt.com/docs/extend/mcp?surface=cli#streamable-http-servers)):

```toml
[mcp_servers.apple_tools]
url = "http://127.0.0.1:8000/mcp"
bearer_token_env_var = "APPLE_TOOLS_BEARER_TOKEN"
```

## What this does not prevent

- **Reading is never limited by modes.** In every mode the agent can read mail, messages, notes, contacts, the clipboard, and files in allowed folders. Read text can ask it to read more, and other client tools such as a browser or another MCP server can send that data out.
- **Injected instructions share your reach inside a mode.** Where a mode allows sending, deleting, or running things, the server asks directly only when confirmation is enabled (plus prompts such as repeating calendar event scope) and the client supports forms. Keep your client's own tool approval enabled for write tools (read-only tools are marked read-only).
- **Some allowed actions run code.** `shortcuts_run_shortcut` runs whatever the shortcut does, including shell scripts and reads or writes anywhere its actions point. `system_open_application` opens an allowed app in a [supported install folder](AppleSystem-MCP/README.md#application-lookup) after confirming its path, and listing menus brings that app to the front.
- **Finder aliases can open an app.** Files launch checks follow symlinks and do not resolve Finder aliases.
- **Mail's Outbox is only partly covered.** Below `full_access` no tool sends and moves into `Outbox` are refused, though the check matches only the English name and whether Mail sends a moved message has not been tested against Mail.
- **Local execution does not keep data private.** Your client may send tool results to its model provider, and Apple apps may sync via iCloud or another account.
- **Other software running as you is outside the model.** Another process running as your user account can read `~/.apple-mcps/http` or client config unless you pass a separate `APPLE_<DOMAIN>_MCP_HTTP_TOKEN`. Saved defaults and the last 100 actions live in `~/.apple-tools-mcp` (owner-only since 1.1.8, older files keep old permissions until rewritten). History stores summaries, IDs, and list, folder, mailbox, or account names (including recipients, subjects, and titles), omitting message and note bodies since 1.2.0 and stripping them on the next write. Unified tools can update saved defaults in any mode, though defaults only steer actions the app's mode allows.
- **macOS permissions belong to the host app.** Automation, Full Disk Access, and similar grants cover everything the host app runs. Calendar, Reminders, and Contacts helpers build into `~/.apple-mcps/build` and can hold their own grant.

## How releases reach you

`uvx` can pick up a new release the next time your AI app starts, without asking you, so a release is code that runs with your permissions. To stay on a version you have reviewed, pin it in your client config, such as `uvx apple-tools-mcp@1.3.0`. Releases build in GitHub Actions from a tagged commit with every workflow action pinned to a commit, sibling packages are pinned to the exact release version (`==X.Y.Z`), nothing is published until every file is attested, and PyPI publishes through trusted publishing with no stored upload token.

Releases use GitHub and Sigstore attestations with classical signatures, SHA-256 hashes are listed in `SHA256SUMS`, and the servers make no network calls except Maps (which sends searches and directions to Apple through MapKit). Check downloaded files with `gh attestation verify` using [post-release verification](docs/publishing.md#post-release-verification) (releases before 1.1.11 have no attestations).

## How the claims are checked

CI runs `tests/test_security_boundaries.py` for each server with a safety mode, the unified server, and shared HTTP code on macOS and Linux using fake app bridges. Per-server tests read the live tool list so any unclassified tool fails CI, blocked calls must return an error without calling the bridge, and path tests cover `..`, symlinks, and the allowed root itself. Fake bridges cannot verify live app behavior, including how Mail, Messages, and Shortcuts behave in scripting or the Outbox case.

## Report a vulnerability

Do not open a public issue for a suspected security problem. Use [private vulnerability reporting](https://github.com/JonathanRReed/Apple-MCPs/security/advisories/new) and include the affected server, steps to reproduce, safety mode and settings, and what an attacker needs first (local access, a macOS permission, a malicious MCP client, or only sending an email or message). The latest release and `main` get security fixes, aiming for a quick reply, reproduction, a fix in a release, and optional changelog credit.
