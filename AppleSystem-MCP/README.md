<!-- mcp-name: io.github.JonathanRReed/apple-system-mcp -->

# Apple System MCP

Read Mac hardware details, system state, clipboard, and preferences, change supported settings, and control allowed apps on macOS.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/), Python 3.11 or later, and Xcode Command Line Tools (`xcode-select --install`) for the Swift helper. Run with `uvx apple-system-mcp`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-system -- uvx apple-system-mcp
```

```json
{
  "mcpServers": {
    "apple-system": {
      "command": "uvx",
      "args": ["apple-system-mcp"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_SYSTEM_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)).

## Safety modes

Set `APPLE_SYSTEM_MCP_SAFETY_MODE`:

- `safe_readonly`, read hardware info, battery, running apps, system settings, app preferences, and clipboard
- `safe_manage`, the default, also set clipboard, show notifications, and change supported appearance, Finder, Dock, and accessibility settings
- `full_access`, also launch an allowed app or use GUI controls after per-action confirmation

## About This Mac and device lookup

Call `system_get_device_info` without arguments for this Mac's model, identifier, chip, memory, and macOS version (serial numbers, hardware UUIDs, and provisioning IDs are omitted). To match serials against your own CSV, set `APPLE_SYSTEM_MCP_DEVICE_INVENTORY` (bundle setting, "Apple device inventory") to its absolute path with `serial_number` and `model` columns (`model_identifier`, `model_number`, `chip`, `memory`, and `os_version` are optional). The tool checks your CSV first and then this Mac, makes no online request, and reflects your CSV without Apple verification. Your AI app may send the serial to its model provider, and unknown serials can be checked at [Apple's coverage page](https://checkcoverage.apple.com/).

## Application lookup

System finds installed and running apps through NSWorkspace using a Swift helper built in `~/.apple-mcps/build` (`APPLE_SYSTEM_MCP_HELPER_BUILD_DIR` to override), needing no Automation permission to list apps. Pass an app name or bundle ID to `system_open_application` (file paths and `.app` names return `INVALID_INPUT`). Confirmation shows the resolved path, the server stops if it changes, and only apps in `/Applications`, `~/Applications`, `/System/Applications`, `/System/Library/CoreServices`, and Safari's system folder are accepted (`APPLICATION_NOT_TRUSTED` elsewhere).

## GUI allowlist, preferences, and Focus

- App launch and `system_gui_*` tools stay off until `APPLE_SYSTEM_MCP_SAFETY_MODE=full_access`, target bundle IDs are listed in `APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS` (comma-separated, find one with `osascript -e 'id of app "TextEdit"'`), and the user approves each call through an MCP form (`CONFIRMATION_UNAVAILABLE` if unsupported).
- Every call must name `application` or `bundle_id` and fails with `GUI_TARGET_NOT_FRONTMOST` if that bundle ID does not become frontmost (`GUI_TARGET_NOT_ALLOWED` if unlisted).
- Terminals, script editors, IDEs, automation tools, launchers, password managers, System Settings, and authorization dialogs are always refused (`TERMINAL_TARGET_REFUSED`), and global switcher or launcher chords such as Command-Space and Command-Tab are refused (`GUI_SHORTCUT_REFUSED`).
- `system_read_preference_domain` accepts named domains such as `com.apple.finder` or `NSGlobalDomain` (`-g` and `-globalDomain` also work), hides binary values and values whose key looks like a secret, and reports `redacted_count`.
- `system_get_focus_status` always returns `focus_supported: false` because the server cannot read the active Focus, and Notification Center history is not available.

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
