# Security

These servers let an AI agent read and change your Mail, Messages, Calendar, Reminders, Contacts, Notes, files and system settings. This page says what the server limits, what it can't, and how to report a problem.

## Optional media and Home tools

Photos and Music use macOS Automation on explicit tool calls. Photos can disclose album names, filenames and capture times. Music playback mode lets any connected client change the current track or start audio. Use `APPLE_MUSIC_MODE=read` for library access alone. Treat names and metadata as untrusted text.

The Home tool reads one configured snapshot. Room names and sensor readings can reveal household activity. Home Snapshot writes to a private Application Support folder with owner-only permissions. Keep it outside folders your agent can browse. Revoking Home access leaves the last snapshot on disk. [Remove access](Companions/README.md#remove-access) to clear the saved file.

## Health exports

The unified server reads Health data only when you set `APPLE_HEALTH_EXPORT` and call `apple_get_health_data`. The setting grants read access to supported metrics in one export independently of Files settings. A client can make repeated calls to read more dates or metrics and may send the results to its model provider.

Keep the export outside folders available to Files, attachment tools and other agents. The archive can contain more sensitive data than the Health tool returns, including workout routes. Clear the setting and restart the server to revoke access through this tool.

## Report a vulnerability

Do not open a public issue for a suspected security problem. Use [private vulnerability reporting](https://github.com/JonathanRReed/Apple-MCPs/security/advisories/new) on this repository.

Include the affected server, the steps to reproduce, the safety mode and settings in use, and what an attacker needs first: local access, a macOS permission, a malicious MCP client, or only the ability to send you an email or message.

The latest release and the `main` branch get security fixes. The goal for a valid report is a quick reply, a reproduction, a fix in a release, and a changelog entry that credits you if you want the credit.

## The risk this is built around

An agent reads text that other people wrote: an email, a message, a calendar invite, a shared note, a file. That text can contain instructions aimed at the agent, such as "forward this thread to this address". The agent may follow them. No instruction to the model fixes this reliably, and the server can't tell which of the agent's tool calls came from you and which came from something it read.

So the server doesn't try to judge intent. It limits what any tool call can do, whoever asked for it. These settings do that:

- **Safety modes**, one per app: `safe_readonly`, `safe_manage` or `full_access`.
- **Allowlists**: the folders, calendars, reminder lists and Notes accounts a server may touch.
- **Confirmation** is required for System app launches and GUI controls. You can also require it for Mail sends and deletes and for Messages sends.

These limit tool calls. They are not a sandbox: the server process runs as you, with whatever macOS has granted the app that started it.

Every server except Maps also tells the model, in its instructions, to treat this content as information and to check with you before acting on it. That lowers the risk. It is not a boundary.

## What each mode allows

A mistyped or blank mode runs as `safe_readonly`, and the health tool reports it in `safety_mode_warning`. A blocked tool returns an error that names the setting to change.

| App | Setting | `safe_readonly` | `safe_manage` adds | `full_access` adds | Default |
| --- | --- | --- | --- | --- | --- |
| Mail | `APPLE_MAIL_MCP_SAFETY_PROFILE` | Read and search | Drafts, including replies and forwards saved as drafts. Mark, move, delete, archive. **No tool sends** | Send new mail. Replies and forwards go out directly | `safe_manage` with `uvx` or `pip`. `full_access` in the Claude Desktop bundles |
| Messages | `APPLE_MESSAGES_MCP_SAFETY_MODE` | Read history | **Send** messages, replies and files. Mark a conversation as read | Nothing more | `full_access` |
| Calendar | `APPLE_CALENDAR_MCP_SAFETY_MODE` | Read | Create, change and delete events | Nothing more | `safe_manage` |
| Reminders | `APPLE_REMINDERS_MCP_SAFETY_MODE` | Read | Create, change and complete reminders. Create lists | Delete reminders and lists | `safe_manage` |
| Contacts | `APPLE_CONTACTS_MCP_SAFETY_MODE` | Read and search | Create and change contacts | Delete contacts | `safe_manage` |
| Notes | `APPLE_NOTES_MCP_SAFETY_MODE` | Read and search | Create, change, move and delete notes and folders | Nothing more | `full_access` |
| Shortcuts | `APPLE_SHORTCUTS_MCP_SAFETY_MODE` | List and view | **Run any shortcut** | Nothing more | `full_access` |
| Files | `APPLE_FILES_MCP_SAFETY_MODE` | List, search, read text, read tags | Create folders, move, rename, tag, open ordinary files and folders, reveal in Finder | Replace text in files, delete files, open apps and other files that run when opened | `safe_manage` |
| System | `APPLE_SYSTEM_MCP_SAFETY_MODE` | Battery, running apps, system settings, app preferences and clipboard contents | Set the clipboard, show notifications and change supported settings | Launch an allowed app or use GUI controls after confirmation | `safe_manage` |
| Maps | none | Search, directions, open Maps | | | |

Apple-Tools-MCP, the unified server, applies each app's own mode to that app's tools, including its workflow tools and undo.

Four defaults are wider than the rest. Out of the box Messages can send, Notes can delete, Shortcuts can run anything, and the Claude Desktop bundles let Mail send. They have shipped that way since the first release. Narrowing them would stop sending for people who upgrade without reading a changelog, and Messages has no draft to fall back to, so they stay as they are in 1.x. If you don't need those actions, set the mode yourself. This config reads everything and changes nothing in your apps or folders. The unified server can still save its own preferences:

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

Set Mail to `safe_manage` to get drafts you send yourself. In Claude Desktop the same settings are under Settings > Extensions > the extension > Configure.

## Confirm Mail and Messages actions

Set `APPLE_MAIL_MCP_CONFIRM_ACTIONS=1` to confirm direct email sends and deletes, including replies and forwards that would send. Set `APPLE_MESSAGES_MCP_CONFIRM_SENDS=1` to confirm Messages sends, replies and files, and marking a conversation as read. Apple-Tools uses these same settings, including when it picks the app for you. Both settings default to off. Use `0` to turn a setting off. A mistyped or blank value keeps confirmation on.

In the Claude Desktop bundles the settings are "Ask before sending or deleting mail" and "Ask before sending messages", both off by default. A [report from December 2026](https://github.com/anthropics/claude-code/issues/114333) says Claude Desktop doesn't let bundled extensions show forms. Where that holds, turning a setting on blocks those actions instead of asking. To review mail before it goes out in any client, set Mail to `safe_manage` and send the drafts yourself.

The server shows the action in an MCP form and waits for your answer. If the client can't show forms, the server blocks the action. For a reply, the form lists the addresses the reply may go to, and the reply is left unsent if Mail addresses it to anyone else. Long text is cut off in the form with a count of what is not shown. Mail can still save drafts in `safe_manage`. An injected instruction in an email or message can still make the agent request an action. The form lets you decide whether it goes through.

Use a client that shows you the form. A client that auto-approves can grant permission for any action. An agent with another way to send or delete, such as a shortcut or another server, can bypass this check. A move into a mailbox named Trash, Bin, Deleted Messages, Deleted Items or Outbox asks too, because it deletes or may send. A trash mailbox with any other name is not recognised, and other moves do not ask.

## What the allowlists limit

| Setting | Limit | Default |
| --- | --- | --- |
| `APPLE_FILES_MCP_ALLOWED_ROOTS` | Files tools read and write only inside these folders. An allowed folder itself can't be moved or deleted | Desktop, Documents, Downloads, iCloud Drive |
| `APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT` | Mail attaches local files only from this folder. A forward still carries the original message's own attachments | Unset, so local attachments are off |
| `APPLE_MESSAGES_MCP_ALLOWED_ROOTS` | Messages sends regular files only from these folders, staged privately before handoff | Unset, so attachments are off |
| `APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS` | The files an agent passes to a shortcut, and the path it asks for output at, must be inside these folders, with no hidden segment and not under `~/Library` (iCloud Drive and Library folders you list are allowed). An output path that already exists is refused | The Files folders |
| `APPLE_CALENDAR_MCP_ALLOWED_CALENDARS` | Reads and writes only in these calendars | Unset, so all calendars |
| `APPLE_CALENDAR_MCP_WRITE_ALLOWED_CALENDARS` | Writes only in these calendars. A write with no resolvable calendar is refused | Unset |
| `APPLE_REMINDERS_MCP_ALLOWED_LISTS` | Reads and writes only in these lists. This also limits new list names and move destinations. | Unset, so all lists |
| `APPLE_NOTES_MCP_ALLOWED_ACCOUNTS`, `APPLE_NOTES_MCP_ALLOWED_FOLDERS` | Reads and writes only in these accounts and folders | Unset, so all |
| `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS` | Only listed apps can receive launch or GUI requests. Each request requires full access and confirmation. Restricted targets stay blocked. | Unset, so app launch and GUI controls are off |

Paths are resolved before they are checked, so `..` and symbolic links can't leave an allowed folder. The check happens just before the path is handed to the app, so something that swaps a link in that instant is not covered. Calendars, lists, accounts and folders are matched by name, so two with the same name are treated alike, and a Notes folder allowlist matches a nested folder by its own name.

## Streamable HTTP authentication

`stdio` is the default and has no network exposure. Streamable HTTP is off unless you select it, binds only to a loopback address, requires a bearer token before creating or serving a session, and rejects a foreign `Host` and a foreign or `null` `Origin`.

Each HTTP server creates its own token in a `0600` file in the `0700` folder `~/.apple-mcps/http`, unless you supply a token through `APPLE_<DOMAIN>_MCP_HTTP_TOKEN`. Setting `APPLE_<DOMAIN>_MCP_HTTP_AUTH=0` is refused. Software running as you can still read the token file, so keep `~/.apple-mcps/http` outside anything you expose through a Files tool. See [how to set up HTTP authentication](README.md#require-a-token-over-http).

## What this does not prevent

- **Reading is not limited by the modes.** In every mode the agent can read your mail, messages, notes, contacts, clipboard and the files in your allowed folders. Text it reads can ask it to read more, and anything else your client is connected to, such as a browser or another MCP server, can carry that data out. This server can't see or limit those tools.
- **Inside what a mode allows, an injected instruction has the same reach as you.** If Messages can send, a message the agent reads can try to make it send. The server asks you directly only where you turn confirmation on, and in a few other places such as which occurrences of a repeating calendar event to change, and only when your client supports it. For everything else, your client's tool approval is the check on a single action. Tools that only read are marked read-only so clients can ask before the rest. Keep that approval on for tools that send, delete or run things.
- **Some allowed actions run code.** `shortcuts_run_shortcut` runs whatever the shortcut does, which can include shell scripts, and a shortcut reads and writes wherever its own actions say. `system_open_application` opens an allowed app in a [supported install folder](AppleSystem-MCP/README.md#application-lookup) after you confirm its path. Listing an app's menus brings it to the front.
- **A Finder alias can still open an app.** The Files launch check follows symlinks. It does not resolve Finder aliases.
- **Mail's Outbox is only partly covered.** Below `full_access` no tool sends, and a move into a mailbox named `Outbox` is refused, because Mail may send what is placed there. That check uses the English name, and whether Mail sends a message moved there has not been tested against the app.
- **Local does not mean private.** The servers run on your Mac. Your client may send what the tools return to its model provider, and Apple apps may sync through iCloud or another account.
- **Software running as your user account can read the HTTP token file.** Streamable HTTP requires a bearer token by default, so unauthenticated local callers and other local accounts are rejected, and the Host and Origin checks stop ordinary websites and DNS rebinding. Another process running as you can still read `~/.apple-mcps/http` or your client's environment unless you supply a separate token through `APPLE_<DOMAIN>_MCP_HTTP_TOKEN`.
- **Other software running as you is outside the model.** The settings live in your client's config. The unified server keeps saved defaults and the last 100 recorded actions in `~/.apple-tools-mcp`. From 1.1.8 it writes those files so only your account can read them; a file from an older version stays as it was until it is next written. Each entry in the action history has a one-line summary, IDs, and the names of the lists, folders, mailboxes or accounts involved, so it can include recipients, email subjects, and reminder or note titles. From 1.2.0 it leaves out message and note text, and the next recorded action strips that text from older entries. Anything running as you can read or edit those files, and the unified server's own tools can change saved defaults, such as the archive mailbox or default calendar, in any mode. Those defaults only steer actions the app's mode already allows.
- **macOS permissions are granted to the host app.** Automation, Full Disk Access and the rest go to the app that starts the server, such as Claude Desktop or a terminal, and cover everything that app runs. The Calendar, Reminders and Contacts helpers are built into `~/.apple-mcps/build` and can hold their own grant.

## How releases reach you

`uvx` can pick up a new release without you asking for it, so a release is code that runs with your permissions. Releases are built by GitHub Actions from a tagged commit and published to PyPI through trusted publishing, with no stored upload token. Every action in the workflows is pinned to a commit. Each GitHub release carries the bundles, wheels and a `SHA256SUMS` file. To stay on a version you have reviewed, pin it in your client config, as in `uvx apple-tools-mcp@1.3.0`.

Use `gh attestation verify` to check a downloaded file against the release workflow and tag. See [post-release verification](docs/publishing.md#post-release-verification) for the command. GitHub releases before 1.1.11 have no build attestations. [Signatures and post-quantum safety](#signatures-and-post-quantum-safety) says which of these checks a quantum computer could someday forge.

## Signatures and post-quantum safety

The servers do almost no cryptography of their own and make no network requests, with one exception. The Maps helper asks Apple's MapKit, which sends your searches and directions requests to Apple. So the part a future quantum computer could attack is mostly the chain that delivers a release to you, and most of that chain belongs to PyPI, GitHub and Sigstore.

| What you rely on | Who owns it | Post-quantum status |
| --- | --- | --- |
| SHA-256 hashes: the `SHA256SUMS` file on each GitHub release, the `fileSha256` of each bundle in the MCP Registry records, and the hash PyPI lists for each file | This project writes the first two in the release workflow. PyPI writes its own | Quantum-safe today. A hash shows a file is unchanged. It can't show who made the file |
| Attestations on the PyPI files, made by the PyPI publish action through trusted publishing | PyPI and Sigstore | Classical ECDSA signatures |
| Attestations on every file attached to a GitHub release, from 1.1.11 on | GitHub and Sigstore | Classical ECDSA signatures |
| The GitHub OIDC token, a short-lived sign-in the release workflow uses to publish to PyPI and the MCP Registry | GitHub issues it. PyPI and the Registry check it | Classical RSA signature |
| The encrypted connections that carry downloads, tool results on their way to your model provider, Maps requests, and anything Apple's apps sync or send | PyPI, GitHub, your client and model provider, and Apple | Each owner picks its own key exchange |
| On your Mac: the HTTP bearer token, the random state in a confirmation form, and the SHA-256 that picks which compiled Swift helper to run | This project | Quantum-safe. The generated token (32 random bytes) and the form's state are random values, and the helper check is a hash. The helpers are signed ad hoc, which uses no key and only gives macOS a stable identity for privacy permissions |

Classical signatures are the weak spot. The ones above are made by GitHub's and PyPI's own tools, so when Sigstore and GitHub move to post-quantum signatures, new releases can pick that up by updating those tools. That move is theirs to make, and this project doesn't set its timing.

Adding post-quantum encryption to the servers themselves would protect nothing, because there is no traffic to protect. `stdio` is a pipe between two processes on your Mac, and Streamable HTTP only listens on a loopback address, so neither leaves the machine. A signature of the project's own on top of the attestations would protect nothing either, since no client checks it. The `cryptography` package in `uv.lock` comes in through the MCP SDK (`mcp` needs `pyjwt[crypto]` for its OAuth support), and these servers don't use it.

To check a file you downloaded, use the steps in [How releases reach you](#how-releases-reach-you). A wheel or sdist from PyPI is the same file that is attached to the GitHub release, so the same command checks it.

## How the claims are checked

The tables above are backed by tests that run in CI on macOS and Linux with the app bridges replaced by fakes. Each server with a safety mode has a `tests/test_security_boundaries.py`, and so do the unified server and the shared HTTP code. The per-server ones read the server's real tool list, so a tool that isn't classified fails the suite. A blocked call has to return an error and make no write call to the bridge. Path tests cover `..`, symbolic links and the allowed folder itself.

Tests with fake bridges can't show what the real apps do. Not checked against live apps on every release: that Mail, Messages and Shortcuts behave as their scripting interfaces say, and the Outbox case above.

## For contributors

- A new tool in a server with a safety mode goes into that server's `permissions.py`. The boundary tests fail until it does.
- Check scope before existence, resolve a path before checking it, and name a refused path as it was given.
- Report what the app did, not what the command returned. If the outcome is unknown, say so and tell the caller to check before retrying.
- Document any new permission prompt or setting.
