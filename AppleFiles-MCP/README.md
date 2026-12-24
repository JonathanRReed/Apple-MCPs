<!-- mcp-name: io.github.JonathanRReed/apple-files-mcp -->

# Apple Files MCP

List, search, read, tag, organize, edit, and open files inside allowed folders on macOS.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.11 or later. Run with `uvx apple-files-mcp`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-files -- uvx apple-files-mcp
```

```json
{
  "mcpServers": {
    "apple-files": {
      "command": "uvx",
      "args": ["apple-files-mcp"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_FILES_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)).

## Safety modes

Set `APPLE_FILES_MCP_SAFETY_MODE`:

- `safe_readonly`, list, search, read UTF-8 text files, and read tags
- `safe_manage`, the default, also create folders, move, rename, tag, reveal in Finder, and open ordinary files and folders
- `full_access`, also replace text, delete files or empty folders permanently (`files_delete_path` does not use the Trash), and open things that run

## Folders, limits, and editing

- `APPLE_FILES_MCP_ALLOWED_ROOTS` defaults to Desktop, Documents, Downloads, and iCloud Drive. An allowed root, or a folder containing one, cannot be moved or deleted, and moves refuse an existing destination. Moving or deleting a symbolic link acts on the link itself while reads resolve targets inside allowed roots.
- Below `full_access`, `files_open_path` refuses (`OPEN_REQUIRES_FULL_ACCESS`) apps, scripts, disk images, configuration profiles, screen savers, Python files, and link files such as `.webloc` and `.url`.
- `files_list_directory` accepts `limit` and returns `total`. `files_search_files` and `files_recent_files` report timed-out, unreadable, or undownloaded iCloud roots in `skipped_roots`. `files_read_text_file` accepts `max_bytes` from 1 through 10485760, rejects non-regular files, and refuses PDFs and other binary files with `NOT_TEXT`.
- `files_replace_text` requires `full_access`, edits regular UTF-8 files up to 10 MiB before and after, refuses symbolic links and files with multiple hard links, requires a unique `old_text` match unless `replace_all=true`, and preserves line endings and Finder tags.

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
