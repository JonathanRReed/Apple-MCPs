# Apple-MCPs

English | [简体中文](docs/i18n/README.zh-CN.md) | [हिन्दी](docs/i18n/README.hi.md) | [Español](docs/i18n/README.es.md) | [العربية](docs/i18n/README.ar.md)

![CI](https://github.com/JonathanRReed/Apple-MCPs/actions/workflows/ci.yml/badge.svg)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-000000?logo=apple&logoColor=white)

MCP servers that let an AI app use Apple apps on your Mac, covering ten apps through one unified server ([Apple-Tools-MCP](Apple-Tools-MCP/README.md)). Runs on macOS only, under the [MIT license](LICENSE).

## Things you can ask

- "Find a free hour on Thursday and draft a reply to Maya offering it."
- "What needs my attention this morning?"
- "Remind me at five to call the dentist."

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), Xcode Command Line Tools (`xcode-select --install`), and Python 3.11 or later. Run one command to connect Claude Code, Codex, Claude Desktop, or Cursor, or to print JSON for another app:

```bash
uvx apple-tools-mcp setup
```

`setup` asks how much access to give, shows the change before saving it, and walks through macOS permissions. It offers three access levels:

- `read` lets the assistant read without changing anything in your apps.
- `drafts` lets it draft mail and edit items while blocking sent mail, sent messages, and Shortcuts (it can still delete mail, events, and notes).
- `full` lets it send, change, delete, and run any shortcut.

If you would rather have your AI app guide you, install the optional plugin and ask it to set up Apple Tools. The plugin holds one skill, for setup and permissions, and `setup` still connects the server.

- Claude Code: `/plugin install apple-tools --marketplace JonathanRReed/Apple-MCPs`
- Codex: `codex plugin marketplace add JonathanRReed/Apple-MCPs` then `codex plugin add apple-tools@apple-mcps`

<details>
<summary>Connect by hand</summary>

```bash
claude mcp add --transport stdio --scope user apple-tools -- uvx apple-tools-mcp
codex mcp add apple-tools -- uvx apple-tools-mcp
```

```json
{
  "mcpServers": {
    "apple-tools": {
      "command": "uvx",
      "args": ["apple-tools-mcp"]
    }
  }
}
```

</details>

For Claude Desktop without a terminal, download the `.mcpb` bundle from [Releases](https://github.com/JonathanRReed/Apple-MCPs/releases), double-click it, and adjust settings under Settings > Extensions > Apple Tools > Configure. Use either the bundle or `setup`, since both together list every tool twice.

To update later, restart your AI app. `uvx` picks up a new release by itself within about ten minutes. To stay on one version, use `apple-tools-mcp@1.4.0` in the config instead of `apple-tools-mcp`.

## First run and permissions

macOS asks the first time a tool touches an app, and only you can approve it. Mail, Notes, and Messages permission belongs to the app running the server, so another AI app will ask again. Calendar, Reminders, and Contacts may ask under a helper name such as Apple Calendar MCP Helper. Message history needs Full Disk Access, which macOS never asks for and you can skip if you do not need history. Run `uvx apple-tools-mcp doctor` any time to check your Mac and settings without changing anything.

## What it can do without asking you

If you connect by hand and leave the defaults alone, Messages can send, Notes can delete, and Shortcuts can run any shortcut. Calendar, Mail, Reminders, Contacts, Files, and System can change things too. Mail saves drafts and cannot send by default, though it can still delete. The Claude Desktop bundles also let Mail send by default.

You can turn on confirmation prompts for Mail and Messages, though they are off by default and need an AI app that can show MCP forms. Safety modes limit changes and never limit reading. Everything the server reads goes to your AI app, which may send it to its model provider. See [SECURITY.md](SECURITY.md) for the full table.

## Apps

| App | What it does | macOS access |
| --- | --- | --- |
| [Mail](AppleMail-MCP/README.md) | Search, read, draft, send, move, delete, save attachments | Automation |
| [Calendar](Apple-Calendar-MCP/README.md) | Read, create, update, delete events, find free time | Calendars |
| [Reminders](AppleReminders-MCP/README.md) | Read, create, update, complete, delete reminders and lists | Reminders |
| [Messages](AppleMessages-MCP/README.md) | Read history, send messages and files, mark as read | Automation, Full Disk Access for history and sending files |
| [Contacts](AppleContacts-MCP/README.md) | Search, find duplicates, create, update, delete contacts | Contacts |
| [Notes](AppleNotes-MCP/README.md) | Search, read, create, update, move, delete notes and folders | Automation |
| [Shortcuts](AppleShortcuts-MCP/README.md) | List, view, and run shortcuts | Usually none |
| [Files](AppleFiles-MCP/README.md) | List, search, read, move, tag, edit, and open files | Desktop, Documents, Downloads, and iCloud Drive by default |
| [System](AppleSystem-MCP/README.md) | Mac info, clipboard, settings, notifications, allowed app GUI | Accessibility or Automation for some actions |
| [Maps](AppleMaps-MCP/README.md) | Search places, get directions, open Apple Maps | None |

Five servers build small Swift helpers on first use (Calendar, Reminders, Contacts, Maps, and System). Optional tools stay off until configured, covering [Photos, Music, and Home snapshots](Apple-Tools-MCP/README.md#photos-music-and-home) and [Apple Health exports](Apple-Tools-MCP/README.md#apple-health-and-fitness).

## One app only, or a shorter tool list

Each app also ships as its own package, such as `uvx apple-mcp-mail`, with the exact package name in its README. If your AI app loads every tool into context, set `APPLE_AGENT_MCP_TOOL_LIST=search` or app names such as `calendar,mail`. Unlisted tools can still be called by name, so this shortens the list and is never a safety setting.

## Require a token over HTTP

`stdio` is the default transport and needs no token. Streamable HTTP listens only on loopback on this Mac and always requires a bearer token. See [Streamable HTTP authentication](SECURITY.md#streamable-http-authentication) for setup details and Codex config.

## Links

Maintained by [Jonathan R. Reed](AUTHORS.md). The [case study](https://jonathanrreed.com/projects/apple-mcps/) explains how permissions and tests work.

[Security](SECURITY.md) | [Troubleshooting](docs/troubleshooting.md) | [Contributing](CONTRIBUTING.md) | [Changelog](CHANGELOG.md) | [MCP compatibility](docs/mcp-compatibility.md) | [Publishing](docs/publishing.md) | [For AI agents](llms-install.md) | [Trademark notice](NOTICE.md)
