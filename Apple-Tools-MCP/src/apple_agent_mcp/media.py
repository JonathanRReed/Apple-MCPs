"""Bounded reads and explicit playback commands through macOS Automation."""

import json
import subprocess
from pathlib import Path
from typing import Any, Literal

from apple_agent_mcp.config import load_settings
from apple_agent_mcp.models import AppleErrorResponse, AppleToolError
from apple_mcp_common.apple_events import classify_apple_event_error


def _error(code: str, message: str) -> AppleErrorResponse:
    return AppleErrorResponse(error=AppleToolError(error_code=code, message=message))


def media_request(
    app: Literal["Photos", "Music"], action: str, query: str = "", limit: int = 10
) -> dict[str, Any] | AppleErrorResponse:
    settings = load_settings()
    if app == "Photos" and not settings.photos_enabled:
        return _error("PHOTOS_DISABLED", "Set APPLE_PHOTOS_ENABLED=1 and restart to allow Photos metadata reads.")
    if app == "Music":
        if settings.music_mode not in {"read", "playback"}:
            return _error("MUSIC_DISABLED", "Set APPLE_MUSIC_MODE=read or playback and restart to use Music.")
        if action not in {"search", "status", "playlists", "playlist"} and settings.music_mode != "playback":
            return _error("PLAYBACK_DISABLED", "Playback requires APPLE_MUSIC_MODE=playback.")
    query = query.strip()
    if (action in {"search", "album", "playlist"}) != bool(query):
        return _error("INVALID_QUERY", "Provide a query only for search, album or playlist.")
    if action == "playlist" and not (query.isascii() and query.isdecimal() and len(query) <= 10):
        return _error("INVALID_PLAYLIST", "Use a numeric ID from the playlists list.")
    return _run_media(app, action, query, limit)


def _run_media(app: str, action: str, query: str, limit: int) -> dict[str, Any] | AppleErrorResponse:
    request = json.dumps({"app": app, "action": action, "query": query, "limit": limit})
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-l", "JavaScript", str(Path(__file__).with_name("media.js")), request],
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        if result.returncode:
            failure = classify_apple_event_error(result.stderr, app)
            if failure:
                return _error(failure.kind.upper(), failure.suggestion)
            return _error("MEDIA_UNAVAILABLE", f"Check {app} and its library, then verify the requested item.")
        payload = json.loads(result.stdout)
        if not isinstance(payload, dict):
            raise ValueError
        return {"ok": True, **payload}
    except subprocess.TimeoutExpired:
        return _error("MEDIA_TIMEOUT", f"Check {app} before retrying. The request may still complete.")
    except (ValueError, OSError):
        return _error("MEDIA_UNAVAILABLE", f"Could not read a response from {app} on macOS.")
