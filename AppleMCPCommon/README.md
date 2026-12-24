# AppleMCPCommon

Shared Python helpers for the Apple MCP suite. It is not a user-facing MCP server.

- `server`, `AppleMCPServer`, the base class every server uses. It reports `ok: false` results as errors, and on Streamable HTTP it adds loopback `Host` and `Origin` checks and required bearer token authentication.
- `runtime`, loopback host checks, log levels, and whether a client can answer forms.
- `http_auth`, bearer token authentication for Streamable HTTP.
- `confirmation`, the MCP form that asks you before a Mail or Messages send or delete.
- `safety`, wording for blocked tools, mistyped safety modes, and untrusted content so an error names the setting to change.
- `discovery`, search-first tool discovery (`search_tools` and `get_tool_info`).
- `phone_matching`, compares phone numbers however they are written, plus exact email matching, for Contacts and Messages.
- `native`, compiles, caches, and signs the Swift helpers.
- `privacy`, wording for the macOS privacy permissions the Swift helpers need.
- `apple_events`, reads Apple Event errors from `osascript`, such as denied automation or a timeout.
- `atomic`, renames that never replace an existing file.
- `bundle`, removes Claude Desktop settings that a client left unsubstituted.
