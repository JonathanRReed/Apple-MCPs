<!-- mcp-name: io.github.JonathanRReed/apple-contacts-mcp -->

# Apple Contacts MCP

Search, inspect, find duplicates, and manage contacts in Apple Contacts on macOS.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/), Python 3.11 or later, and Xcode Command Line Tools (`xcode-select --install`) for the Swift helper. Run with `uvx apple-contacts-mcp`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-contacts -- uvx apple-contacts-mcp
```

```json
{
  "mcpServers": {
    "apple-contacts": {
      "command": "uvx",
      "args": ["apple-contacts-mcp"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_CONTACTS_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)). Requires Contacts access.

## Safety modes

Set `APPLE_CONTACTS_MCP_SAFETY_MODE`:

- `safe_readonly`, read and search contacts
- `safe_manage`, the default, also create and update contacts
- `full_access`, also delete contacts

## Backend, search, and duplicates

- Contacts uses `CNContactStore` by default through a compiled Swift helper (Apple Contacts MCP Helper) cached in `~/.apple-mcps/build` (override with `APPLE_CONTACTS_MCP_HELPER_BUILD_DIR`). See [who macOS asks about](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md#calendar-reminders-and-contacts-who-macos-asks-about). Set `APPLE_CONTACTS_MCP_BACKEND=applescript` to use the AppleScript backend (requires Automation permission). With either backend, omit `phones` or `emails` on update to keep them, or pass `[]` to clear them. Adapted from Jaume Puig's work in [JaumeAP/Apple-MCPs](https://github.com/JaumeAP/Apple-MCPs).
- Name searches match in any word order and without accents. `contacts_find_duplicates` accepts `limit` and reports `has_more`.

## Contact notes

The native helper lacks the entitlement to read or write notes and refuses nonempty notes with `CONTACT_NOTE_UNAVAILABLE`. Set `APPLE_CONTACTS_MCP_NOTES=1` to read and write notes through Contacts.app (which needs Automation permission) while keeping all other fields native.

- `contacts_get_contact` reads the note unless you pass `include_note=false` (recipient lookups skip notes, and `note_error` means the note is unknown).
- `contacts_create_contact` saves the contact first, so check that contact before retrying on `note_error`.
- `contacts_update_contact` can update just the note and leaves it alone when empty or omitted.

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
