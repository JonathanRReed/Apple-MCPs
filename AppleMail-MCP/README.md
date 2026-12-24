<!-- mcp-name: io.github.JonathanRReed/apple-mcp-mail -->

# Apple Mail MCP

Search, read, draft, send, move, delete, and save attachments in Apple Mail on macOS.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/) and Python 3.11 or later. Run with `uvx apple-mcp-mail`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-mail -- uvx apple-mcp-mail
```

```json
{
  "mcpServers": {
    "apple-mail": {
      "command": "uvx",
      "args": ["apple-mcp-mail"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_MAIL_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)). Requires Automation access to Mail.

## Safety modes

Set `APPLE_MAIL_MCP_SAFETY_PROFILE` (defaults to `safe_manage` with `uvx`, `pip`, or a clone, and `full_access` in the Claude Desktop bundle so upgrades keep sending working):

- `safe_readonly`, read and search mail
- `safe_manage`, also create drafts, save replies and forwards as drafts, save attachments into your attachment folder, mark, move, delete, and archive threads (no tool sends mail)
- `full_access`, also send new mail and send replies and forwards directly

Set `APPLE_MAIL_MCP_CONFIRM_ACTIONS=1` (bundle setting, "Ask before sending or deleting mail") to confirm sends, deletes, and moves into Trash or Outbox. Confirmation is off by default, `0` turns it off, and a blank or mistyped value keeps it on.

## Attachments, search, and drafts

- Local attachments stay off until `APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT` (bundle setting, "Mail attachment folder") points to a dedicated folder. Files are attached from this folder and saved into it by `mail_save_attachments`, which never replaces an existing file and marks saved files as quarantined. Symlinks are resolved and only regular files inside that folder are accepted.
- Omit `mailbox` in `mail_search_messages` to search every account's inbox, or pass `mailbox="*"` to search every mailbox. Results merge newest first across accounts with `has_more`, `partial`, and `not_searched`. Pass query `*` to list the newest mail.
- Moved messages get new IDs, so search again after moving mail. Duplicate mailbox names work only when reading if one mailbox holds the message ID, while writes fail with the tool's `*_FAILED` code (such as `MOVE_FAILED`, `MARK_FAILED`, `DELETE_FAILED`, `REPLY_FAILED`, `FORWARD_FAILED`, or `THREAD_ARCHIVE_FAILED`) and `MAILBOX_AMBIGUOUS` in the message.
- `from_account` uses Mail's `sender` property (`Full Name <address>`) and needs no extra permissions. Only when Mail rejects it does the server fall back to System Events, which also needs Automation for System Events and Accessibility.
- AppleScript calls stop after `APPLE_MAIL_MCP_SCRIPT_TIMEOUT_SECONDS` (default 120; values below 5 are ignored and use the default). If a send times out (`SEND_STATUS_UNKNOWN`), list the newest mail in Sent (usually `Sent Messages`, often `Sent Items` on Exchange; `mail_list_mailboxes` shows the real name) with query `*` because it may still be waiting to go out, and let the user decide before sending again. `sent: true` means Mail accepted the message and does not confirm delivery.
- Drafts stay open in Mail windows by default. Set `APPLE_MAIL_MCP_VISIBLE_DRAFTS=false` to save drafts without leaving windows open (replies, forwards, and drafts with `from_account` still open briefly, and hidden drafts stay loaded until Mail quits). Below `full_access` with drafts hidden, replying to or forwarding a message in Drafts returns `DRAFT_SOURCE_UNSUPPORTED` ([details](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md#replying-to-a-message-in-drafts-with-drafts-hidden)). `DRAFT_CREATE_FAILED` with `DRAFT_SAVE_UNCONFIRMED` in the message means Mail did not confirm saving a windowless draft, so check Drafts before retrying.

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
