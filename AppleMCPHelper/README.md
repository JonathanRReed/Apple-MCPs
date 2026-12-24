# apple-mcp-helper

An optional signed app that reads Calendar, Reminders and Contacts for the Apple MCP servers. It is off unless you turn it on.

- It asks for access under its own name, so one answer covers every AI app on your Mac, and updates keep it.
- It stays running while the server runs, which makes Contacts reads several times faster. Calendar and Reminders take about as long as before.
- It only reads. Changes still go through the server's built-in helper, which has its own permission.
- If it is missing or not allowed, the server uses the built-in helper and says so in its health tool.

Turn it on with setup, which asks macOS for the permissions:

```sh
uvx --with apple-mcp-helper apple-tools-mcp setup --signed-helper
```

Or install it next to the server and set `APPLE_MCP_SIGNED_HELPER=1`.
