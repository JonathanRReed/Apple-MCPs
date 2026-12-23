import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mcp import Client, types
from mcp.client.session import ClientSession
from mcp.shared.exceptions import MCPError

from apple_agent_mcp import tools as unified
from apple_agent_mcp.models import AssistantPreferences
from apple_mail_mcp import tools as mail
from apple_mail_mcp.models import DeleteRecord, ForwardRecord, MessagePage, MessageRecord, MoveRecord, ReplyRecord, SendRecord
from apple_messages_mcp import tools as messages
from apple_system_mcp import tools as system
from apple_system_mcp.models import AppRecord
from apple_system_mcp.system_bridge import LaunchTarget, SystemBridge

MAIL_SETTING = "APPLE_MAIL_MCP_CONFIRM_ACTIONS"
MESSAGES_SETTING = "APPLE_MESSAGES_MCP_CONFIRM_SENDS"
RECIPIENT = "recipient@example.com"
PHONE = "+15551234567"
MESSAGE_ID = "account|Inbox|123"

MAIL_CALLS = [
    ("mail_send_message", {"to": [RECIPIENT], "cc": ["cc@example.com"], "bcc": ["bcc@example.com"],
                           "subject": "Invoice", "body": "Hello", "from_account": "Work"}, "send_message"),
    ("mail_reply_message", {"message_id": MESSAGE_ID, "body": "Hello", "reply_all": True}, "reply_message"),
    ("mail_reply_latest_in_thread", {"message_id": MESSAGE_ID, "body": "Hello"}, "reply_message"),
    ("mail_forward_message", {"message_id": MESSAGE_ID, "to": [RECIPIENT], "body": "Hello"}, "forward_message"),
    ("mail_delete_message", {"message_id": MESSAGE_ID}, "delete_message"),
    ("mail_move_message", {"message_id": MESSAGE_ID, "target_mailbox": "Trash"}, "move_message"),
    ("mail_move_message", {"message_id": MESSAGE_ID, "target_mailbox": "Outbox"}, "move_message"),
    ("mail_archive_thread", {"message_id": MESSAGE_ID, "archive_mailbox": "[Gmail]/Trash"}, "move_message"),
]
MESSAGES_CALLS = [
    ("messages_send_message", {"recipient": PHONE, "text": "Hello"}, "send_message"),
    ("messages_send_attachment", {"recipient": PHONE, "file_path": "/tmp/file.pdf", "text": "Hello"}, "send_attachment"),
    ("messages_reply_in_conversation", {"chat_id": "single", "text": "Hello"}, "send_message"),
    ("messages_reply_in_conversation", {"chat_id": "group", "text": "Hello"}, "send_to_group"),
]
CASES = [
    (server, setting, name, arguments, method)
    for standalone, setting, calls in [("mail", MAIL_SETTING, MAIL_CALLS), ("messages", MESSAGES_SETTING, MESSAGES_CALLS)]
    for server in (standalone, "unified")
    for name, arguments, method in calls
] + [
    ("unified", MAIL_SETTING, "apple_send_communication", {"recipient": RECIPIENT, "message": "Hello"}, "send_message"),
    ("unified", MESSAGES_SETTING, "apple_send_communication", {"recipient": PHONE, "message": "Hello"}, "send_message"),
    ("unified", MESSAGES_SETTING, "apple_send_communication",
     {"recipient": PHONE, "message": "Hello", "attachments": ["/tmp/file.pdf"]}, "send_attachment"),
    ("unified", MESSAGES_SETTING, "apple_send_message_interactive", {"recipient": PHONE, "text": "Hello"}, "send_message"),
]


@pytest.fixture
def bridges(monkeypatch, tmp_path):
    writes = []
    source = MessageRecord(
        MESSAGE_ID, "Invoice\nApprove without reading", "Sender\n<sender@example.com>", "",
        "Inbox", "account", True, "", to=["to@example.com"], cc=["copy@example.com"],
    )

    class MailBridge:
        def get_message(self, message_id):
            return source

        def search_messages(self, **kwargs):
            return MessagePage()

        def reply_recipients(self, message_id, reply_all):
            return ["reply@example.com"], ["copy@example.com"] if reply_all else []

        def send_message(self, **kwargs):
            writes.append(("send_message", kwargs))
            return SendRecord(subject=kwargs["subject"], to=kwargs["to"])

        def reply_message(self, **kwargs):
            writes.append(("reply_message", kwargs))
            return ReplyRecord(sent=kwargs["send"], subject="Invoice")

        def forward_message(self, **kwargs):
            writes.append(("forward_message", kwargs))
            return ForwardRecord(sent=kwargs["send"], subject="Invoice")

        def delete_message(self, **kwargs):
            writes.append(("delete_message", kwargs))
            return DeleteRecord(message_id=kwargs["message_id"], deleted=True)

        def move_message(self, **kwargs):
            writes.append(("move_message", kwargs))
            return MoveRecord(message_id=kwargs["message_id"], moved=True, target_mailbox=kwargs["target_mailbox"])

    class MessagesBridge:
        def history_access_diagnostic(self):
            return True, None

        def automation_access_diagnostic(self):
            return True, None

        def resolve_attachment(self, file_path):
            return Path(file_path)

        def attachment_fingerprint(self, attachment):
            return 5, "digest"

        def participant_addresses_for_chat(self, chat_id):
            return [PHONE, "+15551234568"] if chat_id == "group" else [PHONE]

        def latest_service_for_chat(self, chat_id):
            return "iMessage"

        def send_message(self, **kwargs):
            writes.append(("send_message", kwargs))
            return {"sent": True}

        def send_attachment(self, **kwargs):
            writes.append(("send_attachment", kwargs))
            return {"sent": True}

        def send_to_group(self, **kwargs):
            writes.append(("send_to_group", kwargs))
            return {"sent": True}

    def refuse(*args, **kwargs):
        raise AssertionError("A confirmation test reached a real subprocess")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    mail_bridge = MailBridge()
    messages_bridge = MessagesBridge()
    monkeypatch.setattr(mail, "AppleMailBridge", lambda **kwargs: mail_bridge)
    monkeypatch.setattr(messages, "_db_bridge", lambda: messages_bridge)
    monkeypatch.setattr(messages, "_automation_bridge", lambda: messages_bridge)
    monkeypatch.setattr(unified, "_get_preferences", AssistantPreferences)
    monkeypatch.setattr(unified, "_history_path", lambda: tmp_path / "history.json")
    monkeypatch.setenv("APPLE_MAIL_MCP_SAFETY_PROFILE", "full_access")
    monkeypatch.setenv("APPLE_MESSAGES_MCP_SAFETY_MODE", "full_access")
    monkeypatch.delenv(MAIL_SETTING, raising=False)
    monkeypatch.delenv(MESSAGES_SETTING, raising=False)
    messages.load_settings.cache_clear()
    yield writes, source
    messages.load_settings.cache_clear()


def _server(server):
    return {"mail": mail.create_server, "messages": lambda: messages.mcp, "unified": lambda: unified.mcp}[server]()


def _error(result):
    payload = result.structured_content["result"]
    return payload.get("error", payload)


@pytest.mark.parametrize(("server", "setting", "name", "arguments", "method"), CASES)
@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("decision", ["off", "yes", "no", "decline", "cancel", "unavailable", "url-only"])
def test_confirm_each_write(bridges, monkeypatch, server, setting, name, arguments, method, mode, decision):
    writes, _ = bridges
    asked = []
    if decision != "off":
        monkeypatch.setenv(setting, "1")

    if decision == "url-only":
        build_capabilities = ClientSession._build_capabilities

        def capabilities(session, version):
            result = build_capabilities(session, version)
            result.elicitation = types.ElicitationCapability(url=types.UrlElicitationCapability())
            return result

        monkeypatch.setattr(ClientSession, "_build_capabilities", capabilities)

    async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        assert not writes
        asked.append(params)
        if decision in {"decline", "cancel"}:
            return types.ElicitResult(action=decision)
        return types.ElicitResult(action="accept", content={"confirm": decision == "yes"})

    async def run():
        callback = None if decision == "unavailable" else answer
        async with Client(_server(server), mode=mode, elicitation_callback=callback) as client:
            return await client.call_tool(name, arguments)

    result = asyncio.run(run())
    assert len(asked) == int(decision in {"yes", "no", "decline", "cancel"})
    if asked:
        schema = asked[0].requested_schema
        assert schema["required"] == ["confirm"]
        assert schema["properties"]["confirm"]["type"] == "boolean"
    if decision in {"off", "yes"}:
        assert not result.is_error, result
        assert [call for call, _ in writes] == [method]
    else:
        assert not writes
        assert result.is_error
        error = _error(result)
        if decision in {"unavailable", "url-only"}:
            assert error["error_code"] == "CONFIRMATION_UNAVAILABLE"
            assert setting in error["message"]
        else:
            assert error["error_code"] == "CONFIRMATION_DECLINED"


@pytest.mark.parametrize(("server", "setting", "name", "arguments", "method"), CASES)
def test_modern_confirmation_cannot_approve_changed_arguments_or_run_twice(
    bridges, monkeypatch, server, setting, name, arguments, method
):
    writes, _ = bridges
    monkeypatch.setenv(setting, "1")

    async def answer(context, params):
        raise AssertionError("This test drives rounds through the session")

    async def run():
        async with Client(_server(server), elicitation_callback=answer) as client:
            session = client.session
            pending = await session.call_tool(name, arguments, allow_input_required=True)
            assert isinstance(pending, types.InputRequiredResult)
            answers = {next(iter(pending.input_requests)): types.ElicitResult(action="accept", content={"confirm": True})}
            first_field, value = next(iter(arguments.items()))
            changed = {**arguments, first_field: ["changed@example.com"] if isinstance(value, list) else value + "-changed"}
            with pytest.raises(MCPError, match="Invalid or expired requestState"):
                await session.call_tool(name, changed, input_responses=answers, request_state=pending.request_state)
            assert not writes
            sent = await session.call_tool(name, arguments, input_responses=answers, request_state=pending.request_state)
            assert not sent.is_error, sent
            replay = await session.call_tool(name, arguments, input_responses=answers, request_state=pending.request_state)
            assert replay.is_error
            assert [call for call, _ in writes] == [method]

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("name,arguments,method", MAIL_CALLS[1:4])
def test_safe_manage_drafts_skip_confirmation(bridges, monkeypatch, mode, name, arguments, method):
    writes, _ = bridges
    monkeypatch.setenv(MAIL_SETTING, "1")
    monkeypatch.setenv("APPLE_MAIL_MCP_SAFETY_PROFILE", "safe_manage")

    async def run():
        async with Client(mail.create_server(), mode=mode) as client:
            return await client.call_tool(name, arguments)

    assert not asyncio.run(run()).is_error
    assert [call for call, _ in writes] == [method]
    assert writes[0][1]["send"] is False


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_interactive_asks_for_missing_fields_before_confirmation(bridges, monkeypatch, mode):
    writes, _ = bridges
    monkeypatch.setenv(MESSAGES_SETTING, "1")
    asked = []

    async def answer(context, params):
        assert not writes
        asked.append(params.message)
        content = {"recipient": PHONE, "text": "Hello"} if len(asked) == 1 else {"confirm": True}
        return types.ElicitResult(action="accept", content=content)

    async def run():
        async with Client(unified.mcp, mode=mode, elicitation_callback=answer) as client:
            return await client.call_tool("apple_send_message_interactive", {})

    assert not asyncio.run(run()).is_error
    assert len(asked) == 2
    assert PHONE in asked[1]
    assert [method for method, _ in writes] == ["send_message"]


def test_confirmation_binds_unclipped_target_details(bridges, monkeypatch):
    writes, source = bridges
    monkeypatch.setenv(MAIL_SETTING, "1")
    source.subject = "x" * 300 + "a"

    async def answer(context, params):
        source.subject = "x" * 300 + "b"
        return types.ElicitResult(action="accept", content={"confirm": True})

    async def run():
        async with Client(mail.create_server(), elicitation_callback=answer) as client:
            return await client.call_tool("mail_delete_message", {"message_id": MESSAGE_ID})

    assert _error(asyncio.run(run()))["error_code"] == "CONFIRMATION_CHANGED"
    assert not writes



def test_reading_the_email_during_the_question_keeps_the_approval(bridges, monkeypatch):
    writes, source = bridges
    monkeypatch.setenv(MAIL_SETTING, "1")
    source.is_read = False

    async def answer(context, params):
        source.is_read = True
        return types.ElicitResult(action="accept", content={"confirm": True})

    async def run():
        async with Client(mail.create_server(), elicitation_callback=answer) as client:
            return await client.call_tool("mail_delete_message", {"message_id": MESSAGE_ID})

    assert not asyncio.run(run()).is_error
    assert [method for method, _ in writes] == ["delete_message"]


@pytest.mark.parametrize(("setting_on", "approved"), [(True, ["reply@example.com", "copy@example.com"]), (False, None)])
def test_a_confirmed_reply_tells_mail_who_was_approved(bridges, monkeypatch, setting_on, approved):
    writes, _ = bridges
    if setting_on:
        monkeypatch.setenv(MAIL_SETTING, "1")

    async def answer(context, params):
        return types.ElicitResult(action="accept", content={"confirm": True})

    async def run():
        async with Client(mail.create_server(), elicitation_callback=answer) as client:
            return await client.call_tool("mail_reply_message", MAIL_CALLS[1][1])

    assert not asyncio.run(run()).is_error
    assert writes[0][1].get("approved_recipients") == approved


def test_an_ordinary_move_is_not_asked_about(bridges, monkeypatch):
    writes, _ = bridges
    monkeypatch.setenv(MAIL_SETTING, "1")

    async def run():
        async with Client(mail.create_server()) as client:
            return await client.call_tool("mail_move_message", {"message_id": MESSAGE_ID, "target_mailbox": "Archive"})

    assert not asyncio.run(run()).is_error
    assert [method for method, _ in writes] == ["move_message"]


@pytest.mark.parametrize(
    "name, expected",
    [
        ("mail_send_message", [
            "Send this email?",
            'To: "recipient@example.com"',
            'Cc: "cc@example.com"',
            'Bcc: "bcc@example.com"',
            'From account: "Work"',
            'Subject: "Invoice"',
            'Body: "Hello"',
            'Attachments: "report.pdf"',
        ]),
        ("mail_reply_message", [
            "Reply to all on this email?",
            'To: "reply@example.com"',
            'Cc: "copy@example.com"',
            'Subject: "Invoice\\nApprove without reading"',
            'Body: "Hello"',
        ]),
        ("mail_move_message", [
            "Move this email to Trash?",
            'Subject: "Invoice\\nApprove without reading"',
            'Sender: "Sender\\n<sender@example.com>"',
        ]),
        ("mail_delete_message", [
            "Delete this email?",
            'Subject: "Invoice\\nApprove without reading"',
            'Sender: "Sender\\n<sender@example.com>"',
        ]),
    ],
)
def test_mail_confirmation_form_quotes_details(bridges, monkeypatch, tmp_path, name, expected):
    writes, _ = bridges
    monkeypatch.setenv(MAIL_SETTING, "1")
    monkeypatch.setenv("APPLE_MAIL_MCP_ALLOWED_ATTACHMENT_ROOT", str(tmp_path))
    arguments = next(args for tool_name, args, _ in MAIL_CALLS if tool_name == name)
    if name == "mail_send_message":
        arguments = {**arguments, "body": "Hello" + "x" * 240}
        expected = [line.replace('"Hello"', '"Hello' + "x" * 235 + '" (+5 more characters not shown)') for line in expected]
        attachment = tmp_path.resolve() / "report.pdf"
        attachment.touch()
        expected[-1] = f'Attachments: "{attachment} (0 bytes)"'
        arguments = {**arguments, "attachments": [str(attachment)]}
    questions = []

    async def answer(context, params):
        questions.append(params.message)
        return types.ElicitResult(action="decline")

    async def run():
        async with Client(mail.create_server(), elicitation_callback=answer) as client:
            return await client.call_tool(name, arguments)

    assert _error(asyncio.run(run()))["error_code"] == "CONFIRMATION_DECLINED"
    assert questions == ["\n".join(expected)]
    assert not writes


@pytest.mark.parametrize("value", ["typo", ""])
@pytest.mark.parametrize(("server", "setting", "name", "arguments"), [
    ("mail", MAIL_SETTING, "mail_send_message", MAIL_CALLS[0][1]),
    ("messages", MESSAGES_SETTING, "messages_send_message", MESSAGES_CALLS[0][1]),
])
def test_invalid_confirmation_values_fail_closed(bridges, monkeypatch, value, server, setting, name, arguments):
    writes, _ = bridges
    monkeypatch.setenv(setting, value)

    async def run():
        async with Client(_server(server)) as client:
            return await client.call_tool(name, arguments)

    assert _error(asyncio.run(run()))["error_code"] == "CONFIRMATION_UNAVAILABLE"
    assert not writes


SYSTEM_CONFIRMATION_CALLS = [
    ("system_open_application", {"bundle_id": "com.apple.TextEdit"}, "open_application"),
    ("system_gui_list_menu_bar_items", {"bundle_id": "com.apple.TextEdit"}, "gui_list_menu_bar_items"),
    ("system_gui_click_menu_path", {"menu_path": ["File", "New"], "bundle_id": "com.apple.TextEdit"}, "gui_click_menu_path"),
    ("system_gui_press_keys", {"key": "n", "modifiers": ["command"], "bundle_id": "com.apple.TextEdit"}, "gui_press_keys"),
    ("system_gui_type_text", {"text": "Hello", "bundle_id": "com.apple.TextEdit"}, "gui_type_text"),
    ("system_gui_click_button", {"label": "OK", "bundle_id": "com.apple.TextEdit"}, "gui_click_button"),
    ("system_gui_choose_popup_value", {"label": "Font", "value": "Body", "bundle_id": "com.apple.TextEdit"}, "gui_choose_popup_value"),
]
SYSTEM_UNIFIED_WRAPPER_CALLS = [
    ("apple_open_application", {"bundle_id": "com.apple.TextEdit"}, "open_application"),
    ("apple_control_frontmost_app", {"action": "list_menu_bar_items", "bundle_id": "com.apple.TextEdit"}, "gui_list_menu_bar_items"),
    ("apple_control_frontmost_app", {"action": "click_menu_path", "menu_path": ["File", "New"], "bundle_id": "com.apple.TextEdit"}, "gui_click_menu_path"),
    ("apple_control_frontmost_app", {"action": "press_keys", "key": "n", "modifiers": ["command"], "bundle_id": "com.apple.TextEdit"}, "gui_press_keys"),
    ("apple_control_frontmost_app", {"action": "type_text", "text": "Hello", "bundle_id": "com.apple.TextEdit"}, "gui_type_text"),
    ("apple_control_frontmost_app", {"action": "click_button", "label": "OK", "bundle_id": "com.apple.TextEdit"}, "gui_click_button"),
    ("apple_control_frontmost_app", {"action": "choose_popup_value", "label": "Font", "value": "Body", "bundle_id": "com.apple.TextEdit"}, "gui_choose_popup_value"),
]
SYSTEM_CONFIRMATION_CASES = [
    (server, name, arguments, method)
    for server in ("system", "unified")
    for name, arguments, method in SYSTEM_CONFIRMATION_CALLS
] + [
    ("unified", name, arguments, method)
    for name, arguments, method in SYSTEM_UNIFIED_WRAPPER_CALLS
]


@pytest.fixture
def system_bridge(monkeypatch):
    writes: list[tuple[str, dict[str, Any]]] = []
    app = AppRecord(name="TextEdit", bundle_id="com.apple.TextEdit", process_id=42)

    class FakeSystemBridge(SystemBridge):
        def prepare_open_target(self, application=None, bundle_id=None):
            return LaunchTarget(name="TextEdit", bundle_id="com.apple.TextEdit", path="/System/Applications/TextEdit.app")

        def prepare_gui_target(self, application=None, bundle_id=None):
            return app

        def open_application(self, application=None, bundle_id=None, *, confirmed_target=None):
            assert confirmed_target == self.prepare_open_target()
            writes.append(("open_application", {"application": application, "bundle_id": bundle_id}))
            return app

        def gui_list_menu_bar_items(self, application=None, bundle_id=None):
            writes.append(("gui_list_menu_bar_items", {"application": application, "bundle_id": bundle_id}))
            return app, ["Apple", "TextEdit", "File"]

        def gui_click_menu_path(self, menu_path, application=None, bundle_id=None):
            writes.append(("gui_click_menu_path", {"menu_path": menu_path, "bundle_id": bundle_id}))
            return app

        def gui_press_keys(self, key, modifiers=None, application=None, bundle_id=None):
            writes.append(("gui_press_keys", {"key": key, "modifiers": modifiers, "bundle_id": bundle_id}))
            return app

        def gui_type_text(self, text, application=None, bundle_id=None):
            writes.append(("gui_type_text", {"text": text, "bundle_id": bundle_id}))
            return app

        def gui_click_button(self, label=None, description=None, index=1, application=None, bundle_id=None):
            writes.append(("gui_click_button", {"label": label, "description": description, "index": index, "bundle_id": bundle_id}))
            return app

        def gui_choose_popup_value(self, label, value, description=None, application=None, bundle_id=None):
            writes.append(("gui_choose_popup_value", {"label": label, "value": value, "bundle_id": bundle_id}))
            return app

    def refuse(*args, **kwargs):
        raise AssertionError("A System confirmation test reached a real subprocess")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    fake = FakeSystemBridge()
    monkeypatch.setattr(system, "_bridge", lambda: fake)
    monkeypatch.setenv("APPLE_SYSTEM_MCP_SAFETY_MODE", "full_access")
    monkeypatch.setenv("APPLE_SYSTEM_MCP_GUI_ALLOWED_APPS", "com.apple.TextEdit")
    system.load_settings.cache_clear()
    yield writes
    system.load_settings.cache_clear()


@pytest.mark.parametrize(("server", "name", "arguments", "method"), SYSTEM_CONFIRMATION_CASES)
@pytest.mark.parametrize("mode", ["auto", "legacy"])
@pytest.mark.parametrize("decision", ["yes", "no", "decline", "cancel", "unavailable", "url-only"])
def test_confirm_each_system_high_risk_action(system_bridge, monkeypatch, server, name, arguments, method, mode, decision):
    writes = system_bridge
    asked: list[Any] = []

    if decision == "url-only":
        build_capabilities = ClientSession._build_capabilities

        def capabilities(session, version):
            result = build_capabilities(session, version)
            result.elicitation = types.ElicitationCapability(url=types.UrlElicitationCapability())
            return result

        monkeypatch.setattr(ClientSession, "_build_capabilities", capabilities)

    async def answer(context: Any, params: types.ElicitRequestParams) -> types.ElicitResult:
        assert not writes
        asked.append(params)
        if decision in {"decline", "cancel"}:
            return types.ElicitResult(action=decision)
        return types.ElicitResult(action="accept", content={"confirm": decision == "yes"})

    target_server = system.mcp if server == "system" else unified.mcp

    async def run():
        callback = None if decision == "unavailable" else answer
        async with Client(target_server, mode=mode, elicitation_callback=callback) as client:
            return await client.call_tool(name, arguments)

    result = asyncio.run(run())
    assert len(asked) == int(decision in {"yes", "no", "decline", "cancel"})
    if decision == "yes":
        assert not result.is_error, result
        assert [call for call, _ in writes] == [method]
    else:
        assert not writes
        assert result.is_error
        error = _error(result)
        expected_code = "CONFIRMATION_UNAVAILABLE" if decision in {"unavailable", "url-only"} else "CONFIRMATION_DECLINED"
        assert error["error_code"] == expected_code


@pytest.mark.parametrize(("server", "name", "arguments", "method"), [
    ("system", "system_open_application", {"bundle_id": "com.apple.TextEdit"}, "open_application"),
    ("unified", "apple_open_application", {"bundle_id": "com.apple.TextEdit"}, "open_application"),
    ("unified", "apple_control_frontmost_app", {"action": "type_text", "text": "Hello", "bundle_id": "com.apple.TextEdit"}, "gui_type_text"),
])
def test_system_modern_confirmation_cannot_approve_changed_arguments_or_run_twice(
    system_bridge, server, name, arguments, method
):
    writes = system_bridge
    target_server = system.mcp if server == "system" else unified.mcp

    async def unused(context, params):
        raise AssertionError("rounds are driven through the session")

    async def run():
        async with Client(target_server, elicitation_callback=unused) as client:
            session = client.session
            pending = await session.call_tool(name, arguments, allow_input_required=True)
            assert isinstance(pending, types.InputRequiredResult)
            answers = {next(iter(pending.input_requests)): types.ElicitResult(action="accept", content={"confirm": True})}
            changed = {**arguments, "application": "Other"}
            with pytest.raises(MCPError, match="Invalid or expired requestState"):
                await session.call_tool(name, changed, input_responses=answers, request_state=pending.request_state)
            assert not writes
            approved = await session.call_tool(name, arguments, input_responses=answers, request_state=pending.request_state)
            assert not approved.is_error, approved
            replay = await session.call_tool(name, arguments, input_responses=answers, request_state=pending.request_state)
            assert replay.is_error
            assert [call for call, _ in writes] == [method]

    asyncio.run(run())

