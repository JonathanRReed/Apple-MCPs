<!-- mcp-name: io.github.JonathanRReed/apple-shortcuts-mcp -->

# Apple Shortcuts MCP

List, inspect, and run Apple Shortcuts on macOS through the built-in `shortcuts` CLI.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/), Python 3.11 or later, and macOS's `shortcuts` CLI. Run with `uvx apple-shortcuts-mcp`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-shortcuts -- uvx apple-shortcuts-mcp
```

```json
{
  "mcpServers": {
    "apple-shortcuts": {
      "command": "uvx",
      "args": ["apple-shortcuts-mcp"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_SHORTCUTS_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)).

## Safety modes

Set `APPLE_SHORTCUTS_MCP_SAFETY_MODE`:

- `safe_readonly`, list and view shortcuts
- `safe_manage`, also run any shortcut
- `full_access`, the default, the same as `safe_manage`

## Output folders and timeouts

- `shortcuts_run_shortcut` accepts `input_paths` and writes `output_path` only inside `APPLE_SHORTCUTS_MCP_ALLOWED_ROOTS` (bundle setting, "Folders Shortcuts may use"), falling back to `APPLE_FILES_MCP_ALLOWED_ROOTS` and then Desktop, Documents, Downloads, and iCloud Drive. Paths with a hidden dot-segment or under `~/Library` (outside iCloud Drive or explicitly listed Library folders) return `PATH_NOT_ALLOWED`, and an existing `output_path` returns `OUTPUT_PATH_EXISTS`.
- Each `shortcuts` CLI call stops after 300 seconds. Set `APPLE_SHORTCUTS_MCP_COMMAND_TIMEOUT_SECONDS` to change that limit.

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
