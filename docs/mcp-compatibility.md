# MCP compatibility

All 11 servers target the [MCP 2026-07-28 specification](https://modelcontextprotocol.io/specification/2026-07-28) using the official Python SDK (`mcp>=2.4.1,<3`, tested on 2.4.1), while keeping support for older client protocol revisions.

## Protocol behavior

- **Schemas and metadata.** Every server exposes JSON Schema inputs, structured output schemas (`outputSchema`), server titles, descriptions, icons, and a website URL.
- **List caching.** Responses for `tools/list`, `prompts/list`, `resources/list`, and `resources/templates/list` carry a five-minute private cache hint (`ttl_ms=300_000`), cleared early by a `list_changed` notification. Resource contents stay uncached.
- **Resource notifications.** Modern protocol sessions use SDK subscription methods, and legacy sessions use session notification methods.
- **Streamable HTTP.** Legacy clients keep session state so GET notification streams remain available, while `2026-07-28` requests use the stateless path. HTTP binds only to loopback, checks `Host` and `Origin` for every loopback address, and requires a bearer token before session creation. Remote access is unsupported. See [Streamable HTTP authentication](../SECURITY.md#streamable-http-authentication).
- **Form elicitation.** Calendar repeating-event scope and Mail, Messages, and System confirmations use `input_required` round trips on `2026-07-28` and `elicitation/create` on earlier revisions. Clients that do not declare form elicitation are never prompted and receive `RECURRING_EVENT_SCOPE_REQUIRED` or `CONFIRMATION_UNAVAILABLE`.

## Packaging and pins

Every domain package pins `apple-mcp-common==X.Y.Z`, and `apple-tools-mcp` pins all ten sibling packages to the exact release version (`==X.Y.Z`) so upgrades move together.

MCPB bundles pack with `@anthropic-ai/mcpb@2.1.2` using the [MCPB manifest 0.4 specification](https://github.com/modelcontextprotocol/mcpb/blob/main/MANIFEST.md). Registry records follow the `2025-12-11` `server.json` schema and validate with `mcp-publisher` `1.8.23`.

## CI checks

- **Conformance.** CI runs the official [conformance runner](https://github.com/modelcontextprotocol/conformance) pinned to `0.2.0` against `APPLE_AGENT_MCP_CONFORMANCE_MODE` synthetic fixtures (which read no local Apple data), once for `2026-07-28` and once for legacy `2025-11-25` with `conformance-baseline.yaml`. On the last commit before the 1.4.0 version bump, all 37 scored `2026-07-28` scenarios passed. The runner also ran 13 scenarios it does not score, and 12 failed: nine for the optional Tasks extension and three pending ones for JSON Schema and HTTP headers. In the legacy run, 57 checks passed and 8 failed, all listed in the baseline.
- **Smoke checks.** `scripts/protocol_smoke.py` and `scripts/bundle_smoke.py` exercise all 11 servers and unpacked bundles in current and legacy modes. `scripts/inspector_smoke.sh` checks every server through `@modelcontextprotocol/inspector@2.20.0`.
- **Tests and audits.** CI runs pytest on macOS (including Python 3.15) and Linux, Ruff, `ty`, Swift typechecking (including Home Snapshot for Mac Catalyst), tool snapshot drift checks, and `zizmor` `1.33.1` on `.github/workflows`.
