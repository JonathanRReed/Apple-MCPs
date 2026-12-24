<!-- mcp-name: io.github.JonathanRReed/apple-messages-mcp -->

# Apple Messages MCP

Read history, search conversations, send messages and files, and mark conversations as read in Apple Messages on macOS.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.11 or later. Run with `uvx apple-messages-mcp`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-messages -- uvx apple-messages-mcp
```

```json
{
  "mcpServers": {
    "apple-messages": {
      "command": "uvx",
      "args": ["apple-messages-mcp"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_MESSAGES_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)).

## Safety modes

Set `APPLE_MESSAGES_MCP_SAFETY_MODE`:

- `safe_readonly`, read message history
- `safe_manage`, also send messages, replies, and files, and mark a conversation as read
- `full_access`, the default, the same as `safe_manage`

Set `APPLE_MESSAGES_MCP_CONFIRM_SENDS=1` (bundle setting, "Ask before sending messages") to ask before sends, replies, files, and marking as read. Confirmation is off by default, `0` turns it off, and a blank or mistyped value keeps it on.

## Permissions, search, and sending

- Sending needs Automation access to Messages, with a 30-second timeout on explicit automation (check the conversation before retrying a timed-out send). History, search, attachment metadata, and attachment staging need Full Disk Access for `~/Library/Messages/chat.db` and `~/Library/Messages/Attachments/apple-mcp`.
- Searching by `sender` matches a phone number however it is written and needs no search text (passing a person's name returns `INVALID_SENDER`). Chat listings include `last_message_is_from_me`. Pass the `chat_id` a listing returns (older numeric IDs still work as input).
- File attachments stay off (`PATH_NOT_ALLOWED`) until `APPLE_MESSAGES_MCP_ALLOWED_ROOTS` (bundle setting, "Folders Messages may send files from") lists absolute folder paths (Messages does not inherit Files folders). Regular files are resolved inside those folders and staged with owner-only permissions (`0700`/`0600`) under `~/Library/Messages/Attachments/apple-mcp`, where copies stay so Messages can keep using them (deleting a staged copy may break that file in the conversation; `STAGING_FAILED` sends nothing). Transfer confirmation waits up to 20 seconds before sending text, returning `ATTACHMENT_NOT_DELIVERED` on failure or `SEND_STATUS_UNKNOWN` if unconfirmed.
- Send and reply tools accept `service_name` as `iMessage`, `SMS`, or `RCS`. Without it, new messages use iMessage and one-to-one replies match the thread's latest service (RCS needs macOS 15 or later and falls back to SMS on older macOS). SMS and RCS require Text Message Forwarding from a paired iPhone and return `SERVICE_UNAVAILABLE` without an enabled account. Group replies always use the group's existing service and reject another `service_name` with `INVALID_INPUT`.

## Mark conversations as read

On macOS 27, scripting Messages cannot clear unread messages, so `messages_mark_conversation_read` runs a Shortcut you create once (override the name with `APPLE_MESSAGES_MCP_MARK_READ_SHORTCUT`):

1. In Shortcuts, create a shortcut named `Mark Messages Conversation Read` set to receive Text input.
2. Add the Messages "Find Conversation" action filtered by "Display Name is Shortcut Input".
3. Add an "If" action set to "Conversation has any value" (without it, an unmatched name opens a conversation picker).
4. Inside the "If", add the Messages "Mark as Read" action using the conversation from step 2 (passing Shortcut Input directly opens that same picker).
5. Allow access to Messages on the first few runs.

Pass `chat_id` (and `conversation_name` when Messages displays a contact name instead of an address). The tool skips the Shortcut if nothing is unread, reads `chat.db` for up to five seconds, and reports `marked_read`. It needs Full Disk Access, is blocked in `safe_readonly`, honors `APPLE_MESSAGES_MCP_CONFIRM_SENDS`, and returns `SHORTCUT_MISSING` or `SHORTCUT_TIMEOUT` if the Shortcut is missing or waits for input.

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
