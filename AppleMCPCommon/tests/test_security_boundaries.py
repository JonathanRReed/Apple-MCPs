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


@pytest.mark.parametrize("host_setting", ["127.0.0.2", "127.42.0.9", "0:0:0:0:0:0:0:1", "Localhost", " localhost "])
def test_every_accepted_loopback_host_refuses_a_foreign_host_and_origin(host_setting) -> None:
    # The SDK turns on Host and Origin checks by itself only for the exact strings
    # 127.0.0.1, localhost and ::1, so any other accepted host used to serve unprotected.
    assert _post(host_setting, {"host": "attacker.example"}) == 421
    assert _post(host_setting, {"host": "127.0.0.1:8000", "origin": "http://attacker.example"}) == 403
    assert _post(host_setting, {"host": "127.0.0.1:8000", "origin": "null"}) == 403


def test_a_server_bound_to_another_loopback_address_still_answers_its_own_clients() -> None:
    assert _post("127.0.0.2", {"host": "127.0.0.2:8000"}) == 200
    assert _post("127.0.0.2", {"host": "127.0.0.2:8000", "origin": "http://127.0.0.2:8000"}) == 200
    assert _post("127.0.0.2", {"host": "127.0.0.1:8000", "origin": "http://localhost:3000"}) == 200
    # On port 80 a client sends the host with no port.
    assert _post("127.0.0.2", {"host": "127.0.0.2", "origin": "http://127.0.0.2"}) == 200
    assert _post("127.0.0.2", {"host": "127.0.0.20"}) == 421
    assert _post("127.0.0.1", {"host": "127.0.0.1.attacker.example"}) == 421


def test_an_explicit_transport_security_setting_is_left_alone() -> None:
    from mcp.server.transport_security import TransportSecuritySettings

    settings = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=["only.example:*"])
    app = AppleMCPServer("test").streamable_http_app(host="127.0.0.1", json_response=True, transport_security=settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.post("/mcp", json=INITIALIZE, headers={"accept": "application/json, text/event-stream", "host": "127.0.0.1:8000"})
    assert response.status_code == 421
