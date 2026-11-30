"""Streamable HTTP refuses foreign Host and Origin headers, as SECURITY.md says.

Every server's main() serves ``mcp.run(transport="streamable-http",
host=require_loopback_host(...), json_response=True)``, and the SDK builds the
app from that host. These tests build the same app for an empty test server
and send requests in process: no socket is opened and no Apple app is involved.
"""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from apple_mcp_common.runtime import require_loopback_host
from apple_mcp_common.server import AppleMCPServer

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
}


def _post(host_setting: str, headers: dict[str, str]) -> int:
    app = AppleMCPServer("test").streamable_http_app(host=require_loopback_host(host_setting), json_response=True)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.post(
            "/mcp",
            json=INITIALIZE,
            headers={"accept": "application/json, text/event-stream", "content-type": "application/json", **headers},
        )
    return response.status_code


@pytest.mark.parametrize("host_setting", ["127.0.0.1", "localhost", "::1"])
def test_foreign_host_is_refused(host_setting) -> None:
    assert _post(host_setting, {"host": "attacker.example"}) == 421


@pytest.mark.parametrize("host_setting", ["127.0.0.1", "localhost", "::1"])
@pytest.mark.parametrize("origin", ["http://attacker.example", "null", "https://127.0.0.1.attacker.example"])
def test_foreign_or_null_origin_is_refused(host_setting, origin) -> None:
    assert _post(host_setting, {"host": "127.0.0.1:8000", "origin": origin}) == 403


@pytest.mark.parametrize("origin", ["http://127.0.0.1:8000", "http://localhost:3000"])
def test_loopback_origin_is_accepted(origin) -> None:
    # Documented limit: a page served from localhost or 127.0.0.1 is accepted.
    assert _post("127.0.0.1", {"host": "127.0.0.1:8000", "origin": origin}) == 200


@pytest.mark.parametrize("host_setting", ["0:0:0:0:0:0:0:1", "Localhost", " localhost "])
def test_every_accepted_spelling_of_a_loopback_host_refuses_a_foreign_host(host_setting) -> None:
    # The SDK turns on Host and Origin checks only for the exact strings
    # 127.0.0.1, localhost and ::1, so another spelling used to serve unprotected.
    assert _post(host_setting, {"host": "attacker.example"}) == 421
    assert _post(host_setting, {"host": "127.0.0.1:8000", "origin": "http://attacker.example"}) == 403


@pytest.mark.parametrize("host_setting", ["127.0.0.2", "127.42.0.9", "::ffff:127.0.0.1"])
def test_other_loopback_addresses_are_refused_instead_of_served_unprotected(host_setting) -> None:
    with pytest.raises(ValueError, match="::1 or localhost"):
        require_loopback_host(host_setting)
