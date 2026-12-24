import importlib

import pytest

from apple_agent_mcp.tool_list import _SEARCH_INSTRUCTIONS
from apple_mcp_common.safety import untrusted_content_note

# Servers whose tools return text that someone other than the user may have
# written. Maps is left out: it returns Apple Maps results, not user content.
CONTENT_SERVERS = (
    "apple_agent_mcp",
    "apple_calendar_mcp",
    "apple_contacts_mcp",
    "apple_files_mcp",
    "apple_mail_mcp",
    "apple_messages_mcp",
    "apple_notes_mcp",
    "apple_reminders_mcp",
    "apple_shortcuts_mcp",
    "apple_system_mcp",
)


@pytest.mark.parametrize("package", CONTENT_SERVERS)
def test_untrusted_content_warning_ends_within_first_512_characters(package) -> None:
    # Codex reads the first 512 characters of a server's instructions when it
    # decides how to use the server, so the whole warning has to fit there.
    instructions = importlib.import_module(f"{package}.tools").SERVER_INSTRUCTIONS
    if package == "apple_agent_mcp":
        # The short tool list puts its own text in front.
        instructions = _SEARCH_INSTRUCTIONS + instructions
    warning = untrusted_content_note("")
    start = instructions.find(warning)
    assert start != -1, package
    assert start + len(warning) <= 512, package
