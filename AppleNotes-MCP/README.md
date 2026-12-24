<!-- mcp-name: io.github.JonathanRReed/apple-mcp-notes -->

# Apple Notes MCP

Search, read, create, update, move, and delete notes and folders in Apple Notes on macOS.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.11 or later. Run with `uvx apple-mcp-notes`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-notes -- uvx apple-mcp-notes
```

```json
{
  "mcpServers": {
    "apple-notes": {
      "command": "uvx",
      "args": ["apple-mcp-notes"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_NOTES_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)). Requires Automation access to Notes.

## Safety modes

Set `APPLE_NOTES_MCP_SAFETY_MODE`:

- `safe_readonly`, read and search notes and folders
- `safe_manage`, also create, change, move, and delete notes and folders
- `full_access`, the default, the same as `safe_manage`

## Scope, reading, and timeouts

- Set `APPLE_NOTES_MCP_ALLOWED_ACCOUNTS` and `APPLE_NOTES_MCP_ALLOWED_FOLDERS` to limit lists, searches, recent notes, and writes. When you pass both an account and a folder, the folder must belong to that account.
- Pass `include_images=false` on `notes_get_note` to omit embedded image data from `body_html`, and pass `text_limit` on list and search tools to cap returned plaintext.
- Appending to, renaming, or tagging a note stops with `NOTE_BODY_UNREADABLE` if Notes does not return its text, so nothing is overwritten.
- AppleScript calls stop after `APPLE_NOTES_MCP_SCRIPT_TIMEOUT_SECONDS` (default 60; values below 5 are ignored and use the default). If `notes_create_note` times out (`NOTE_CREATE_STATUS_UNKNOWN`), list the target folder before creating again because Notes may still have saved it.

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
