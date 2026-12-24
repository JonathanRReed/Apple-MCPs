<!-- mcp-name: io.github.JonathanRReed/apple-maps-mcp -->

# Apple Maps MCP

Search places, estimate routes and travel times, build links, and open directions in Apple Maps on macOS.

## Install

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/), Python 3.11 or later, and Xcode Command Line Tools (`xcode-select --install`) for the Swift MapKit helper. Run with `uvx apple-maps-mcp`, or add it to Claude Code:

```bash
claude mcp add --transport stdio --scope user apple-maps -- uvx apple-maps-mcp
```

```json
{
  "mcpServers": {
    "apple-maps": {
      "command": "uvx",
      "args": ["apple-maps-mcp"]
    }
  }
}
```

Uses `stdio` by default. Set `APPLE_MAPS_MCP_TRANSPORT=streamable-http` for loopback HTTP ([token setup](https://github.com/JonathanRReed/Apple-MCPs/blob/main/README.md#require-a-token-over-http)).

## Safety modes

Maps has no safety mode and requires no macOS privacy permission.

## Routing and limits

- `transit` directions return distance and travel time only (MapKit does not return transit lines or stops).
- Unroutable places return `ROUTE_NOT_FOUND`, other MapKit failures return `DIRECTIONS_FAILED`, and opening Maps stops after 15 seconds with `OPEN_TIMEOUT`.
- Place searches and directions are sent to Apple through MapKit.

## Links

[Apple-Tools-MCP](https://github.com/JonathanRReed/Apple-MCPs/blob/main/Apple-Tools-MCP/README.md) | [Security](https://github.com/JonathanRReed/Apple-MCPs/blob/main/SECURITY.md) | [Troubleshooting](https://github.com/JonathanRReed/Apple-MCPs/blob/main/docs/troubleshooting.md)
