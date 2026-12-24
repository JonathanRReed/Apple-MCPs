"""Streamable HTTP: every server gets loopback, Host/Origin, and bearer-auth checks.

The checks live in ``AppleMCPServer.streamable_http_app``. A server built on
the plain SDK class would bind wherever it was told and skip them.
"""

from __future__ import annotations

import re
import stat
import unittest
from importlib import import_module
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from apple_mcp_common.server import AppleMCPServer

ROOT = Path(__file__).resolve().parents[2]
SERVER_MODULES = sorted(ROOT.glob("*/src/*/tools.py"))
FAKE_TOKEN = "test-server-token_" * 4


class HttpExposureTests(unittest.TestCase):
    def test_every_server_is_built_on_the_shared_server_class(self) -> None:
        self.assertEqual(len(SERVER_MODULES), 11)
        for module in SERVER_MODULES:
            source = module.read_text()
            with self.subTest(module=str(module.relative_to(ROOT))):
                self.assertRegex(source, r"\bApple(MCP|Tools)Server\(")
                self.assertIsNone(re.search(r"(?<!Apple)\bMCPServer\(", source))
                self.assertNotIn("FastMCP(", source)

    def test_the_shared_server_refuses_a_network_host(self) -> None:
        for host in ("0.0.0.0", "::", "192.168.1.2", "example.com"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "loopback"):
                AppleMCPServer("test").streamable_http_app(host=host)


@pytest.mark.parametrize("module", [path.parent.name for path in SERVER_MODULES])
@pytest.mark.parametrize("mode", ["default", "explicit_token"])
def test_server_http_auth_is_required_by_default_and_respects_prefix(module, mode, monkeypatch, tmp_path) -> None:
    tools = import_module(f"{module}.tools")
    server = tools.create_server() if module == "apple_mail_mcp" else tools.mcp
    assert isinstance(server, AppleMCPServer)
    prefix = module.upper()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv(f"{prefix}_HTTP_AUTH", raising=False)
    monkeypatch.delenv(f"{prefix}_HTTP_TOKEN", raising=False)
    if mode == "explicit_token":
        monkeypatch.setenv(f"{prefix}_HTTP_TOKEN", FAKE_TOKEN)

    app = server.streamable_http_app(json_response=True)
    token_path = tmp_path / ".apple-mcps" / "http" / f"{prefix}.token"
    if mode == "default":
        assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
        token = token_path.read_text().strip()
    else:
        assert not (tmp_path / ".apple-mcps").exists()
        token = FAKE_TOKEN

    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
    }
    headers = {
        "accept": "application/json, text/event-stream",
        "authorization": f"Bearer {token}",
    }
    with TestClient(app, base_url="http://localhost") as client:
        unauthenticated = client.post("/mcp", json=initialize, headers={"accept": headers["accept"]})
        assert unauthenticated.status_code == 401
        assert unauthenticated.headers["www-authenticate"] == "Bearer"
        assert "mcp-session-id" not in unauthenticated.headers

        foreign_host = client.post("/mcp", json=initialize, headers={**headers, "host": "example.test"})
        assert foreign_host.status_code == 421

        foreign_origin = client.post("/mcp", json=initialize, headers={**headers, "origin": "http://example.test"})
        assert foreign_origin.status_code == 403

        accepted = client.post("/mcp", json=initialize, headers={**headers, "origin": "http://localhost:3000"})
        assert accepted.status_code == 200
        assert accepted.json()["result"]["serverInfo"]["name"] == server.name


@pytest.mark.parametrize("module", [path.parent.name for path in SERVER_MODULES])
def test_server_http_auth_refuses_opt_out(module, monkeypatch, tmp_path) -> None:
    tools = import_module(f"{module}.tools")
    server = tools.create_server() if module == "apple_mail_mcp" else tools.mcp
    prefix = module.upper()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv(f"{prefix}_HTTP_AUTH", "0")
    monkeypatch.delenv(f"{prefix}_HTTP_TOKEN", raising=False)

    with pytest.raises(ValueError, match=f"{prefix}_HTTP_AUTH"):
        server.streamable_http_app(json_response=True)
    assert not (tmp_path / ".apple-mcps").exists()


if __name__ == "__main__":
    unittest.main()
