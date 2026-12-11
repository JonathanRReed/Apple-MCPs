"""Streamable HTTP enforces bearer authentication and refuses foreign Host and Origin headers.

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

from apple_mcp_common.http_auth import RequireBearerToken
from apple_mcp_common.runtime import require_loopback_host
from apple_mcp_common.server import AppleMCPServer

FAKE_TOKEN = "test-server-token_" * 4

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
}


@pytest.fixture
def explicit_token_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("APPLE_TEST_MCP_HTTP_AUTH", raising=False)
    monkeypatch.setenv("APPLE_TEST_MCP_HTTP_TOKEN", FAKE_TOKEN)
    return FAKE_TOKEN


def _post(host_setting: str, headers: dict[str, str], *, token: str = FAKE_TOKEN) -> int:
    app = AppleMCPServer("test", env_prefix="APPLE_TEST_MCP").streamable_http_app(
        host=require_loopback_host(host_setting),
        json_response=True,
    )
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.post(
            "/mcp",
            json=INITIALIZE,
            headers={
                "accept": "application/json, text/event-stream",
                "authorization": f"Bearer {token}",
                "content-type": "application/json",
                **headers,
            },
        )
    return response.status_code


@pytest.mark.parametrize("host_setting", ["127.0.0.1", "localhost", "::1"])
def test_foreign_host_is_refused(host_setting, explicit_token_env) -> None:
    assert _post(host_setting, {"host": "attacker.example"}, token=explicit_token_env) == 421


@pytest.mark.parametrize("host_setting", ["127.0.0.1", "localhost", "::1"])
@pytest.mark.parametrize("origin", ["http://attacker.example", "null", "https://127.0.0.1.attacker.example"])
def test_foreign_or_null_origin_is_refused(host_setting, origin, explicit_token_env) -> None:
    assert _post(host_setting, {"host": "127.0.0.1:8000", "origin": origin}, token=explicit_token_env) == 403


@pytest.mark.parametrize("origin", ["http://127.0.0.1:8000", "http://localhost:3000"])
def test_loopback_origin_is_accepted(origin, explicit_token_env) -> None:
    assert _post("127.0.0.1", {"host": "127.0.0.1:8000", "origin": origin}, token=explicit_token_env) == 200


@pytest.mark.parametrize("host_setting", ["127.0.0.2", "127.42.0.9", "0:0:0:0:0:0:0:1", "Localhost", " localhost "])
def test_every_accepted_loopback_host_refuses_a_foreign_host_and_origin(host_setting, explicit_token_env) -> None:
    # The SDK turns on Host and Origin checks by itself only for the exact strings
    # 127.0.0.1, localhost and ::1, so any other accepted host used to serve unprotected.
    assert _post(host_setting, {"host": "attacker.example"}, token=explicit_token_env) == 421
    assert _post(host_setting, {"host": "127.0.0.1:8000", "origin": "http://attacker.example"}, token=explicit_token_env) == 403
    assert _post(host_setting, {"host": "127.0.0.1:8000", "origin": "null"}, token=explicit_token_env) == 403


def test_a_server_bound_to_another_loopback_address_still_answers_its_own_clients(explicit_token_env) -> None:
    assert _post("127.0.0.2", {"host": "127.0.0.2:8000"}, token=explicit_token_env) == 200
    assert _post("127.0.0.2", {"host": "127.0.0.2:8000", "origin": "http://127.0.0.2:8000"}, token=explicit_token_env) == 200
    assert _post("127.0.0.2", {"host": "127.0.0.1:8000", "origin": "http://localhost:3000"}, token=explicit_token_env) == 200
    # On port 80 a client sends the host with no port.
    assert _post("127.0.0.2", {"host": "127.0.0.2", "origin": "http://127.0.0.2"}, token=explicit_token_env) == 200
    assert _post("127.0.0.2", {"host": "127.0.0.20"}, token=explicit_token_env) == 421
    assert _post("127.0.0.1", {"host": "127.0.0.1.attacker.example"}, token=explicit_token_env) == 421


@pytest.fixture
def default_auth(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("APPLE_TEST_MCP_HTTP_AUTH", raising=False)
    monkeypatch.delenv("APPLE_TEST_MCP_HTTP_TOKEN", raising=False)
    return tmp_path / ".apple-mcps" / "http" / "APPLE_TEST_MCP.token"


def _authenticated_server() -> AppleMCPServer:
    return AppleMCPServer("test", env_prefix="APPLE_TEST_MCP")


def _authenticated_app():
    return _authenticated_server().streamable_http_app(json_response=True)


def test_http_requires_auth_by_default_before_session_creation(default_auth) -> None:
    server = _authenticated_server()
    app = server.streamable_http_app(json_response=True)
    token = default_auth.read_text().strip()
    session_manager = server._lowlevel_server._session_manager
    assert session_manager is not None

    with TestClient(app, base_url="http://localhost") as client:
        unauthenticated = client.post(
            "/mcp",
            json=INITIALIZE,
            headers={"accept": "application/json, text/event-stream"},
        )
        assert unauthenticated.status_code == 401
        assert unauthenticated.headers["www-authenticate"] == "Bearer"
        assert "mcp-session-id" not in unauthenticated.headers
        assert session_manager._server_instances == {}

        authenticated = client.post(
            "/mcp",
            json=INITIALIZE,
            headers={"accept": "application/json, text/event-stream", "authorization": f"Bearer {token}"},
        )
        assert authenticated.status_code == 200
        assert "mcp-session-id" in authenticated.headers
        assert authenticated.json()["result"]["serverInfo"]["name"] == "test"


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE", "OPTIONS"])
def test_missing_or_invalid_token_gets_the_same_challenge(method, default_auth, caplog) -> None:
    app = _authenticated_app()
    token = default_auth.read_text().strip()

    async def app_with_deadline(scope, receive, send):
        if scope.get("method") == "GET":
            with anyio.fail_after(2):
                await app(scope, receive, send)
        else:
            await app(scope, receive, send)

    with TestClient(app_with_deadline, base_url="http://localhost") as client:
        accepted = client.post(
            "/mcp",
            json=INITIALIZE,
            headers={"accept": "application/json, text/event-stream", "authorization": f"Bearer {token}"},
        )
        session_id = accepted.headers["mcp-session-id"]
        headers = {"mcp-session-id": session_id, "accept": "application/json, text/event-stream"}
        missing = client.request(method, "/mcp", headers=headers)
        wrong = client.request(
            method,
            "/mcp",
            headers={**headers, "authorization": f"Bearer {token}x"},
        )
    assert accepted.json()["result"]["serverInfo"]["name"] == "test"
    assert wrong.status_code == missing.status_code == 401
    assert wrong.headers["www-authenticate"] == missing.headers["www-authenticate"] == "Bearer"
    assert wrong.content == missing.content
    assert token not in wrong.text
    assert token not in caplog.text


def test_auth_reuses_a_private_token_on_restart(default_auth) -> None:
    _authenticated_app()
    token = default_auth.read_text().strip()
    assert len(base64.urlsafe_b64decode(token + "=")) == 32
    assert stat.S_IMODE(default_auth.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(default_auth.stat().st_mode) == 0o600
    with TestClient(_authenticated_app(), base_url="http://localhost") as client:
        response = client.post(
            "/mcp",
            json=INITIALIZE,
            headers={"accept": "application/json, text/event-stream", "authorization": f"Bearer {token}"},
        )
    assert response.status_code == 200
    assert default_auth.read_text().strip() == token


@pytest.mark.parametrize("problem", ["symlink", "foreign owner", "group readable"])
def test_auth_refuses_an_unsafe_token_file(problem, default_auth, monkeypatch) -> None:
    _authenticated_app()
    if problem == "symlink":
        default_auth.rename(default_auth.with_suffix(".target"))
        default_auth.symlink_to(default_auth.with_suffix(".target"))
    elif problem == "foreign owner":
        fstat = os.fstat
        token_stat = default_auth.stat()

        def foreign_owner(fd):
            info = fstat(fd)
            if os.path.samestat(info, token_stat):
                fields = list(info)
                fields[4] = os.geteuid() + 1
                return os.stat_result(fields)
            return info

        monkeypatch.setattr(os, "fstat", foreign_owner)
    else:
        default_auth.chmod(0o640)
    with pytest.raises(ValueError, match=r"regular file owned by you.*chmod 600"):
        _authenticated_app()


def test_invalid_explicit_token_fails_without_echoing_it(default_auth, monkeypatch, caplog) -> None:
    invalid = "private value"
    monkeypatch.setenv("APPLE_TEST_MCP_HTTP_TOKEN", invalid)
    with pytest.raises(ValueError, match="APPLE_TEST_MCP_HTTP_TOKEN") as caught:
        _authenticated_app()
    assert invalid not in str(caught.value)
    assert invalid not in caplog.text
    assert not default_auth.exists()


@pytest.mark.parametrize("auth_setting", [None, "1", "true", "yes", "on"])
def test_explicit_operator_token_works_without_creating_token_file(auth_setting, default_auth, monkeypatch) -> None:
    if auth_setting is not None:
        monkeypatch.setenv("APPLE_TEST_MCP_HTTP_AUTH", auth_setting)
    monkeypatch.setenv("APPLE_TEST_MCP_HTTP_TOKEN", FAKE_TOKEN)
    with TestClient(_authenticated_app(), base_url="http://localhost") as client:
        rejected = client.post("/mcp", json=INITIALIZE, headers={"accept": "application/json, text/event-stream"})
        accepted = client.post(
            "/mcp",
            json=INITIALIZE,
            headers={"accept": "application/json, text/event-stream", "authorization": f"Bearer {FAKE_TOKEN}"},
        )
    assert rejected.status_code == 401
    assert accepted.status_code == 200
    assert not default_auth.parent.exists()


@pytest.mark.parametrize("auth_setting", ["0", "false", "no", "off", "maybe"])
def test_disabling_or_mistyping_http_auth_is_refused(auth_setting, default_auth, monkeypatch) -> None:
    monkeypatch.setenv("APPLE_TEST_MCP_HTTP_AUTH", auth_setting)
    with pytest.raises(ValueError, match="APPLE_TEST_MCP_HTTP_AUTH"):
        _authenticated_app()
    assert not default_auth.parent.exists()

    monkeypatch.setenv("APPLE_TEST_MCP_HTTP_TOKEN", FAKE_TOKEN)
    with pytest.raises(ValueError, match="APPLE_TEST_MCP_HTTP_AUTH"):
        _authenticated_app()
    assert not default_auth.parent.exists()


@pytest.mark.parametrize("env_prefix", [None, "", "   "])
def test_streamable_http_without_env_prefix_has_no_unauthenticated_fallback(env_prefix) -> None:
    with pytest.raises(ValueError, match="env_prefix"):
        AppleMCPServer("test", env_prefix=env_prefix).streamable_http_app(json_response=True)


def test_require_bearer_token_rejects_short_token() -> None:
    async def dummy_app(scope, receive, send) -> None:
        return None

    with pytest.raises(ValueError, match="43 to 512"):
        RequireBearerToken(dummy_app, token=b"short")
