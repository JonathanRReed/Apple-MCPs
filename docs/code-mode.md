# Code Mode

The checked-in `generated/` tool catalogs and Python wrappers were removed in 1.4.0.

Clients that generate code bindings can read live schemas directly from `tools/list`, which includes each tool's input schema and `outputSchema`.

To shorten the tool list in an AI app, use `search_tools`, `get_tool_info`, and `APPLE_AGENT_MCP_TOOL_LIST=search` (with `apple_run_read_tool` and `apple_run_tool`), or list app names such as `calendar,mail`. Always allowing `apple_run_tool` allows every action, and unlisted tools remain callable by name, so this setting is never a safety control.

See [One app only, or a shorter tool list](../README.md#one-app-only-or-a-shorter-tool-list) and [Apple-Tools-MCP/README.md](../Apple-Tools-MCP/README.md) for configuration details.
