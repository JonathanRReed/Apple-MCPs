"""Read one user-configured HomeKit snapshot. Never contact accessories."""

from pathlib import Path
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat

from apple_agent_mcp.config import load_settings
from apple_agent_mcp.models import AppleErrorResponse, AppleToolError

Section = Literal["rooms", "accessories", "scenes"]


class Accessory(BaseModel):
    model_config = ConfigDict(strict=True)
    room: str | None = None
    name: str
    reachable: bool
    readings: dict[str, FiniteFloat] = Field(max_length=128)


class HomeSnapshot(BaseModel):
    captured_at: AwareDatetime
    home: str
    rooms: list[str]
    scenes: list[str]
    accessories: list[Accessory]


def read_home(section: Section, limit: int, room: str | None) -> dict[str, Any] | AppleErrorResponse:
    configured = load_settings().home_snapshot
    if not configured:
        return AppleErrorResponse(
            error=AppleToolError(
                error_code="HOME_DISABLED",
                message="Set APPLE_HOME_SNAPSHOT to the Home Snapshot file path and restart.",
            )
        )
    if room is not None and (not room.strip() or section != "accessories"):
        return AppleErrorResponse(
            error=AppleToolError(error_code="INVALID_ROOM_FILTER", message="Provide a nonblank room name only with accessories.")
        )
    path = Path(configured)
    try:
        if not path.is_absolute() or not path.is_file() or path.stat().st_size > 2_000_000:
            raise ValueError
        snapshot = HomeSnapshot.model_validate_json(path.read_bytes())
    except (OSError, ValueError):
        return AppleErrorResponse(
            error=AppleToolError(
                error_code="INVALID_HOME_SNAPSHOT", message="Refresh Home Snapshot and check the configured file."
            )
        )
    items: list[Any]
    if section == "accessories":
        selected = room.strip().casefold() if room else None
        truncated = False
        items = []
        for item in snapshot.accessories:
            if selected is None or (item.room or "").casefold() == selected:
                if len(items) == limit:
                    truncated = True
                    break
                items.append(item.model_dump())
    else:
        items = snapshot.rooms if section == "rooms" else snapshot.scenes
        truncated = len(items) > limit
    return {
        "ok": True,
        "home": snapshot.home,
        "captured_at": snapshot.captured_at.isoformat(),
        "live": False,
        "section": section,
        "items": items[:limit],
        "truncated": truncated,
    }
