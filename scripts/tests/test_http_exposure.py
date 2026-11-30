"""Streamable HTTP: every server gets the loopback and Host/Origin checks.

The checks live in ``AppleMCPServer.streamable_http_app``. A server built on
the plain SDK class would bind wherever it was told and skip them.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
