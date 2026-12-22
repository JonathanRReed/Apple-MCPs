# Installing Apple-MCPs (for AI agents)

Follow these steps when a user asks you to install Apple-MCPs. It only runs on macOS, with Python 3.11 or later.

## 1. Check for uv

```bash
uv --version
```

If the command is missing, ask the user before installing it. The installer is at https://docs.astral.sh/uv/getting-started/installation/.

## 2. Ask the user how much access to give

Do this before you add the server. Do not choose for the user. The defaults let an agent send messages, delete notes and run shortcuts without a second confirmation from the server. Read [SECURITY.md](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) and offer these settings:

| Setting | Values | Default |
| --- | --- | --- |
| `APPLE_MAIL_MCP_SAFETY_PROFILE` | `safe_readonly`, `safe_manage`, `full_access` | `safe_manage`, which saves drafts and sends nothing |
| `APPLE_MESSAGES_MCP_SAFETY_MODE` | same | `full_access`, which sends |
| `APPLE_NOTES_MCP_SAFETY_MODE` | same | `full_access` |
| `APPLE_SHORTCUTS_MCP_SAFETY_MODE` | same | `full_access` |
| `APPLE_CALENDAR_MCP_SAFETY_MODE` | same | `safe_manage` |
| `APPLE_REMINDERS_MCP_SAFETY_MODE` | same | `safe_manage` |
| `APPLE_CONTACTS_MCP_SAFETY_MODE` | same | `safe_manage` |
| `APPLE_FILES_MCP_SAFETY_MODE` | same | `safe_manage` |
| `APPLE_SYSTEM_MCP_SAFETY_MODE` | same | `safe_manage` |
| `APPLE_FILES_MCP_ALLOWED_ROOTS` | comma-separated folders | Desktop, Documents, Downloads, iCloud Drive |
| `APPLE_MAIL_MCP_CONFIRM_ACTIONS` | `1` asks the user before email is sent or deleted | off |
| `APPLE_MESSAGES_MCP_CONFIRM_SENDS` | `1` asks the user before a message, reply or file is sent, or a conversation is marked as read | off |

The two confirmation settings need a client that can show MCP forms. Without one, the server refuses those actions.

To start read-only, set every safety setting to `safe_readonly`. A mistyped or blank value also runs read-only, and the health tool says so in `safety_mode_warning`.

### Optional integrations

Leave these settings unset unless the user asks for access. For file settings, use an absolute path selected by the user. Keep exports and inventories outside folders available to Files and attachment tools.

| Setting | What it enables |
| --- | --- |
| `APPLE_HEALTH_EXPORT` | Read a Health ZIP or XML export, including Watch workouts and Activity rings. |
| `APPLE_HOME_SNAPSHOT` | Read the JSON file saved by [Home Snapshot for Mac](Companions/README.md). |
| `APPLE_PHOTOS_ENABLED=1` | Search Photos and read album metadata. |
| `APPLE_MUSIC_MODE=read` | Browse the Music library and check playback status. Use `playback` only if the user also wants playback controls. |
| `APPLE_SYSTEM_MCP_DEVICE_INVENTORY` | Match serials against a local CSV. About This Mac works without a CSV. |

The unified server supports all five settings. The standalone System server supports the device inventory. For a read-only setup, leave Music off or set it to `read`. Its playback setting is independent of the other safety modes.

## 3. Add the server to the MCP client

Use the unified server unless the user asks for one app. Add this to the client's MCP server config, with the settings the user chose in `env`:

```json
{
  "mcpServers": {
    "apple-tools": {
      "command": "uvx",
      "args": ["apple-tools-mcp"],
      "env": {
        "APPLE_MESSAGES_MCP_SAFETY_MODE": "safe_readonly"
      }
    }
  }
}
```

For one app, replace `apple-tools-mcp` with one of: `apple-mcp-mail`, `apple-calendar-mcp`, `apple-mcp-reminders`, `apple-messages-mcp`, `apple-contacts-mcp`, `apple-mcp-notes`, `apple-shortcuts-mcp`, `apple-files-mcp`, `apple-system-mcp`, `apple-maps-mcp`.

The `env` line above is an example that makes Messages read-only. Restart the client after saving the config.

## 4. Verify without reading app data

Call `search_tools` with the query `calendar health`. A result means the server is connected. This call does not open any app or ask for a permission.

## 5. Permissions

macOS asks the user for access the first time a tool touches an app. Only the user can approve it, in the prompt or in System Settings > Privacy & Security. Do not try to grant it yourself. If a tool returns `PERMISSION_DENIED`, call `apple_permission_guide` (or `<app>_permission_guide` on a standalone server) and pass its steps to the user.

More help: [README](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md) and [troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md).
