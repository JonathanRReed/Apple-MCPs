from __future__ import annotations

import json
import subprocess
from typing import Annotated

from mcp.types import Annotations, ToolAnnotations
from pydantic import Field

from apple_maps_mcp.config import load_settings
from apple_maps_mcp.maps_bridge import AppleMapsBridge, MapsBridgeError, build_bridge
from apple_maps_mcp.models import DirectionsResponse, ErrorResponse, HealthResponse, MapsLinkResponse, OpenMapsResponse, PlaceRecord, PlaceSearchResponse, ToolError
from apple_mcp_common.discovery import install_search_first_discovery
from apple_mcp_common.prompt_tools import install_prompt_tools
from apple_mcp_common.runtime import mcp_log_level, require_loopback_host
from apple_mcp_common.server import AppleMCPServer

SERVER_INSTRUCTIONS = (
    "Use this server for Apple Maps and travel context on macOS. "
    "Search here when the user wants to find a place, estimate travel time, build an Apple Maps link, or open directions in Apple Maps."
)

_TRANSPORT_DESCRIPTION = "Travel mode: driving, walking or transit. Any other value is treated as driving."
_PLACE_DESCRIPTION = "Place name, address or point of interest, as you would type it into Apple Maps."
_LINK_ORIGIN_DESCRIPTION = "Optional starting place name or address. Omit to start from the user's current location in Maps."
# `open` hands the URL to Maps and returns at once; this only bounds a stalled launch.
_OPEN_TIMEOUT_SECONDS = 15

mcp = AppleMCPServer(
    "Apple Maps MCP",
    title="Apple Maps",
    description="Search places, estimate routes, and build Apple Maps links on macOS.",
    folder="AppleMaps-MCP",
    env_prefix="APPLE_MAPS_MCP",
    instructions=SERVER_INSTRUCTIONS,
    version=load_settings().version,
)


def _bridge() -> AppleMapsBridge:
    return build_bridge()


def _error_response(error_code: str, message: str, suggestion: str | None = None) -> ErrorResponse:
    return ErrorResponse(error=ToolError(error_code=error_code, message=message, suggestion=suggestion))


def _resource_json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True, default=str)


@mcp.resource(
    "maps://status",
    name="maps_status",
    title="Maps Status",
    description="Apple Maps helper availability and supported transport modes.",
    mime_type="application/json",
    annotations=Annotations(audience=["assistant"], priority=0.75),
)
def maps_status_resource() -> str:
    helper_available, helper_compiled = _bridge().helper_available()
    return _resource_json(
        {
            "helper_available": helper_available,
            "helper_compiled": helper_compiled,
            "supported_transports": ["driving", "walking", "transit"],
        }
    )


@mcp.prompt(name="maps_plan_route", title="Plan Route")
def maps_plan_route_prompt() -> str:
    return (
        "Use Apple Maps to find the right destination, estimate travel time, and choose the right transport mode "
        "before scheduling a meeting or sending directions."
    )


@mcp.tool(
    title="Maps Health",
    description="Report the active Apple Maps MCP configuration.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def maps_health() -> HealthResponse:
    settings = load_settings()
    helper_available, helper_compiled = _bridge().helper_available()
    return HealthResponse(
        server_name=settings.server_name,
        version=settings.version,
        helper_available=helper_available,
        helper_compiled=helper_compiled,
        transport=settings.transport,
        capabilities=[
            "search_places",
            "get_directions",
            "build_maps_link",
            "open_directions_in_maps",
            "resources",
            "prompts",
        ],
        supports=["stdio", "streamable-http"],
    )


@mcp.tool(
    title="Maps Permission Guide",
    description="Explain Apple Maps MCP local helper requirements on macOS.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def maps_permission_guide() -> dict[str, object]:
    return {
        "ok": True,
        "domain": "maps",
        "can_prompt_in_app": False,
        "requires_manual_system_settings": False,
        "steps": [
            "Apple Maps MCP uses a local Swift helper for search and routing.",
            "If helper compilation fails, install Xcode command line tools and retry.",
            "Opening a route uses the standard macOS open command with an Apple Maps URL.",
        ],
    }


@mcp.tool(
    title="Search Places",
    description="Search Apple Maps for matching places.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True),
    structured_output=True,
)
def maps_search_places(
    query: Annotated[str, Field(description="What to search for, such as a business name, category (\"coffee near Union Square\") or address.")],
    limit: Annotated[int, Field(description="Maximum number of places to return.")] = 5,
) -> PlaceSearchResponse | ErrorResponse:
    try:
        payload = _bridge().search_places(query=query, limit=limit)
        places = [PlaceRecord(**item) for item in payload.get("places", [])]
        return PlaceSearchResponse(places=places, count=len(places))
    except MapsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Get Directions",
    description="Get the distance and travel time between two places in Apple Maps. For transit it cannot give the lines or stops: open maps_url for those.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True),
    structured_output=True,
)
def maps_get_directions(
    origin: Annotated[str, Field(description="Starting place name or address; the first Apple Maps match is used. Maps does not know where the user is or lives: \"home\" finds a business of that name.")],
    destination: Annotated[str, Field(description="Destination place name or address; the first Apple Maps match is used.")],
    transport: Annotated[str, Field(description=_TRANSPORT_DESCRIPTION)] = "driving",
) -> DirectionsResponse | ErrorResponse:
    try:
        payload = _bridge().directions(origin=origin, destination=destination, transport=transport)
        return DirectionsResponse(
            origin=PlaceRecord(**payload["origin"]),
            destination=PlaceRecord(**payload["destination"]),
            transport=str(payload["transport"]),
            distance_meters=float(payload["distance_meters"]),
            expected_travel_time_seconds=float(payload["expected_travel_time_seconds"]),
            advisory_notices=[str(item) for item in payload.get("advisory_notices", [])],
            maps_url=str(payload["maps_url"]),
        )
    except MapsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)


@mcp.tool(
    title="Build Maps Link",
    description="Build an Apple Maps URL for a destination or route.",
    annotations=ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False),
    structured_output=True,
)
def maps_build_maps_link(
    destination: Annotated[str, Field(description=_PLACE_DESCRIPTION)],
    origin: Annotated[str | None, Field(description=_LINK_ORIGIN_DESCRIPTION)] = None,
    transport: Annotated[str, Field(description=_TRANSPORT_DESCRIPTION)] = "driving",
) -> MapsLinkResponse:
    return MapsLinkResponse(url=_bridge().maps_url(destination=destination, origin=origin, transport=transport))


@mcp.tool(
    title="Open Directions In Maps",
    description="Open directions in the Apple Maps app.",
    annotations=ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True),
    structured_output=True,
)
def maps_open_directions_in_maps(
    destination: Annotated[str, Field(description=_PLACE_DESCRIPTION)],
    origin: Annotated[str | None, Field(description=_LINK_ORIGIN_DESCRIPTION)] = None,
    transport: Annotated[str, Field(description=_TRANSPORT_DESCRIPTION)] = "driving",
) -> OpenMapsResponse | ErrorResponse:
    try:
        url = _bridge().maps_url(destination=destination, origin=origin, transport=transport)
        subprocess.run(["open", url], capture_output=True, check=True, text=True, timeout=_OPEN_TIMEOUT_SECONDS)
        return OpenMapsResponse(opened=True, url=url)
    except MapsBridgeError as exc:
        return _error_response(exc.error_code, exc.message, exc.suggestion)
    except subprocess.TimeoutExpired:
        return _error_response(
            "OPEN_TIMEOUT",
            f"The 'open' command did not finish within {_OPEN_TIMEOUT_SECONDS} seconds.",
            "Maps may still open. Check the Maps app before retrying.",
        )
    except subprocess.CalledProcessError:
        return _error_response("OPEN_FAILED", "Failed to open Apple Maps.", "Retry the request.")
    except OSError:
        return _error_response("OPEN_UNAVAILABLE", "Could not run the 'open' command.", "This server requires macOS with the 'open' command available.")


install_prompt_tools(mcp, domain="maps")
TOOL_DISCOVERY = install_search_first_discovery(
    mcp,
    server_name="Apple Maps MCP",
    domain="maps",
)


def main() -> None:
    settings = load_settings()
    if settings.transport == "stdio":
        mcp.run(transport="stdio")
        return
    mcp.settings.log_level = mcp_log_level(settings.log_level)
    mcp.run(
        transport="streamable-http",
        host=require_loopback_host(settings.host),
        port=settings.port,
        json_response=True,
        stateless_http=False,
    )
