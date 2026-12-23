from pathlib import Path

import pytest

from apple_mail_mcp.config import Settings
from apple_mail_mcp.mail_bridge import AppleMailBridge, MailBridgeError
from apple_mail_mcp.models import (
    AttachmentRecord,
    DeleteRecord,
    DraftRecord,
    ForwardRecord,
    MailboxRecord,
    MarkRecord,
    MessagePage,
    MessageRecord,
    MessageSummary,
    MoveRecord,
    ReplyRecord,
    SafetyProfile,
    SendRecord,
)
from apple_mail_mcp.tools import (
    mail_archive_thread_tool,
    mail_compose_draft_tool,
    mail_delete_message_tool,
    mail_forward_message_tool,
    mail_get_thread_tool,
    mail_mark_message_tool,
    mail_move_message_tool,
    mail_reply_latest_in_thread_tool,
    mail_reply_message_tool,
    mail_search_messages,
    mail_send_message_tool,
)


class FakeBridge:
    def list_mailboxes(self, account: str | None = None) -> list[MailboxRecord]:
        if account:
            return [MailboxRecord(account=account, name="Inbox")]
        return [MailboxRecord(account="iCloud", name="Inbox")]

    def search_messages(
        self,
        query: str,
        mailbox: str | None = None,
        unread_only: bool = False,
        limit: int = 10,
        account: str | None = None,
        **filters: object,
    ) -> MessagePage:
        self.search_calls = [*getattr(self, "search_calls", []), {"query": query, "mailbox": mailbox, "account": account}]
        return MessagePage([
            MessageSummary(
                message_id="id-1",
                subject=f"match:{query}",
                sender="boss@example.com",
                date_received="2026-03-27 09:15:00",
                mailbox=mailbox or "Inbox",
                account="iCloud",
                is_read=not unread_only,
                preview="Project update",
            )
        ][:limit])

    def get_message(self, message_id: str, body_offset: int = 0) -> MessageRecord:
        return MessageRecord(
            message_id=message_id,
            subject="Project update",
            sender="boss@example.com",
            date_received="2026-03-27 09:15:00",
            mailbox="Inbox",
            account="iCloud",
            is_read=False,
            preview="Project update",
            to=["jonathan@example.com"],
            cc=[],
            body_text="Full body",
            attachments=[AttachmentRecord(name="draft.pdf")],
        )

    def compose_draft(
        self,
        to: list[str],
        cc: list[str] | None,
        bcc: list[str] | None,
        subject: str,
        body: str,
        attachments: list[str] | None,
        visible: bool,
        from_account: str | None = None,
    ) -> DraftRecord:
        return DraftRecord(
            draft_id="draft-1",
            subject=subject,
            to=to,
            cc=cc or [],
            bcc=bcc or [],
            visible=visible,
            from_account=from_account,
        )

    def send_message(
        self,
        to: list[str],
        cc: list[str] | None,
        bcc: list[str] | None,
        subject: str,
        body: str,
        attachments: list[str] | None,
        from_account: str | None = None,
    ) -> SendRecord:
        return SendRecord(
            subject=subject,
            to=to,
            cc=cc or [],
            bcc=bcc or [],
            sent=True,
            from_account=from_account,
        )

    def draft_window_open(self, requested: bool) -> bool:
        # Mail hides a draft only when asked and only after saving it.
        return requested or getattr(self, "hide_fails", False)

    def reply_message(
        self,
        message_id: str,
        body: str,
        reply_all: bool = False,
        from_account: str | None = None,
        send: bool = True,
        visible: bool = True,
    ) -> ReplyRecord:
        self.reply_send = send
        self.reply_visible = visible
        return ReplyRecord(sent=send, subject=f"Re:{message_id}", reply_all=reply_all, from_account=from_account, draft=not send, visible=None if send else self.draft_window_open(visible))

    def forward_message(
        self,
        message_id: str,
        to: list[str],
        body: str = "",
        from_account: str | None = None,
        send: bool = True,
        visible: bool = True,
    ) -> ForwardRecord:
        self.forward_send = send
        self.forward_visible = visible
        return ForwardRecord(sent=send, subject=f"Fwd:{message_id}", to=to, from_account=from_account, draft=not send, visible=None if send else self.draft_window_open(visible))

    def mark_message(self, message_id: str, is_read: bool | None = None, is_flagged: bool | None = None) -> MarkRecord:
        return MarkRecord(message_id=message_id, is_read=bool(is_read), is_flagged=is_flagged)

    def move_message(
        self,
        message_id: str,
        target_mailbox: str,
        target_account: str | None = None,
    ) -> MoveRecord:
        return MoveRecord(message_id=message_id, moved=True, target_mailbox=target_mailbox)

    def delete_message(self, message_id: str) -> DeleteRecord:
        return DeleteRecord(message_id=message_id, deleted=True)


def test_search_wrapper_forwards_account() -> None:
    bridge = FakeBridge()

    result = mail_search_messages(query="*", mailbox="Inbox", account="Work", bridge=bridge, settings=Settings())

    assert result.count == 1
    assert bridge.search_calls[-1]["account"] == "Work"


def test_search_wrapper_reports_unknown_account_instead_of_empty_results(monkeypatch) -> None:
    bridge = AppleMailBridge()

    def fake_run_script(script_name: str, args: list[str]) -> str:
        raise MailBridgeError("search_messages.applescript: execution error: ACCOUNT_NOT_FOUND (-2700)")

    monkeypatch.setattr(bridge, "_run_script", fake_run_script)

    result = mail_search_messages(query="*", account="Nope", bridge=bridge, settings=Settings())

    assert result.ok is False
    assert result.error_code == "MESSAGE_SEARCH_FAILED"
    assert result.message.startswith("ACCOUNT_NOT_FOUND:")
    assert "mail_list_mailboxes" in result.message


def test_get_thread_scopes_candidate_search_to_anchor_account() -> None:
    # Mailbox names repeat across accounts, so the thread search must stay in
    # the anchor's account or archive/reply-latest could touch another account.
    bridge = FakeBridge()
    settings = Settings(safety_profile=SafetyProfile.SAFE_READONLY)

    mail_get_thread_tool(bridge, settings, message_id="id-1", limit=10)

    assert bridge.search_calls[-1]["account"] == "iCloud"
    assert bridge.search_calls[-1]["mailbox"] == "Inbox"


def test_compose_draft_tool_respects_safety_policy() -> None:
    settings = Settings(safety_profile=SafetyProfile.SAFE_MANAGE, visible_drafts=False)

    result = mail_compose_draft_tool(
        FakeBridge(),
        settings,
        to=["jonathan@example.com"],
        cc=None,
        bcc=None,
        subject="Hello",
        body="Draft body",
        attachments=None,
    )

    assert result.draft_id == "draft-1"
    assert result.subject == "Hello"
    assert result.visible is False


def test_mail_search_messages_accepts_string_limit() -> None:
    settings = Settings(default_search_limit=25)

    result = mail_search_messages(query="project", unread_only=True, limit="5", bridge=FakeBridge(), settings=settings)

    assert result.count == 1
    assert result.results[0].subject == "match:project"


def test_compose_draft_passes_from_account() -> None:
    settings = Settings(safety_profile=SafetyProfile.SAFE_MANAGE, visible_drafts=True)

    result = mail_compose_draft_tool(
        FakeBridge(),
        settings,
        to=["test@example.com"],
        cc=None,
        bcc=None,
        subject="Test",
        body="Body",
        attachments=None,
        from_account="sender@example.com",
    )

    assert result.from_account == "sender@example.com"
    assert result.draft_id == "draft-1"


def test_send_message_passes_from_account() -> None:
    settings = Settings(safety_profile=SafetyProfile.FULL_ACCESS)

    result = mail_send_message_tool(
        FakeBridge(),
        settings,
        to=["test@example.com"],
        cc=None,
        bcc=None,
        subject="Sent",
        body="Body",
        attachments=None,
        from_account="sender@example.com",
    )

    assert result.sent is True
    assert result.from_account == "sender@example.com"


def test_attachment_validation_resolves_allowed_regular_file(tmp_path: Path) -> None:
    allowed_root = tmp_path / "allowed"
    allowed_root.mkdir()
    attachment = allowed_root / "document.txt"
    attachment.write_text("content")

    class CapturingBridge(FakeBridge):
        received_attachments: list[str] | None = None

        def send_message(self, *args, attachments=None, **kwargs) -> SendRecord:
            self.received_attachments = attachments
            return super().send_message(*args, attachments=attachments, **kwargs)

    bridge = CapturingBridge()
    mail_send_message_tool(
        bridge,
        Settings(safety_profile=SafetyProfile.FULL_ACCESS, allowed_attachment_root=allowed_root),
        to=["test@example.com"], cc=None, bcc=None, subject="Test", body="Body",
        attachments=[str(allowed_root / "." / "document.txt")],
    )

    assert bridge.received_attachments == [str(attachment.resolve())]


@pytest.mark.parametrize("invalid_name", ["directory"])
def test_attachment_validation_rejects_non_files_and_escaping_symlinks(tmp_path: Path, invalid_name: str) -> None:
    allowed_root = tmp_path / "allowed"
    allowed_root.mkdir()
    invalid_attachment = allowed_root / invalid_name
    invalid_attachment.mkdir()
    expected_error = "not a regular file"

    with pytest.raises(ValueError, match=expected_error):
        mail_send_message_tool(
            FakeBridge(),
            Settings(safety_profile=SafetyProfile.FULL_ACCESS, allowed_attachment_root=allowed_root),
            to=["test@example.com"], cc=None, bcc=None, subject="Test", body="Body",
            attachments=[str(invalid_attachment)],
        )


def test_reply_forward_mark_move_and_delete_tools() -> None:
    settings = Settings(safety_profile=SafetyProfile.FULL_ACCESS)
    bridge = FakeBridge()

    reply = mail_reply_message_tool(bridge, settings, message_id="id-1", body="Thanks", reply_all=True)
    forward = mail_forward_message_tool(
        bridge,
        settings,
        message_id="id-1",
        to=["team@example.com"],
        body="FYI",
        from_account="sender@example.com",
    )
    marked = mail_mark_message_tool(bridge, settings, message_id="id-1", is_read=True)
    moved = mail_move_message_tool(bridge, settings, message_id="id-1", target_mailbox="Archive")
    deleted = mail_delete_message_tool(bridge, settings, message_id="id-1")

    assert reply.reply_all is True
    assert forward.to == ["team@example.com"]
    assert marked.is_read is True
    assert moved.target_mailbox == "Archive"
    assert deleted.deleted is True


@pytest.mark.parametrize("through_symlink", [False, True])
@pytest.mark.parametrize("operation", [mail_compose_draft_tool, mail_send_message_tool])
def test_attachment_separator_cannot_inject_another_path(operation, through_symlink, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    crafted = allowed / "document\x1d" / "etc" / "passwd"
    crafted.parent.mkdir(parents=True)
    crafted.write_text("test fixture")
    candidate = crafted
    if through_symlink:
        candidate = allowed / "innocent.txt"
        candidate.symlink_to(crafted)

    class NoSendBridge(FakeBridge):
        def compose_draft(self, *args, **kwargs):
            raise AssertionError("Rejected attachment reached Mail")

        def send_message(self, *args, **kwargs):
            raise AssertionError("Rejected attachment reached Mail")

    with pytest.raises(ValueError, match="control separators"):
        operation(
            NoSendBridge(), Settings(safety_profile=SafetyProfile.FULL_ACCESS, allowed_attachment_root=allowed),
            to=["test@example.com"], cc=None, bcc=None, subject="Test", body="Body",
            attachments=[str(candidate)],
        )


@pytest.mark.parametrize('subject', ['', 'Re:', ' Fwd: '])
def test_subjectless_thread_archive_only_moves_anchor(subject):
    class SubjectlessBridge(FakeBridge):
        def __init__(self):
            self.moved = []

        def get_message(self, message_id, body_offset=0):
            record = super().get_message(message_id)
            record.subject = subject
            return record

        def search_messages(self, **kwargs):
            raise AssertionError('Sender does not establish a thread')

        def move_message(self, message_id, target_mailbox, target_account=None):
            self.moved.append(message_id)
            return MoveRecord(message_id=message_id, moved=True, target_mailbox=target_mailbox)

    bridge = SubjectlessBridge()
    settings = Settings(safety_profile=SafetyProfile.FULL_ACCESS)
    assert mail_get_thread_tool(bridge, settings, 'id-1').count == 1
    result = mail_archive_thread_tool(bridge, settings, 'id-1')
    assert result.affected_message_ids == ['id-1']
    assert bridge.moved == ['id-1']


def test_forward_sends_only_in_full_access() -> None:
    bridge = FakeBridge()
    full = mail_forward_message_tool(bridge, Settings(safety_profile=SafetyProfile.FULL_ACCESS), message_id="id-1", to=["x@example.com"])
    assert bridge.forward_send is True
    assert full.sent is True and full.draft is False and full.note is None

    manage = mail_forward_message_tool(bridge, Settings(safety_profile=SafetyProfile.SAFE_MANAGE), message_id="id-1", to=["x@example.com"])
    assert bridge.forward_send is False
    assert manage.sent is False and manage.draft is True
    assert "NOT sent" in manage.note
    assert "APPLE_MAIL_MCP_SAFETY_PROFILE=full_access" in manage.note


def test_reply_sends_only_in_full_access() -> None:
    bridge = FakeBridge()
    full = mail_reply_message_tool(bridge, Settings(safety_profile=SafetyProfile.FULL_ACCESS), message_id="id-1", body="Hi")
    assert bridge.reply_send is True
    assert full.sent is True and full.draft is False and full.note is None

    manage = Settings(safety_profile=SafetyProfile.SAFE_MANAGE)
    for call in (
        lambda: mail_reply_message_tool(bridge, manage, message_id="id-1", body="Hi", reply_all=True),
        lambda: mail_reply_latest_in_thread_tool(bridge, manage, message_id="id-1", body="Hi"),
    ):
        bridge.reply_send = None
        reply = call()
        assert bridge.reply_send is False
        assert reply.sent is False and reply.draft is True
        assert "NOT sent" in reply.note
        assert "APPLE_MAIL_MCP_SAFETY_PROFILE=full_access" in reply.note


@pytest.mark.parametrize(
    ("visible_drafts", "hide_fails", "hidden"),
    [(True, False, False), (False, False, True), (False, True, False)],
    ids=["shown", "hidden", "asked-to-hide-but-still-open"],
)
def test_draft_replies_and_forwards_follow_the_visible_drafts_setting(visible_drafts, hide_fails, hidden) -> None:
    # Issue #103: on a Mac nobody watches, draft windows pile up, so the
    # setting must reach replies and forwards too. The note says where the
    # user finds the draft, so it follows what Mail reported: a draft Mail
    # could not save or hide is still on screen, whatever the setting says.
    bridge = FakeBridge()
    bridge.hide_fails = hide_fails
    settings = Settings(safety_profile=SafetyProfile.SAFE_MANAGE, visible_drafts=visible_drafts)

    reply = mail_reply_message_tool(bridge, settings, message_id="id-1", body="Hi")
    forward = mail_forward_message_tool(bridge, settings, message_id="id-1", to=["x@example.com"])

    assert bridge.reply_visible is visible_drafts
    assert bridge.forward_visible is visible_drafts
    for result in (reply, forward):
        assert result.visible is not hidden
        assert "NOT sent" in result.note
        assert ("Drafts mailbox" in result.note) is hidden
        assert ("APPLE_MAIL_MCP_VISIBLE_DRAFTS" in result.note) is hidden


def test_log_lines_hold_no_personal_content(caplog) -> None:
    bridge, settings = FakeBridge(), Settings(safety_profile=SafetyProfile.FULL_ACCESS)
    message_id = "Secret-account|Secret-mailbox|42"
    fields = {"to": ["secret@example.com"], "cc": None, "bcc": None, "subject": "Secret-subject", "body": "Secret-body", "attachments": None}

    with caplog.at_level("DEBUG", logger="apple_mail_mcp"):
        mail_compose_draft_tool(bridge, settings, **fields)
        mail_send_message_tool(bridge, settings, **fields)
        mail_reply_message_tool(bridge, settings, message_id, "Secret-body")
        mail_forward_message_tool(bridge, settings, message_id, ["secret@example.com"], "Secret-body")
        mail_mark_message_tool(bridge, settings, message_id, True)
        mail_move_message_tool(bridge, settings, message_id, "Secret-target")
        mail_delete_message_tool(bridge, settings, message_id)

    assert len(caplog.records) == 7
    assert "secret" not in caplog.text.lower()
