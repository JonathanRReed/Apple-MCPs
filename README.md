# Apple-MCPs

![CI](https://github.com/JonathanRReed/Apple-MCPs/actions/workflows/ci.yml/badge.svg)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-000000?logo=apple&logoColor=white)

MCP servers that let an AI client use Apple apps and macOS tools. Create reminders, send messages, check calendars, search mail, manage files, and get directions.

The servers run on your Mac. Your MCP client may send returned data to its model provider, and Apple apps may sync through iCloud or another account. Local execution does not mean the data stays local.

Requires Python 3.11+ and macOS. Uses MCP specification `2026-07-28` and Python SDK 2.x, with support for older client protocol revisions. [MIT license](LICENSE).

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then register the unified server with your client.

Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-tools -- uvx apple-tools-mcp
```

`--scope user` makes the server available in every project. To share it with one repository through its `.mcp.json` instead, use `--scope project`.

Codex:

```bash
codex mcp add apple-tools -- uvx apple-tools-mcp
```

Other stdio clients:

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

Run `uvx apple-tools-mcp` to start the server directly. Standalone servers use the same approach, such as `uvx apple-mcp-mail` or `uvx apple-calendar-mcp`.

Restart your client after installing or upgrading. Call `search_tools` with `calendar health` to check discovery without reading app data.

For Claude Desktop, download a server's `.mcpb` bundle from [Releases](https://github.com/JonathanRReed/Apple-MCPs/releases) and double-click it. To change its safety modes or folders later, open Settings > Extensions, choose the extension, and click Configure.

Read [SECURITY.md](SECURITY.md) before you connect an agent: it lists what each safety mode allows and which defaults let an agent send or delete without a setting change. For other clients, set app-specific safety modes and directories in the server's `env` settings, then restart the client. An explicitly invalid or blank safety setting selects `safe_readonly`; the domain's health tool reports this in `safety_mode_warning`, and blocked tools name the exact setting to change. Unset settings keep each domain's documented default. One default differs by install method: Mail is `safe_manage` for `uvx` and `pip` installs, but `full_access` in the Claude Desktop bundles, which have always shipped that way. Set `APPLE_MAIL_MCP_SAFETY_PROFILE` (or the bundle's "Mail safety mode" setting) to choose. The [configuration guide](Apple-Tools-MCP/README.md) lists defaults and options. Mail attachments are disabled until you set `APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT` to a dedicated directory. Files tools only access `APPLE_FILES_MCP_ALLOWED_ROOTS`. Messages sends attachments only from those folders unless `APPLE_MESSAGES_MCP_ALLOWED_ROOTS` is set, and Shortcuts takes input files and writes output only there unless `APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS` is set; macOS may impose further restrictions.

## Choose a server

Start with [Apple-Tools-MCP](Apple-Tools-MCP/README.md). It combines all ten apps and tools below, plus saved defaults, contact routing, Mail thread helpers, undo, briefings, and cross-app workflows.

Choose a standalone server to expose fewer apps to your client:

| Server | macOS access | Health tool | Permission help |
| --- | --- | --- | --- |
| [Mail](AppleMail-MCP/README.md) | Automation access to Mail | `mail_health` | `mail_permission_guide`, `mail_recheck_permissions` |
| [Calendar](Apple-Calendar-MCP/README.md) | Calendar access | `calendar_health` | `calendar_permission_guide`, `calendar_recheck_permissions` |
| [Reminders](AppleReminders-MCP/README.md) | Reminders access | `reminders_health` | `reminders_permission_guide`, `reminders_recheck_permissions` |
| [Messages](AppleMessages-MCP/README.md) | Automation; Full Disk Access for history and reliable file sending | `messages_health` | `messages_permission_guide`, `messages_recheck_permissions` |
| [Contacts](AppleContacts-MCP/README.md) | Contacts access | `contacts_health` | `contacts_permission_guide`, `contacts_recheck_permissions` |
| [Notes](AppleNotes-MCP/README.md) | Automation access to Notes | `notes_health` | `notes_permission_guide`, `notes_recheck_permissions` |
| [Shortcuts](AppleShortcuts-MCP/README.md) | Usually no separate prompt | `shortcuts_health` | `shortcuts_permission_guide`, `shortcuts_refresh_state` |
| [Files](AppleFiles-MCP/README.md) | Allowed roots and protected-folder access | `files_health` | `files_permission_guide` |
| [System](AppleSystem-MCP/README.md) | Some actions need System Events, Accessibility, or Automation | `system_health` | `system_permission_guide` |
| [Maps](AppleMaps-MCP/README.md) | No privacy prompt; Swift helper needs Xcode command line tools | `maps_health` | `maps_permission_guide` |

The unified server uses `apple_health`, `apple_permission_guide`, and `apple_recheck_permissions`. You must approve permissions yourself in the macOS prompt or System Settings.

## Find and use tools

MCP `tools/list` returns each tool's schemas and read or write annotations. Use `search_tools` to search names, descriptions, and aliases; use `get_tool_info` for one tool's schema and examples.

Resolve recipients through Contacts before sending, unless you have the exact address. For Mail conversations, use `mail_get_thread`, `mail_reply_latest_in_thread`, or `mail_archive_thread`. Pass an exact sender email in `from_account` when the sending identity matters.

Mail search requires a query: a sender, subject fragment, or `*`. Reminders `due_date` requires a timezone offset, such as `yyyy-MM-ddTHH:mm:ss-08:00`. Messages sends default to iMessage. Pass `service_name` (`SMS` or `RCS`) to send through the paired iPhone; replies in SMS/RCS threads follow the thread's service automatically.

The unified server also provides `apple_generate_daily_briefing`, `apple_generate_weekly_briefing`, and `apple_triage_communications_task`. Clients without prompt support can use `apple_list_prompts`, `apple_get_prompt`, and their per-server equivalents.

For calls from Python, use the metadata in `generated/tool_catalogs/` and wrappers in `generated/tool_wrappers/python/`. See [code-mode.md](docs/code-mode.md).

## Transport and stored state

`stdio` is the default. To use Streamable HTTP, set `APPLE_<DOMAIN>_MCP_TRANSPORT=streamable-http` and the matching `_HOST` and `_PORT` variables.

HTTP must bind to a loopback address such as `127.0.0.1`, `::1`, or `localhost`; network and wildcard binds are refused. Requests with a foreign `Host` header, or a foreign or `null` `Origin`, are rejected, which stops ordinary websites and DNS rebinding; a page served from `localhost` or `127.0.0.1` is accepted. HTTP has no authentication unless you turn it on: while it runs without a token, any program or user account on the same Mac can call the tools. Prefer `stdio`, and do not expose HTTP through a tunnel or public proxy.

### Require a token over HTTP

Set `APPLE_<DOMAIN>_MCP_HTTP_AUTH=1` alongside the server's HTTP transport setting. For example, set `APPLE_AGENT_MCP_HTTP_AUTH=1` for the unified server or `APPLE_MAIL_MCP_HTTP_AUTH=1` for Mail. On first start the server generates a token in `~/.apple-mcps/http/APPLE_<DOMAIN>_MCP.token` and keeps using it on restart. Configure your client to send `Authorization: Bearer <token>` on every request. Authentication is off by default and applies only to HTTP.

If your launcher already supplies secrets through environment variables, set `APPLE_<DOMAIN>_MCP_HTTP_TOKEN`. Use a token generated from at least 32 random bytes, for example with `openssl rand -hex 32`. The server uses that value in place of the token file, and setting it turns authentication on.

For Codex, add the following to `~/.codex/config.toml`. If the unified server uses its generated token, run `export APPLE_TOOLS_BEARER_TOKEN="$(cat ~/.apple-mcps/http/APPLE_AGENT_MCP.token)"` in the shell you use to start Codex. See the [Codex MCP configuration reference](https://learn.chatgpt.com/docs/extend/mcp?surface=cli#streamable-http-servers).

```toml
[mcp_servers.apple_tools]
url = "http://127.0.0.1:8000/mcp"
bearer_token_env_var = "APPLE_TOOLS_BEARER_TOKEN"
```

### Stored state

Apple-Tools-MCP stores defaults in `~/.apple-tools-mcp/preferences.json`, configurable through `APPLE_AGENT_MCP_STATE_FILE`. It stores recent actions in `~/.apple-tools-mcp/actions.json` for audit and undo.

## Develop

```bash
git clone https://github.com/JonathanRReed/Apple-MCPs.git
cd Apple-MCPs
uv sync --all-packages
```

The uv workspace installs every server into `.venv/bin`. Each server folder also has a `start.sh` for clients; it uses uv when available and otherwise creates a virtual environment. Root `pyproject.toml` defines workspace members, and `uv.lock` pins dependencies.

| Path | Contents |
| --- | --- |
| `Apple-Tools-MCP/` | Unified server; module `apple_agent_mcp`, environment prefix `APPLE_AGENT_MCP_*` |
| `Apple<Domain>-MCP/` | Standalone servers; Calendar uses `Apple-Calendar-MCP` |
| `AppleMCPCommon/` | Shared discovery and search, published as `apple-mcp-common` |
| `generated/` | Tool catalogs and Python wrappers |
| `scripts/` | Installation, checks, generation, and bundle builds |
| `docs/` | Project and launch documentation |

Run smoke checks:

```bash
bash scripts/inspector_smoke.sh
uv run python scripts/protocol_smoke.py
```

For the official conformance suite, start the server in a separate terminal:

```bash
APPLE_AGENT_MCP_TRANSPORT=streamable-http \
APPLE_AGENT_MCP_PORT=8765 \
APPLE_AGENT_MCP_CONFORMANCE_MODE=1 \
./Apple-Tools-MCP/start.sh
```

```bash
npx -y @modelcontextprotocol/conformance@0.2.0-alpha.12 server --url http://127.0.0.1:8765/mcp --requirements 2026-07-28
```

Conformance mode registers test fixtures. Use it only for protocol validation. [CI](.github/workflows) runs lint, macOS and Linux tests, generated-file checks, Inspector smoke checks, and conformance tests.

## Documentation

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Troubleshooting](docs/troubleshooting.md) · [MCP compatibility](docs/mcp-compatibility.md) · [Publishing](docs/publishing.md) · [Changelog](CHANGELOG.md) · [Trademark notice](NOTICE.md) · [Launch docs](docs/launch/)
