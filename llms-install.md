# Installing Apple-MCPs (for AI agents)

Apple-MCPs runs only on macOS with Python 3.11 or later. Follow these steps when a user asks you to install it.

## 1. Check prerequisites

```bash
uv --version
xcode-select -p
```

If `uv` is missing, ask the user before installing from `https://docs.astral.sh/uv/getting-started/installation/`. If Xcode Command Line Tools are missing, tell the user to run `xcode-select --install`.

## 2. Ask the user how much access to give

Ask before changing any config. Do not choose for the user. Offer the three setup levels and link [SECURITY.md](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) for per-app defaults, allowlists, and confirmation settings:

- `read` sets every app to `safe_readonly`.
- `drafts` sets `safe_manage` for most apps and `safe_readonly` for Messages and Shortcuts (blocks sending and shortcuts while still allowing deletes in Mail, Calendar, and Notes).
- `full` sets every app to `full_access`.

Pass `--confirm` only if the user asks for Mail and Messages confirmation forms (needs a client that supports MCP forms).

### Optional integrations

Leave these unset unless the user asks for them. Use an absolute path chosen by the user, outside folders reachable by Files or attachment tools:

| Setting | What it enables |
| --- | --- |
| `APPLE_HEALTH_EXPORT` | Read a Health ZIP or XML export, including Watch workouts and Activity rings |
| `APPLE_HOME_SNAPSHOT` | Read the JSON file saved by [Home Snapshot for Mac](Companions/README.md) |
| `APPLE_PHOTOS_ENABLED=1` | Search Photos and read album metadata |
| `APPLE_MUSIC_MODE=read` | Browse Music library and playback status (`playback` adds controls, independent of safety modes) |
| `APPLE_SYSTEM_MCP_DEVICE_INVENTORY` | Match serials against a local CSV (About This Mac works without it) |

## 3. Connect the server

Prefer having the user run `uvx apple-tools-mcp setup` in their own terminal so they can answer macOS permission prompts. Without an interactive terminal, `setup` skips permissions. Preview first, then save after the user picks the level:

```bash
uvx apple-tools-mcp setup --client CLIENT --access LEVEL --dry-run
uvx apple-tools-mcp setup --client CLIENT --access LEVEL --yes
```

`CLIENT` is `claude-code`, `codex`, `claude-desktop`, `cursor`, or `json`. For a single standalone app instead of `apple-tools-mcp`, use `apple-mcp-mail`, `apple-calendar-mcp`, `apple-mcp-reminders`, `apple-messages-mcp`, `apple-contacts-mcp`, `apple-mcp-notes`, `apple-shortcuts-mcp`, `apple-files-mcp`, `apple-system-mcp`, or `apple-maps-mcp`. Tell the user to restart their AI app after saving config.

## 4. Verify without reading app data

Run `uvx apple-tools-mcp doctor` (read-only, opens no apps). Inside an active session, call `search_tools` with `calendar health` to confirm the server is connected without opening an app.

## 5. Permissions

macOS asks the user the first time a tool touches an app. Only the user can approve prompts or change System Settings > Privacy & Security. Never try to grant access yourself or run `tccutil`. On `PERMISSION_DENIED`, call `apple_permission_guide` (or `<app>_permission_guide`) and pass its steps to the user.

More help: [README](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md) and [troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md).
