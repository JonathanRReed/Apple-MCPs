from apple_maps_mcp import tools


class StubBridge:
    def helper_available(self):
        return True, True

    def search_places(self, query: str, limit: int = 5):
        return {"places": [{"name": "Coffee Shop", "address": "123 Main St", "latitude": 30.0, "longitude": -97.0, "phone": None, "url": None}]}

    def directions(self, origin: str, destination: str, transport: str = "driving"):
        return {
            "origin": {"name": origin, "address": origin, "latitude": 30.0, "longitude": -97.0, "phone": None, "url": None},
            "destination": {"name": destination, "address": destination, "latitude": 30.1, "longitude": -97.1, "phone": None, "url": None},
            "transport": transport,
            "distance_meters": 1000,
            "expected_travel_time_seconds": 600,
            "advisory_notices": [],
            "maps_url": "https://maps.apple.com/?daddr=Coffee+Shop",
        }

    def maps_url(self, destination: str, origin: str | None = None, transport: str = "driving"):
        return "https://maps.apple.com/?daddr=Coffee+Shop"


def test_maps_search_places(monkeypatch):
    monkeypatch.setattr(tools, "_bridge", lambda: StubBridge())
    result = tools.maps_search_places("coffee")
    assert result.ok is True
    assert result.count == 1
    assert result.places[0].name == "Coffee Shop"


def test_maps_build_maps_link(monkeypatch):
    monkeypatch.setattr(tools, "_bridge", lambda: StubBridge())
    result = tools.maps_build_maps_link("Coffee Shop")
    assert result.url.startswith("https://maps.apple.com/")


def test_open_directions_bounds_the_open_command(monkeypatch):
    # Every other subprocess here has a deadline; this one could hold the tool call open forever.
    import subprocess

    calls: list[dict[str, object]] = []

    def stalled_open(command, **kwargs):
        calls.append({"command": command, **kwargs})
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(tools, "_bridge", lambda: StubBridge())
    monkeypatch.setattr(tools.subprocess, "run", stalled_open)

    result = tools.maps_open_directions_in_maps("Coffee Shop")

    assert calls[0]["command"] == ["open", "https://maps.apple.com/?daddr=Coffee+Shop"]
    assert calls[0]["timeout"] == tools._OPEN_TIMEOUT_SECONDS
    assert result.ok is False
    assert result.error.error_code == "OPEN_TIMEOUT"
    assert "before retrying" in result.error.suggestion


def test_open_directions_reports_success(monkeypatch):
    monkeypatch.setattr(tools, "_bridge", lambda: StubBridge())
    monkeypatch.setattr(tools.subprocess, "run", lambda command, **kwargs: None)

    result = tools.maps_open_directions_in_maps("Coffee Shop")

    assert result.opened is True
    assert result.url == "https://maps.apple.com/?daddr=Coffee+Shop"


def test_maps_status_resource(monkeypatch):
    monkeypatch.setattr(tools, "_bridge", lambda: StubBridge())
    payload = tools.maps_status_resource()
    assert "\"helper_available\": true" in payload
    assert "\"driving\"" in payload


def test_main_uses_streamable_http(monkeypatch):
    monkeypatch.setenv("APPLE_MAPS_MCP_TRANSPORT", "streamable-http")
    monkeypatch.setenv("APPLE_MAPS_MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("APPLE_MAPS_MCP_PORT", "8765")
    monkeypatch.setenv("APPLE_MAPS_MCP_LOG_LEVEL", "DEBUG")
    tools.load_settings.cache_clear()

    captured = {}

    def fake_run(*, transport: str, host: str, port: int, json_response: bool, stateless_http: bool):
        captured["transport"] = transport
        captured["host"] = host
        captured["port"] = port
        captured["json_response"] = json_response
        captured["stateless_http"] = stateless_http
        captured["log_level"] = tools.mcp.settings.log_level

    monkeypatch.setattr(tools.mcp, "run", fake_run)

    tools.main()

    assert captured == {
        "transport": "streamable-http",
        "host": "127.0.0.1",
        "port": 8765,
        "json_response": True,
        "stateless_http": False,
        "log_level": "DEBUG",
    }


def test_main_falls_back_to_info_for_unknown_log_level(monkeypatch) -> None:
    from dataclasses import replace

    from apple_maps_mcp import tools as server_tools

    calls: list[dict[str, object]] = []
    settings = replace(server_tools.load_settings(), transport="streamable-http", log_level="VERBOSE")
    monkeypatch.setattr(server_tools, "load_settings", lambda: settings)
    monkeypatch.setattr(server_tools.mcp.settings, "log_level", "INFO")
    monkeypatch.setattr(server_tools.mcp, "run", lambda **kwargs: calls.append(kwargs))

    server_tools.main()

    assert calls and calls[0]["transport"] == "streamable-http"
    assert server_tools.mcp.settings.log_level == "INFO"
    assert server_tools._mcp_log_level(" warn ") == "WARNING"
