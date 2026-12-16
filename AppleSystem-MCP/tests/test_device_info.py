import asyncio
import json

import pytest

from apple_system_mcp import tools
from apple_system_mcp.config import load_settings
from apple_system_mcp.system_bridge import SystemBridge


@pytest.fixture(autouse=True)
def inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(SystemBridge, "_mac_info", None)
    path = tmp_path / "devices.csv"
    monkeypatch.setenv("APPLE_SYSTEM_MCP_SAFETY_MODE", "safe_readonly")
    monkeypatch.setenv("APPLE_SYSTEM_MCP_DEVICE_INVENTORY", str(path))
    load_settings.cache_clear()
    yield path
    load_settings.cache_clear()


def test_about_mac_and_serial_match(inventory, monkeypatch):
    inventory.write_text("serial_number,model\n")
    hardware = {
        "machine_name": "Mac mini",
        "machine_model": "Mac16,10",
        "chip_type": "Apple M4",
        "physical_memory": "16 GB",
        "serial_number": "PRIVATE123",
        "platform_UUID": "private",
    }

    def profile(self, *args):
        assert args == ("/usr/sbin/system_profiler", "SPHardwareDataType", "-json")
        return json.dumps({"SPHardwareDataType": [hardware]})

    monkeypatch.setattr(SystemBridge, "_run", profile)
    info = asyncio.run(tools.system_get_device_info())
    assert info.source == "this_mac" and info.model_identifier == "Mac16,10"
    assert info == asyncio.run(tools.system_get_device_info(" private123 "))
    assert "private" not in info.model_dump_json().lower()
    missing = asyncio.run(tools.system_get_device_info("OTHER123"))
    assert missing.error.error_code == "DEVICE_NOT_FOUND"
    assert "OTHER123" not in missing.model_dump_json()


def test_inventory_only_returns_device_fields(inventory, monkeypatch):
    inventory.write_text("serial_number,model,owner,os_version\nABC123,Apple Watch,private,12.0\n")
    monkeypatch.setattr(SystemBridge, "_run", lambda *args: pytest.fail("Unexpected Mac lookup"))
    info = asyncio.run(tools.system_get_device_info("abc123"))
    assert info.source == "inventory" and info.model == "Apple Watch" and info.os_version == "12.0"
    assert "private" not in info.model_dump_json() and "ABC123" not in info.model_dump_json()
    assert asyncio.run(tools.system_get_device_info(" ")).error.error_code == "INVALID_SERIAL"


def test_ambiguous_inventory(inventory):
    inventory.write_text("serial_number,model\nABC123,Mac\nabc123,iPhone\n")
    assert asyncio.run(tools.system_get_device_info("ABC123")).error.error_code == "INVALID_DEVICE_INVENTORY"


def test_blank_inventory_fields(inventory):
    inventory.write_text(
        "serial_number,model,model_identifier,model_number,chip,memory,os_version\nEXAMPLE123,Apple Watch Series 9,,, S9 , ,10.0\n"
    )
    info = asyncio.run(tools.system_get_device_info("EXAMPLE123"))
    assert info.chip == "S9" and info.model_identifier is None and info.model_number is None and info.memory is None


def test_without_inventory_caches_only_public_fields(monkeypatch):
    monkeypatch.delenv("APPLE_SYSTEM_MCP_DEVICE_INVENTORY")
    calls = []

    def profile(self, *args):
        calls.append(args)
        return json.dumps(
            {"SPHardwareDataType": [{"machine_name": "Mac", "cpu_type": "Intel", "serial_number": "PRIVATE123"}]}
        )

    monkeypatch.setattr(SystemBridge, "_run", profile)
    assert asyncio.run(tools.system_get_device_info()).chip == "Intel"
    assert asyncio.run(tools.system_get_device_info()).model == "Mac"
    assert len(calls) == 1
    assert "PRIVATE123" not in str(SystemBridge._mac_info)
    assert asyncio.run(tools.system_get_device_info("PRIVATE123")).source == "this_mac"
    assert len(calls) == 2
