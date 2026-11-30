# Security

These servers let an AI agent read and change your Mail, Messages, Calendar, Reminders, Contacts, Notes, files and system settings. This page says what the server limits, what it can't, and how to report a problem.

## Report a vulnerability

Do not open a public issue for a suspected security problem. Use [private vulnerability reporting](https://github.com/JonathanRReed/Apple-MCPs/security/advisories/new) on this repository.

Include the affected server, the steps to reproduce, the safety mode and settings in use, and what an attacker needs first: local access, a macOS permission, a malicious MCP client, or only the ability to send you an email or message.

The latest release and the `main` branch get security fixes. The goal for a valid report is a quick reply, a reproduction, a fix in a release, and a changelog entry that credits you if you want the credit.

## The risk this is built around

An agent reads text that other people wrote: an email, a message, a calendar invite, a shared note, a file. That text can contain instructions aimed at the agent, such as "forward this thread to this address". The agent may follow them. No instruction to the model fixes this reliably, and the server can't tell which of the agent's tool calls came from you and which came from something it read.

So the server doesn't try to judge intent. It limits what any tool call can do, whoever asked for it. Two settings do that:

- **Safety modes**, one per app: `safe_readonly`, `safe_manage` or `full_access`.
- **Allowlists**: the folders, calendars, reminder lists and Notes accounts a server may touch.

Every server except Maps also tells the model, in its instructions, to treat this content as information and to check with you before acting on it. That lowers the risk. It is not a boundary.

## What each mode allows

A mistyped or blank mode runs as `safe_readonly`, and the health tool reports it in `safety_mode_warning`. A blocked tool returns an error that names the setting to change.

| App | Setting | `safe_readonly` | `safe_manage` adds | `full_access` adds | Default |
| --- | --- | --- | --- | --- | --- |
| Mail | `APPLE_MAIL_MCP_SAFETY_PROFILE` | Read and search | Drafts, including replies and forwards saved as drafts. Mark, move, delete, archive. **Sends nothing** | Send new mail. Replies and forwards go out directly | `safe_manage` |
| Messages | `APPLE_MESSAGES_MCP_SAFETY_MODE` | Read history | **Send** messages, replies and files | Nothing more | `full_access` |
| Calendar | `APPLE_CALENDAR_MCP_SAFETY_MODE` | Read | Create, change and delete events | Nothing more | `safe_manage` |
| Reminders | `APPLE_REMINDERS_MCP_SAFETY_MODE` | Read | Create, change and complete reminders. Create lists | Delete reminders and lists | `safe_manage` |
| Contacts | `APPLE_CONTACTS_MCP_SAFETY_MODE` | Read and search | Create and change contacts | Delete contacts | `safe_manage` |
| Notes | `APPLE_NOTES_MCP_SAFETY_MODE` | Read and search | Create, change, move and delete notes and folders | Nothing more | `full_access` |
| Shortcuts | `APPLE_SHORTCUTS_MCP_SAFETY_MODE` | List and view | **Run any shortcut** | Nothing more | `full_access` |
| Files | `APPLE_FILES_MCP_SAFETY_MODE` | List, search, read text, read tags | Create folders, move, rename, tag, open, reveal in Finder | Delete | `safe_manage` |
| System | `APPLE_SYSTEM_MCP_SAFETY_MODE` | Battery, running apps, settings, **clipboard contents** | Set the clipboard, show notifications, open apps, change appearance, Finder, Dock and accessibility settings, GUI input to allowed apps | Nothing more | `safe_manage` |
| Maps | none | Search, directions, open Maps | | | |

Apple-Tools-MCP, the unified server, applies each app's own mode to that app's tools, including its workflow tools and undo.

Three defaults are wider than the rest. Messages can send, Notes can delete, and Shortcuts can run anything, without you changing a setting. They have shipped that way since the first release, and narrowing them would break sending for people who upgrade without reading a changelog, so they stay as they are in 1.x. If you don't need those actions, set the mode yourself. This config reads everything and writes nothing except Mail drafts:

```json
"env": {
  "APPLE_MAIL_MCP_SAFETY_PROFILE": "safe_manage",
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

## What the allowlists limit

| Setting | Limit | Default |
| --- | --- | --- |
| `APPLE_FILES_MCP_ALLOWED_ROOTS` | Files tools read and write only inside these folders. An allowed folder itself can't be moved or deleted | Desktop, Documents, Downloads, iCloud Drive |
| `APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT` | Mail attaches files only from this folder | Unset, so attachments are off |
| `APPLE_MESSAGES_MCP_ALLOWED_ROOTS` | Messages sends files only from these folders | The Files folders |
| `APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS` | A shortcut gets input files from, and writes output to, only these folders | The Files folders |
| `APPLE_CALENDAR_MCP_ALLOWED_CALENDARS` | Reads and writes only in these calendars | Unset, so all calendars |
| `APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS` | Writes only in these calendars. A write with no resolvable calendar is refused | Unset |
| `APPLE_REMINDERS_MCP_ALLOWED_LISTS` | Reads and writes only in these lists | Unset, so all lists |
| `APPLE_NOTES_MCP_ALLOWED_ACCOUNTS`, `APPLE_NOTES_MCP_ALLOWED_FOLDERS` | Reads and writes only in these accounts and folders | Unset, so all |
| `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS` | GUI input, meaning keys, typing, clicks and menus, goes only to these apps. Terminal apps are always refused | Unset, so GUI input is off |

Paths are resolved before they are checked, so `..` and symbolic links can't leave an allowed folder. Calendars, lists, accounts and folders are matched by name, so two with the same name are treated alike, and a Notes folder allowlist matches a nested folder by its own name.

## What this does not prevent

- **Reading is not limited by the modes.** In every mode the agent can read your mail, messages, notes, contacts, clipboard and the files in your allowed folders. Text it reads can ask it to read more, and anything else your client is connected to, such as a browser or another MCP server, can carry that data out. This server can't see or limit those tools.
- **Inside what a mode allows, an injected instruction has the same reach as you.** If Messages can send, a message the agent reads can try to make it send. The server asks you directly in only one case, and only when your client supports it: which occurrences of a repeating calendar event to change. For everything else, your client's tool approval is the check on a single action. Every tool is marked read-only or not so clients can ask before writes. Keep that approval on for tools that send, delete or run things.
- **Some allowed actions run code.** `shortcuts_run_shortcut` runs whatever the shortcut does, which can include shell scripts. In `safe_manage`, `files_open_path` opens a file with its default app, and for an app or a script inside an allowed folder that means running it. `system_open_application` opens any installed app.
- **Local does not mean private.** The servers run on your Mac. Your client may send what the tools return to its model provider, and Apple apps may sync through iCloud or another account.
- **Streamable HTTP has no authentication.** It is off by default. It binds only to `127.0.0.1`, `::1` or `localhost`, and rejects a foreign `Host` and a foreign or `null` `Origin`, which stops ordinary websites and DNS rebinding. A page served from `localhost` or `127.0.0.1` is accepted, and any program or user account on the same Mac can call the tools while it runs. `stdio`, the default, has no such exposure.
- **Other software running as you is outside the model.** The settings live in your client's config, and the unified server keeps preferences and an action history in `~/.apple-tools-mcp`. Anything that can edit those files can change the modes or the saved defaults. The unified server's own tools can also change saved defaults, such as the archive mailbox or default calendar, in any mode. Those defaults only steer actions the app's mode already allows.
- **macOS permissions are granted to the host app.** Automation, Full Disk Access and the rest go to the app that starts the server, such as Claude Desktop or a terminal, and cover everything that app runs.

## How the claims are checked

The tables above are backed by tests that run in CI on macOS and Linux with the app bridges replaced by fakes. Each server has a `tests/test_security_boundaries.py`. It reads the server's real tool list, so a new tool that isn't classified fails the suite. A blocked call has to return an error and also never reach the bridge. Path tests cover `..`, symbolic links and the allowed folder itself.

Tests with fake bridges can't show what the real apps do. Not checked against live apps on every release: that Mail, Messages and Shortcuts behave as their scripting interfaces say, and whether moving a message into Mail's Outbox in `safe_manage` makes Mail send it. Treat that last one as open.

## For contributors

- Add every new tool to the server's `permissions.py`. The boundary tests fail until you do.
- Check scope before existence, and resolve a path before checking it.
- Report what the app did, not what the command returned. If the outcome is unknown, say so and tell the caller to check before retrying.
- Document any new permission prompt or setting.
