"""Streamable HTTP refuses foreign Host and Origin headers, as SECURITY.md says.

Every server's main() serves ``mcp.run(transport="streamable-http",
host=require_loopback_host(...), json_response=True)``, and the SDK builds the
app from that host. These tests build the same app for an empty test server
and send requests in process: no socket is opened and no Apple app is involved.
"""

from __future__ import annotations

import base64
import os
import stat

import anyio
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


@pytest.fixture
def enabled_auth(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("APPLE_TEST_MCP_HTTP_AUTH", "1")
    monkeypatch.delenv("APPLE_TEST_MCP_HTTP_TOKEN", raising=False)
    return tmp_path / ".apple-mcps" / "http" / "APPLE_TEST_MCP.token"


def _authenticated_app():
    return AppleMCPServer("test", env_prefix="APPLE_TEST_MCP").streamable_http_app(json_response=True)


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE", "OPTIONS"])
def test_missing_or_invalid_token_gets_the_same_challenge(method, enabled_auth, caplog) -> None:
    app = _authenticated_app()
    token = enabled_auth.read_text().strip()

    async def app_with_deadline(scope, receive, send):
        if scope.get("method") == "GET":
            with anyio.fail_after(2):
                await app(scope, receive, send)
        else:
            await app(scope, receive, send)

    with TestClient(app_with_deadline, base_url="http://localhost") as client:
        accepted = client.post(
            "/mcp", json=INITIALIZE,
            headers={"accept": "application/json, text/event-stream", "authorization": f"Bearer {token}"},
        )
        session_id = accepted.headers["mcp-session-id"]
        headers = {"mcp-session-id": session_id, "accept": "application/json, text/event-stream"}
        missing = client.request(method, "/mcp", headers=headers)
        wrong = client.request(
            method, "/mcp", headers={**headers, "authorization": f"Bearer {token}x"},
        )
    assert accepted.json()["result"]["serverInfo"]["name"] == "test"
    assert wrong.status_code == missing.status_code == 401
    assert wrong.headers["www-authenticate"] == missing.headers["www-authenticate"] == "Bearer"
    assert wrong.content == missing.content
    assert token not in wrong.text
    assert token not in caplog.text


def test_auth_reuses_a_private_token_on_restart(enabled_auth) -> None:
    _authenticated_app()
    token = enabled_auth.read_text().strip()
    assert len(base64.urlsafe_b64decode(token + "=")) == 32
    assert stat.S_IMODE(enabled_auth.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(enabled_auth.stat().st_mode) == 0o600
    with TestClient(_authenticated_app(), base_url="http://localhost") as client:
        response = client.post(
            "/mcp", json=INITIALIZE,
            headers={"accept": "application/json, text/event-stream", "authorization": f"Bearer {token}"},
        )
    assert response.status_code == 200
    assert enabled_auth.read_text().strip() == token


@pytest.mark.parametrize("problem", ["symlink", "foreign owner", "group readable"])
def test_auth_refuses_an_unsafe_token_file(problem, enabled_auth, monkeypatch) -> None:
    _authenticated_app()
    if problem == "symlink":
        enabled_auth.rename(enabled_auth.with_suffix(".target"))
        enabled_auth.symlink_to(enabled_auth.with_suffix(".target"))
    elif problem == "foreign owner":
        fstat = os.fstat
        token_stat = enabled_auth.stat()

        def foreign_owner(fd):
            info = fstat(fd)
            if os.path.samestat(info, token_stat):
                fields = list(info)
                fields[4] = os.geteuid() + 1
                return os.stat_result(fields)
            return info

        monkeypatch.setattr(os, "fstat", foreign_owner)
    else:
        enabled_auth.chmod(0o640)
    with pytest.raises(ValueError, match=r"regular file owned by you.*chmod 600"):
        _authenticated_app()


def test_invalid_explicit_token_fails_without_echoing_it(enabled_auth, monkeypatch, caplog) -> None:
    invalid = "private value"
    monkeypatch.setenv("APPLE_TEST_MCP_HTTP_TOKEN", invalid)
    with pytest.raises(ValueError, match="APPLE_TEST_MCP_HTTP_TOKEN") as caught:
        _authenticated_app()
    assert invalid not in str(caught.value)
    assert invalid not in caplog.text
    assert not enabled_auth.exists()


def test_a_token_without_the_switch_still_requires_it(enabled_auth, monkeypatch) -> None:
    monkeypatch.delenv("APPLE_TEST_MCP_HTTP_AUTH")
    monkeypatch.setenv("APPLE_TEST_MCP_HTTP_TOKEN", "test-server-token_" * 4)
    with TestClient(_authenticated_app(), base_url="http://localhost") as client:
        response = client.post("/mcp", json=INITIALIZE, headers={"accept": "application/json, text/event-stream"})
    assert response.status_code == 401

    monkeypatch.setenv("APPLE_TEST_MCP_HTTP_AUTH", "0")
    with pytest.raises(ValueError, match="APPLE_TEST_MCP_HTTP_AUTH=1"):
        _authenticated_app()
