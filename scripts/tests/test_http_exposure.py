"""Streamable HTTP: every server gets the loopback and Host/Origin checks.

The checks live in ``AppleMCPServer.streamable_http_app``. A server built on
the plain SDK class would bind wherever it was told and skip them.
"""

from __future__ import annotations

import re
import unittest
from importlib import import_module
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from apple_mcp_common.server import AppleMCPServer

ROOT = Path(__file__).resolve().parents[2]
SERVER_MODULES = sorted(ROOT.glob("*/src/*/tools.py"))


class HttpExposureTests(unittest.TestCase):
    def test_every_server_is_built_on_the_shared_server_class(self) -> None:
        self.assertEqual(len(SERVER_MODULES), 11)
        for module in SERVER_MODULES:
            source = module.read_text()
            with self.subTest(module=str(module.relative_to(ROOT))):
                self.assertRegex(source, r"\bAppleMCPServer\(")
                self.assertIsNone(re.search(r"(?<!Apple)\bMCPServer\(", source))
                self.assertNotIn("FastMCP(", source)

    def test_the_shared_server_refuses_a_network_host(self) -> None:
        for host in ("0.0.0.0", "::", "192.168.1.2", "example.com"):
            with self.subTest(host=host), self.assertRaisesRegex(ValueError, "loopback"):
                AppleMCPServer("test").streamable_http_app(host=host)


@pytest.mark.parametrize("module", [path.parent.name for path in SERVER_MODULES])
@pytest.mark.parametrize("enabled", [False, True], ids=["off", "on"])
def test_server_http_auth_respects_its_environment_prefix(module, enabled, monkeypatch, tmp_path) -> None:
    tools = import_module(f"{module}.tools")
    server = tools.create_server() if module == "apple_mail_mcp" else tools.mcp
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv(f"{module.upper()}_HTTP_AUTH", raising=False)
    monkeypatch.delenv(f"{module.upper()}_HTTP_TOKEN", raising=False)
    if enabled:
        monkeypatch.setenv(f"{module.upper()}_HTTP_AUTH", "1")
        monkeypatch.setenv(f"{module.upper()}_HTTP_TOKEN", "test-server-token_" * 4)

    app = server.streamable_http_app(json_response=True)
    initialize = {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
    }
    headers = {"accept": "application/json, text/event-stream"}
    if enabled:
        headers["authorization"] = "Bearer " + "test-server-token_" * 4
    with TestClient(app, base_url="http://localhost") as client:
        response = client.post("/mcp", json=initialize, headers={"accept": headers["accept"]})
        assert response.status_code == (401 if enabled else 200)
        response = client.post("/mcp", json=initialize, headers={**headers, "host": "example.test"})
        assert response.status_code == 421
        response = client.post("/mcp", json=initialize, headers={**headers, "origin": "http://example.test"})
        assert response.status_code == 403
        response = client.post("/mcp", json=initialize, headers={**headers, "origin": "http://localhost:3000"})
        assert response.status_code == 200
        assert response.json()["result"]["serverInfo"]["name"] == server.name
    assert not (tmp_path / ".apple-mcps").exists()


if __name__ == "__main__":
    unittest.main()
