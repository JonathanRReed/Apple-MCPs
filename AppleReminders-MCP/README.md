<!-- mcp-name: io.github.JonathanRReed/apple-mcp-reminders -->

# Apple Reminders MCP

Read, create, update, complete, and delete reminders and lists in Apple Reminders on macOS.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/), Python 3.11 or later, and Xcode Command Line Tools (`xcode-select --install`) for the Swift helper. Run with `uvx apple-mcp-reminders`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-reminders -- uvx apple-mcp-reminders
```

```json
{
  "mcpServers": {
    "apple-reminders": {
      "command": "uvx",
      "args": ["apple-mcp-reminders"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_REMINDERS_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)). Requires Reminders access.

## Safety modes

Set `APPLE_REMINDERS_MCP_SAFETY_MODE`:

- `safe_readonly`, read lists and reminders
- `safe_manage`, the default, also create, update, complete, and uncomplete reminders, and create lists
- `full_access`, also delete reminders and lists

## Lists, dates, and timeouts

- Set `APPLE_REMINDERS_MCP_ALLOWED_LISTS` to comma-separated list titles to restrict reads, edits, moves, list deletion, and new list names (`LIST_BLOCKED` for any other title).
- `list_id` accepts either a list ID or a list name when listing, creating, or moving reminders (`AMBIGUOUS_LIST` if two lists share a name). Deleting a list always requires its `list_id`.
- `due_date` and `remind_at` accept ISO 8601 dates or datetimes, using your Mac's time zone when no offset is given. Pass `remind_at` when you want a notification alert.
- Native helper calls stop after 90 seconds with `HELPER_TIMEOUT`. If a write timed out, list or fetch the reminder before retrying.

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
