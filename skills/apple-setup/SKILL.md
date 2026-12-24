---
name: apple-setup
description: Use when the user wants to install or connect Apple Tools, asks "is it working", hits "permission denied" or missing app access, has an app the assistant cannot read, or wants to change what the assistant may do.
---

# Apple Setup

Run `uvx apple-tools-mcp setup` in a terminal to connect the Apple Tools MCP server to an AI app and walk through macOS permissions.

## Terminal commands and access levels

- `uvx apple-tools-mcp doctor` is read-only, opens no apps, and triggers no prompts. Exit 0 means usable, exit 1 means something needs fixing, and `--json` prints structured output.
- `uvx apple-tools-mcp setup` asks which AI app to connect, what access level to allow, and each macOS permission. Without an interactive terminal it needs `--client`, `--access`, and either `--yes` or `--dry-run`, or it exits with code 2.
- Ask the user to pick the access level and never choose it for them. Prefer having the user run `setup` themselves because macOS prompts require a person.

| Level | Settings |
| --- | --- |
| `read` | Every app set to `safe_readonly` |
| `drafts` | `safe_manage` for most apps, `safe_readonly` for Messages and Shortcuts (no sending or shortcuts, still allows deleting mail, events, and notes) |
| `full` | Every app set to `full_access` |

- `--yes` keeps any stricter settings already in the config.

## Checking permissions inside a session

- `apple_health` opens no apps, so a healthy result for Mail or Notes does not prove access, and Messages reports `not_probed` or `unknown`.
- Run one small read per app the user wants, and only those apps.
- On a permission error, call `apple_permission_guide(domain)`, pass the steps to the user, wait for them to finish, then call `apple_recheck_permissions`.

## How macOS scopes permissions

- Mail, Notes, and Messages use Automation permission held by the app running the server. Access granted to a terminal does not carry over to Claude Desktop.
- Calendar, Reminders, and Contacts permission is held by the host app or by the named helper (`Apple Calendar MCP Helper`, `Apple Reminders MCP Helper`, `Apple Contacts MCP Helper`).
- Reading Messages history needs Full Disk Access, which macOS never prompts for. Tell the user it gives that host app access to all of their files and offer to skip it.
- Claude Desktop may appear in macOS permission lists under the name `uv`.
- Calendar, Reminders, Contacts, Maps, and System build small Swift helpers on first use. If a build fails, tell the user to run `xcode-select --install`.

## Limits

- Leave safety modes, allowlists, and confirmation settings unchanged unless the user asks for that change. Never run `tccutil`.
- After any config change, tell the user to restart their AI app.
