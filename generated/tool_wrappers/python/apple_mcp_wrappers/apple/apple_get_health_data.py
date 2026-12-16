from __future__ import annotations

from typing import Any

from .client import MCPToolCaller, call_tool_json


async def apple_get_health_data(
    client: MCPToolCaller,
    metric: str,
    limit: int | None = None,
    start_date: str | None = None,
    end_date: str | None = None
) -> Any:
    """Apple Health and Fitness export

    Read Apple Watch workouts, Activity rings, steps, heart rate, sleep, distance, or active energy from an opt-in iPhone Health export. Newest first. Samples can overlap across devices. No live sync.

    Example:
        await apple_get_health_data(client, metric='workouts', limit=1)
    """
    arguments = {
        "metric": metric,
        "limit": limit,
        "start_date": start_date,
        "end_date": end_date,
    }
    payload = {key: value for key, value in arguments.items() if value is not None}
    return await call_tool_json(client, "apple_get_health_data", payload)
