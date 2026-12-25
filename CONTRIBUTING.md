# Contributing

## AI use in pull requests and issues

If you used AI to make a change or write a pull request or issue, list each model's name and version in the description. If your tool doesn't show the model, name the tool and write "model unknown".

## Workspace setup

```bash
git clone https://github.com/JonathanRReed/Apple-MCPs.git
cd Apple-MCPs
uv sync --all-packages --all-extras
```

The workspace installs every server into `.venv/bin`. Each server folder also has a `start.sh` for clients that uses `uv` when available and falls back to a virtual environment.

| Path | Contents |
| --- | --- |
| `Apple-Tools-MCP/` | Unified server, module `apple_agent_mcp`, prefix `APPLE_AGENT_MCP_*` |
| `Apple<Domain>-MCP/` | Standalone servers (Calendar uses `Apple-Calendar-MCP`) |
| `AppleMCPCommon/` | Shared server, discovery, confirmation, and HTTP auth (`apple-mcp-common`) |
| `Companions/` | Home Snapshot, the optional Mac app that saves HomeKit readings |
| `skills/` | The setup skill in the Claude Code and Codex plugin |
| `evals/` | Agent task runner against a fake Mac |
| `scripts/` | Checks, smoke tests, tool snapshots, and release scripts |
| `docs/` | Troubleshooting, compatibility, and publishing guides |

## Checks before finishing

```bash
uv run ruff check .
uv run ty check
uv run --project . python -m pytest
uv run python scripts/tool_snapshot.py
bash scripts/check_bridge_sync.sh
uv run python scripts/protocol_smoke.py
bash scripts/inspector_smoke.sh
```

After changing any tool name, description, or schema, run `uv run python scripts/tool_snapshot.py` and commit both `scripts/tool_snapshot.json` and `Apple-Tools-MCP/src/apple_agent_mcp/tool_schemas.json`.

To run the official MCP conformance suite locally against synthetic fixtures (use `APPLE_AGENT_MCP_CONFORMANCE_MODE=1` for protocol checks only):

```bash
test_token="$(openssl rand -hex 32)"
APPLE_AGENT_MCP_HTTP_TOKEN="$test_token" APPLE_AGENT_MCP_TRANSPORT=streamable-http \
  APPLE_AGENT_MCP_PORT=8765 APPLE_AGENT_MCP_CONFORMANCE_MODE=1 ./Apple-Tools-MCP/start.sh &
server_pid=$!
APPLE_MCP_CONFORMANCE_TOKEN="$test_token" NODE_OPTIONS="--import=./scripts/conformance-auth.mjs" \
  npx -y @modelcontextprotocol/conformance@0.2.0 server --url http://127.0.0.1:8765/mcp --requirements 2026-07-28
kill "$server_pid" && unset test_token server_pid
```

## Security and documentation rules

- Add every new tool in a server with a safety mode to that server's `permissions.py`, or `test_security_boundaries.py` will fail.
- Check scope before existence, resolve paths before checking them, and report a refused path as it was given.
- Report what the app actually did rather than only whether a command returned. If the outcome is unknown, say so and tell the caller to check before retrying.
- Add or update tests for behavior changes, and document any new permission prompt, setting, or user-facing change in the one doc that owns that fact (`SECURITY.md` for modes and limits, `docs/troubleshooting.md` for permissions and error codes, `README.md` for install).
- After changing `README.md`, make the same change in the translations in `docs/i18n/`. A test compares their commands, settings and links. They are machine translations until a fluent speaker has read them, so keep the note at the top until then.

## Manual checks on a real Mac

Before a release, run `uv run python scripts/live_check.py`. It reads a little from each app you have allowed, prints only counts and times, and changes nothing.

When testing changes against live Apple apps:

- Use only your own accounts, your own contact record, and your own test inbox or phone number. Never send mail or messages to someone else's address.
- Label every created reminder, event, note, contact, or file clearly as a test item, and delete test items when finished.
- Call the server's health tool first. Resolve people through Contacts before Mail or Messages, and pass an exact `from_account` when testing Mail sender selection.
- For each app you changed, run one read and one create, change, and delete cycle. Raise Mail, Reminders, or Contacts to `full_access` only for the send or delete steps you intend to verify.
- Test Maps through `maps_health` and native Maps tools rather than shell, `curl`, or another provider. Mark a step blocked or failed if the native server cannot complete it.
