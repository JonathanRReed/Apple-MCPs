from __future__ import annotations

import json
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlencode

from apple_maps_mcp.config import load_settings
from apple_mcp_common.native import NativeHelperError, ensure_swift_helper, swift_helper_path


@dataclass(frozen=True)
class MapsBridgeError(Exception):
    error_code: str
    message: str
    suggestion: str | None = None


class AppleMapsBridge:
    def __init__(self, helper_source: Path, helper_binary: Path) -> None:
        self.helper_source = helper_source
        self.helper_binary = helper_binary
        self.timeout_seconds = 20

    def helper_available(self) -> tuple[bool, bool]:
        if not self.helper_source.exists():
            return False, False
        try:
            executable = swift_helper_path(self.helper_source, self.helper_binary)
            return True, stat.S_ISREG(executable.lstat().st_mode)
        except OSError:
            return True, False

    def _ensure_helper(self) -> Path:
        if not self.helper_source.exists():
            raise MapsBridgeError(
                "HELPER_SOURCE_MISSING",
                f"Missing Apple Maps helper source at '{self.helper_source}'.",
                "Reinstall apple-maps-mcp and retry.",
            )
        try:
            return ensure_swift_helper(self.helper_source, self.helper_binary)
        except NativeHelperError as exc:
            suggestion = exc.suggestion or "Confirm Xcode Command Line Tools are installed, then retry."
            raise MapsBridgeError(exc.error_code, str(exc), suggestion) from exc

    def _run_helper(self, command: str, payload: dict[str, object]) -> dict[str, Any]:
        executable = self._ensure_helper()
        try:
            result = subprocess.run(
                [str(executable), command, json.dumps(payload)],
                capture_output=True,
                check=True,
                text=True,
                timeout=self.timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise MapsBridgeError(
                "HELPER_TIMEOUT",
                "Apple Maps helper timed out while waiting for MapKit.",
                "Retry the request, or confirm Maps and Location Services are available on this Mac.",
            ) from exc
        except OSError as exc:
            raise MapsBridgeError(
                "HELPER_UNAVAILABLE",
                f"Could not run the Apple Maps helper '{executable}': {exc}.",
                "This server requires macOS with the compiled Apple Maps helper available.",
            ) from exc
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr.strip() or exc.stdout.strip()
            try:
                failure = json.loads(stderr)
                error = MapsBridgeError(failure["error_code"], failure["message"], failure.get("suggestion"))
            except (ValueError, TypeError, KeyError):
                error = MapsBridgeError("HELPER_FAILED", stderr or "Apple Maps helper failed.", "Retry the request.")
            raise error from exc
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise MapsBridgeError("INVALID_RESPONSE", "Apple Maps helper returned invalid JSON.", "Retry the request.") from exc

    def search_places(self, query: str, limit: int = 5) -> dict[str, Any]:
        return self._run_helper("search-places", {"query": query, "limit": limit})

    def directions(self, origin: str, destination: str, transport: str = "driving") -> dict[str, Any]:
        payload = self._run_helper("directions", {"origin": origin, "destination": destination, "transport": transport})
        payload["maps_url"] = self.maps_url(destination=destination, origin=origin, transport=transport)
        return payload

    def maps_url(self, destination: str, origin: str | None = None, transport: str = "driving") -> str:
        params = {"daddr": destination}
        if origin:
            params["saddr"] = origin
        transport_flag = {"driving": "d", "walking": "w", "transit": "r"}.get(transport, "d")
        params["dirflg"] = transport_flag
        return f"https://maps.apple.com/?{urlencode(params, quote_via=quote_plus)}"


def build_bridge() -> AppleMapsBridge:
    settings = load_settings()
    return AppleMapsBridge(settings.helper_source, settings.helper_binary)
