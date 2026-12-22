<!-- mcp-name: io.github.JonathanRReed/apple-messages-mcp -->

# Apple Messages MCP

MCP server for Apple Messages on macOS.

Provides access to message history, conversation search, and sending via Messages.app. Requires Automation access for sending, and Full Disk Access for history and private attachment staging.

## When to use

- Messages-only workflows
- Message history and sending without the all-in-one server
- Tighter app-level separation for permissions

## What It Does

- List conversations with pagination
- Search messages and view attachment metadata
- Send and reply to messages, and send files from folders you allow
- Mark a conversation as read on macOS 27, through a Shortcut you create once
- Tool discovery helpers `search_tools` and `get_tool_info` for context-constrained clients
- Unread and recent conversation resources
- Health checks that separate history access from automation failures
- Permission recovery: `messages_permission_guide`, `messages_recheck_permissions`

## Install On This Mac

<details>
<summary>Quick start (uvx, from PyPI)</summary>

With [uv](https://docs.astral.sh/uv/getting-started/installation/) installed:

```bash
uvx apple-messages-mcp
```

No clone, no venv management.

</details>

<details>
<summary>From a clone</summary>

```bash
git clone https://github.com/JonathanRReed/Apple-MCPs.git
cd Apple-MCPs
uv sync --all-packages
```

This builds one workspace environment with every server's entry point in `.venv/bin` (for example `.venv/bin/apple-messages-mcp`). You can also point an MCP client at `AppleMessages-MCP/start.sh`, which prefers `uv run` and falls back to a plain venv bootstrap (Python 3.11+ required).

</details>

## Install In AI Agents

<details>
<summary>Generic MCP client config</summary>

```json
{
  "mcpServers": {
    "apple-messages": {
      "command": "uvx",
      "args": ["apple-messages-mcp"],
      "env": {
        "APPLE_MESSAGES_MCP_SAFETY_MODE": "full_access"
      }
    }
  }
}
```

To ask before sending a message, reply or file, or marking a conversation as read, add `"APPLE_MESSAGES_MCP_CONFIRM_SENDS": "1"` to the server's `env` block and restart the client (bundle setting: "Ask before sending messages"). With confirmation on, clients that can't show MCP forms cannot send through these tools. Confirmation is off by default. Use `"0"` to turn it off. A blank or mistyped value keeps it on.

Running from a clone instead? Use `/path/to/Apple-MCPs/AppleMessages-MCP/start.sh` as the command with empty `args`.

</details>

<details>
<summary>Claude Code example</summary>

```bash
claude mcp add --transport stdio --scope user apple-messages -- uvx apple-messages-mcp
```

`--scope user` makes the server available in every project. To share it with one repository through its `.mcp.json` instead, use `--scope project`.

</details>

## Safety Modes

Set `APPLE_MESSAGES_MCP_SAFETY_MODE`:

- `safe_readonly`, read history
- `safe_manage`, also send messages, replies and files, and mark a conversation as read
- `full_access`, the default, the same as `safe_manage`

## Transport

`stdio` is the default and recommended transport. Set `APPLE_MESSAGES_MCP_TRANSPORT=streamable-http` (with optional `APPLE_MESSAGES_MCP_HOST` and `APPLE_MESSAGES_MCP_PORT`) to serve Streamable HTTP instead.

See [how to require a token over HTTP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http).

## macOS Permissions

- Automation access to Messages is required for send and reply
- Full Disk Access is required for history, search, and attachment metadata from `~/Library/Messages/chat.db`, and for `messages_send_attachment` to stage verified files privately under `~/Library/Messages/Attachments/apple-mcp`
- `messages_health` checks running state through `NSRunningApplication`, without sending Apple Events or requesting Automation access. Closed Messages reports `automation_access_status: "not_probed"`; running Messages reports `"unknown"`. Neither means permission was denied.
- The existing `automation_access` and send-capability booleans are false when authorization is unverified. Explicit send tools still work when the user has authorized the operation. `automation_access_status` and `automation_access_error_code` distinguish skipped checks, unknown authorization, denial, and command failure. An explicit send or reply still checks authorization and may open Messages or show the macOS permission prompt.
- Diagnostic subprocesses have a five-second timeout. Explicit automation has a 30-second timeout; check delivery before retrying a send that timed out.

## Mark Conversations As Read

On macOS 27, scripting Messages doesn't clear unread messages. The Messages **Mark as Read** Shortcuts action does, so `messages_mark_conversation_read` runs a Shortcut you create once:

1. In Shortcuts, create a shortcut named `Mark Messages Conversation Read`.
2. Set it to receive **Text** input.
3. Add the Messages **Find Conversation** action with the filter **Display Name** **is** **Shortcut Input**.
4. Add an **If** action and set it to **Conversation** **has any value**. Without it, a name that matches nothing opens a list of conversations, and a stray click there marks the wrong one read.
5. Inside the **If**, add the Messages **Mark as Read** action so it says **Mark Conversation as Read**, using the conversation from step 3. Setting it straight to Shortcut Input doesn't work, because it opens that same list.
6. The first few runs ask for access to Messages. Allow it each time.

To use another name, set `APPLE_MESSAGES_MCP_MARK_READ_SHORTCUT`.

The tool takes a `chat_id` and sends the Shortcut the conversation's name: `conversation_name` if you pass it, otherwise the group name or the other person's phone number or email. Pass the name Messages shows, such as a contact's name, when the address doesn't match. It skips the Shortcut when nothing is unread, then reads chat.db for up to five seconds and reports `marked_read`. It needs Full Disk Access, is blocked in `safe_readonly`, and asks first when `APPLE_MESSAGES_MCP_CONFIRM_SENDS` is on. It returns `SHORTCUT_MISSING` until the Shortcut exists and `SHORTCUT_TIMEOUT` if the Shortcut waits for you to pick a conversation.

## Launch Checklist

- Add `uvx apple-messages-mcp` (or a clone's `AppleMessages-MCP/start.sh`) to your MCP client
- Reload or reconnect the client so the Messages tool surface is loaded into context
- Call `messages_health` first
- If either permission surface is blocked, call `messages_permission_guide`
- After changing macOS permissions, call `messages_recheck_permissions`

## Prompting Notes

- `tools/list` returns the full Messages tool surface. Context-constrained clients can use `search_tools` first, then `get_tool_info` for the Messages tool they need.
- Resolve the recipient via Contacts before any send or reply when the user names a person.
- Confirm the intended person if Contacts returns multiple matches.
- `messages_send_attachment` is disabled by default and returns `PATH_NOT_ALLOWED` until `APPLE_MESSAGES_MCP_ALLOWED_ROOTS` (or "Folders Messages may send files from" in the Claude Desktop extension settings) is set to one or more existing absolute folder paths (`~` means your home folder). Unset or blank disables attachments; Messages does not inherit `APPLE_FILES_MCP_ALLOWED_ROOTS` or default user folders.
- `messages_send_attachment` strictly resolves the path beneath an allowed folder, requires a regular file, and stages its bytes privately (`0700` directory, `0600` file) under `~/Library/Messages/Attachments/apple-mcp` before calling Messages. Messages keeps using that copy after the send, so copies aren't removed, and deleting one may break that file in the conversation. If private staging fails (for example without Full Disk Access, or if a staging path component is a symlink), the tool fails closed with `STAGING_FAILED` and sends nothing. The tool waits up to 20 seconds for Messages to confirm the transfer and sends any text afterwards. It returns `ATTACHMENT_NOT_DELIVERED` if the file failed and `SEND_STATUS_UNKNOWN` if Messages hasn't confirmed it, so check the conversation before sending again.
- `messages_send_message`, `messages_send_attachment` and `messages_reply_in_conversation` accept an optional `service_name` of `iMessage`, `SMS` or `RCS`. Without it, new messages go out as iMessage, and one-to-one replies use the service of the thread's latest message: SMS threads stay SMS, and RCS threads use RCS, falling back to SMS. The account is chosen as the first enabled Messages account of that service type. SMS and RCS go through the paired iPhone and need Text Message Forwarding turned on for this Mac. Without a matching account the tools return `SERVICE_UNAVAILABLE` instead of sending, so a reply in an SMS thread on a Mac without Text Message Forwarding fails until you retry with `service_name` `iMessage` or turn forwarding on. RCS needs macOS 15 or later; on older macOS, RCS threads fall back to SMS. Group replies always use the group's existing service, and a different `service_name` is rejected with `INVALID_INPUT`. The response's `service_name` reports the service actually used.

## Related

- [Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md)
