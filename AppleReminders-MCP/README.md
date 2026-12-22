<!-- mcp-name: io.github.JonathanRReed/apple-mcp-reminders -->

# Apple Reminders MCP

MCP server for Apple Reminders on macOS.

Provides access to reminder lists and tasks through EventKit. Keep Reminders as the system of record while enabling agents to read, create, update, complete, and delete reminders.

## When to use

- Task and reminder workflows
- Reminders isolated from the rest of the Apple stack
- EventKit-backed reminder management

## What It Does

- Discover, create, and delete reminder lists
- List, create, update, and delete reminders
- Complete and uncomplete tasks
- Tool discovery helpers `search_tools` and `get_tool_info` for context-constrained clients
- Today and list resources
- Planning and inbox-triage prompts
- Health and permission checks: `reminders_health`, `reminders_permission_guide`, `reminders_recheck_permissions`

## Install On This Mac

<details>
<summary>Quick start (uvx, from PyPI)</summary>

With [uv](https://docs.astral.sh/uv/getting-started/installation/) installed:

```bash
uvx apple-mcp-reminders
```

No clone, no venv management.

</details>

<details>
<summary>From a clone</summary>

```bash
git clone https://github.com/JonathanRReed/Apple-MCPs.git
cd Apple-MCPs
uv sync --all-packages
```

This builds one workspace environment with every server's entry point in `.venv/bin` (for example `.venv/bin/apple-reminders-mcp`). You can also point an MCP client at `AppleReminders-MCP/start.sh`, which prefers `uv run` and falls back to a plain venv bootstrap (Python 3.11+ required).

</details>

## Install In AI Agents

<details>
<summary>Generic MCP client config</summary>

```json
{
  "mcpServers": {
    "apple-reminders": {
      "command": "uvx",
      "args": ["apple-mcp-reminders"],
      "env": {
        "APPLE_REMINDERS_MCP_SAFETY_MODE": "safe_manage"
      }
    }
  }
}
```

Running from a clone instead? Use `/path/to/Apple-MCPs/AppleReminders-MCP/start.sh` as the command with empty `args`.

</details>

<details>
<summary>Claude Code example</summary>

```bash
claude mcp add --transport stdio --scope user apple-reminders -- uvx apple-mcp-reminders
```

`--scope user` makes the server available in every project. To share it with one repository through its `.mcp.json` instead, use `--scope project`.

</details>

## Safety Modes

Set `APPLE_REMINDERS_MCP_SAFETY_MODE`:

- `safe_readonly`, read lists and reminders
- `safe_manage`, the default, also create, update, complete and uncomplete reminders, and create lists
- `full_access`, also delete reminders and lists

Set `APPLE_REMINDERS_MCP_ALLOWED_LISTS` to a comma-separated list of reminder list titles to limit reads, reminder edits, list deletion, and list creation to those lists. When this allowlist is set, `reminders_create_list` also requires the new list title to appear in `APPLE_REMINDERS_MCP_ALLOWED_LISTS`, and any other name fails with `LIST_BLOCKED`.

## Transport

`stdio` is the default and recommended transport. Set `APPLE_REMINDERS_MCP_TRANSPORT=streamable-http` (with optional `APPLE_REMINDERS_MCP_HOST` and `APPLE_REMINDERS_MCP_PORT`) to serve Streamable HTTP instead.

See [how to require a token over HTTP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http).

## macOS Permissions

- Reminders access is required
- A call to the native helper stops after 90 seconds with `HELPER_TIMEOUT`. If it was a change, list or fetch the reminder before retrying, because the change may have happened.

## Launch Checklist

- Add `uvx apple-mcp-reminders` (or a clone's `AppleReminders-MCP/start.sh`) to your MCP client
- Reload or reconnect the client so the Reminders tool surface is loaded into context
- Call `reminders_health` first
- If Reminders access is blocked, call `reminders_permission_guide`
- After changing macOS permissions, call `reminders_recheck_permissions`

## Prompting Notes

- `tools/list` returns the full Reminders tool surface. Context-constrained clients can use `search_tools` first, then `get_tool_info` for the Reminders tool they need.
- Reminders are organized into lists. Identify available lists on first use and set a default.
- Use Reminders for due items, tasks, and follow-ups.
- `due_date` requires a timezone offset: `yyyy-MM-ddTHH:mm:ss-HH:00`

## Related

- [Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md)
