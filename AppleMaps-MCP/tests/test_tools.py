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
