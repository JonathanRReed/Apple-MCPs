from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from apple_mcp_common.phone_matching import is_email, phone_parts, same_email, same_phone
from apple_messages_mcp.models import AttachmentRecord, ConversationRecord, ConversationSummary, MessageRecord, ParticipantRecord

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=UTC)

_NSSTRING_MARKER = b"NSString"
_TYPEDSTREAM_STRING_START = b"\x01+"
_OBJECT_REPLACEMENT_CHAR = "\ufffc"
_BODY_MATCH_FUNCTION = "apple_messages_body_contains"


def decode_attributed_body(blob: object) -> str | None:
    """Return the plain text stored in a Messages ``attributedBody`` blob.

    Recent macOS versions often leave ``message.text`` NULL and keep the body
    only in ``attributedBody``: an ``NSAttributedString`` serialized with
    NSArchiver (``typedstream``). The string follows the first ``NSString``
    class marker as ``0x01 '+'`` and a length: one byte, or ``0x81`` plus a
    little-endian uint16, or ``0x82`` plus a little-endian uint32, then UTF-8.
    Attachment placeholders (U+FFFC) are dropped; a body with nothing else
    returns None.
    """
    if not blob:
        return None
    if isinstance(blob, str):
        data = blob.encode("utf-8", errors="ignore")
    elif isinstance(blob, (bytes, bytearray, memoryview)):
        data = bytes(blob)
    else:
        return None
    marker = data.find(_NSSTRING_MARKER)
    if marker < 0:
        return None
    start = data.find(_TYPEDSTREAM_STRING_START, marker + len(_NSSTRING_MARKER))
    if start < 0:
        return None
    index = start + len(_TYPEDSTREAM_STRING_START)
    if index >= len(data):
        return None
    length = data[index]
    index += 1
    if length == 0x81:
        length = int.from_bytes(data[index : index + 2], "little")
        index += 2
    elif length == 0x82:
        length = int.from_bytes(data[index : index + 4], "little")
        index += 4
    text = data[index : index + length]
    if not text or len(text) < length:
        return None
    decoded = text.decode("utf-8", errors="replace").replace(_OBJECT_REPLACEMENT_CHAR, "").strip()
    return decoded or None


def _body_contains(blob: object, needle: str | None) -> bool:
    """SQLite UDF: case-insensitive (Unicode-aware) match against decoded attributedBody text."""
    if not needle:
        return False
    text = decode_attributed_body(blob)
    return text is not None and needle.casefold() in text.casefold()


def _row_text(row: sqlite3.Row) -> str | None:
    return row["text"] or decode_attributed_body(row["attributed_body"])


class MessagesDBBridgeError(Exception):
    def __init__(self, error_code: str, message: str, suggestion: str | None = None) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.suggestion = suggestion


class MessagesDBBridge:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._has_attributed_body: bool | None = None
        self._join_date: bool | None = None

    def _body_column(self, conn: sqlite3.Connection) -> str:
        """SQL for the attributedBody column, or NULL on databases without it."""
        if self._has_attributed_body is None:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(message)").fetchall()}
            self._has_attributed_body = "attributedBody" in columns
        return "m.attributedBody" if self._has_attributed_body else "NULL"

    def _message_date(self, conn: sqlite3.Connection) -> str:
        """SQL for a joined message's date, from the join table's indexed copy when every row has one.

        Older databases lack the column. It defaults to 0, so a row can also exist without its date.
        """
        if self._join_date is None:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(chat_message_join)").fetchall()}
            unset = "SELECT EXISTS (SELECT 1 FROM chat_message_join WHERE message_date IS NULL OR message_date = 0)"
            self._join_date = "message_date" in columns and not conn.execute(unset).fetchone()[0]
        return "cmj.message_date" if self._join_date else "(SELECT date FROM message WHERE ROWID = cmj.message_id)"

    @staticmethod
    def _chat_message_date(conn: sqlite3.Connection, chat_rowid: int) -> str:
        """Like ``_message_date``, but checks one chat's rows, which the index on chat and date answers at once."""
        columns = {row[1] for row in conn.execute("PRAGMA table_info(chat_message_join)").fetchall()}
        if "message_date" not in columns:
            return "m.date"
        unset = (
            "SELECT EXISTS (SELECT 1 FROM chat_message_join WHERE chat_id = ? AND message_date IS NULL)"
            " OR EXISTS (SELECT 1 FROM chat_message_join WHERE chat_id = ? AND message_date = 0)"
        )
        return "m.date" if conn.execute(unset, (chat_rowid, chat_rowid)).fetchone()[0] else "cmj.message_date"

    @staticmethod
    def _rowid(conn: sqlite3.Connection, table: Literal["chat", "message"], identifier: str) -> int | None:
        """The row a guid or a row number names. Asking for both in one OR makes SQLite read the whole table."""
        row = conn.execute(f"SELECT ROWID FROM {table} WHERE guid = ?", (identifier,)).fetchone()
        if row is None and len(identifier) <= 18 and identifier.isascii() and identifier.isdecimal() and str(int(identifier)) == identifier:
            row = conn.execute(f"SELECT ROWID FROM {table} WHERE ROWID = ?", (int(identifier),)).fetchone()
        return None if row is None else int(row[0])

    def history_access_diagnostic(self) -> tuple[bool, MessagesDBBridgeError | None]:
        try:
            with closing(self._connect()) as conn:
                conn.execute("SELECT ROWID FROM message NOT INDEXED LIMIT 1").fetchone()
            return True, None
        except MessagesDBBridgeError as exc:
            return False, exc
        except sqlite3.DatabaseError as exc:
            return False, self._database_error(exc)

    def list_conversations(self, limit: int = 25, offset: int = 0, unread_only: bool = False) -> list[ConversationSummary]:
        with self._connect() as conn:
            unread = dict(
                conn.execute(
                    """
                    SELECT cmj.chat_id, COUNT(*)
                    FROM message m
                    JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                    WHERE m.is_read = 0 AND (m.is_from_me = 0 OR m.is_from_me IS NULL)
                    GROUP BY cmj.chat_id
                    """
                ).fetchall()
            )
            rows = conn.execute(
                f"""
                SELECT c.ROWID AS rowid, c.guid, c.chat_identifier, c.display_name, c.service_name,
                       (SELECT MAX({self._message_date(conn)}) FROM chat_message_join cmj WHERE cmj.chat_id = c.ROWID) AS last_date
                FROM chat c
                ORDER BY last_date IS NULL, last_date DESC
                """
            ).fetchall()
            if unread_only:
                rows = [row for row in rows if unread.get(row["rowid"])]
            return [self._conversation_summary(conn, row, unread.get(row["rowid"], 0)) for row in rows[offset:][:limit]]

    def get_conversation(self, chat_id: str, limit: int = 50, offset: int = 0) -> ConversationRecord:
        with self._connect() as conn:
            chat_rowid = self._rowid(conn, "chat", chat_id)
            if chat_rowid is None:
                raise MessagesDBBridgeError("CHAT_NOT_FOUND", f"No chat matched '{chat_id}'.", "List conversations first to discover valid chat ids.")
            row = conn.execute("SELECT ROWID AS rowid, guid, chat_identifier, display_name, service_name FROM chat WHERE ROWID = ?", (chat_rowid,)).fetchone()
            summary = self._conversation_summary(conn, row)
            body_col = self._body_column(conn)
            messages = conn.execute(
                f"""
                SELECT m.ROWID AS message_rowid, m.guid AS message_guid, (SELECT COALESCE(guid, ROWID) FROM chat WHERE ROWID = cmj.chat_id) AS chat_id, m.text, {body_col} AS attributed_body, m.subject, m.service AS service_name, m.date,
                       COALESCE(m.is_from_me, 0) AS is_from_me, COALESCE(m.cache_has_attachments, 0) AS has_attachments,
                       h.id AS sender_address, h.service AS sender_service, h.uncanonicalized_id AS sender_uncanonicalized_address
                FROM chat_message_join cmj
                JOIN message m ON m.ROWID = cmj.message_id
                LEFT JOIN handle h ON h.ROWID = m.handle_id
                WHERE cmj.chat_id = ?
                ORDER BY {self._chat_message_date(conn, chat_rowid)} DESC
                LIMIT ? OFFSET ?
                """,
                (chat_rowid, limit, offset),
            ).fetchall()
            message_records = [self._message_record(item) for item in reversed(messages)]
            return ConversationRecord(**summary.model_dump(), messages=message_records)

    def get_message(self, message_id: str) -> MessageRecord:
        with self._connect() as conn:
            body_col = self._body_column(conn)
            row = conn.execute(
                f"""
                SELECT m.ROWID AS message_rowid, m.guid AS message_guid, (SELECT COALESCE(guid, ROWID) FROM chat WHERE ROWID = cmj.chat_id) AS chat_id, m.text, {body_col} AS attributed_body, m.subject, m.service AS service_name, m.date,
                       COALESCE(m.is_from_me, 0) AS is_from_me, COALESCE(m.cache_has_attachments, 0) AS has_attachments,
                       h.id AS sender_address, h.service AS sender_service, h.uncanonicalized_id AS sender_uncanonicalized_address
                FROM message m
                LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                LEFT JOIN handle h ON h.ROWID = m.handle_id
                WHERE m.ROWID = ?
                LIMIT 1
                """,
                (self._rowid(conn, "message", message_id),),
            ).fetchone()
            if row is None:
                raise MessagesDBBridgeError("MESSAGE_NOT_FOUND", f"No message matched '{message_id}'.", "Search messages first to discover valid message ids.")
            return self._message_record(row)

    def _handles(self, conn: sqlite3.Connection, address: str) -> list[int]:
        """The stored handles for one address, however its phone number is written."""
        found = [row[0] for row in conn.execute("SELECT ROWID, id FROM handle") if row[1] == address or same_phone(row[1], address) or same_email(row[1], address)]
        if not found and phone_parts(address) is None and not is_email(address):
            raise MessagesDBBridgeError(
                "INVALID_SENDER", f"'{address}' is not a phone number or email address.", "Look the person up in Contacts and pass their number or email address."
            )
        return found

    def search_messages(
        self,
        *,
        query: str,
        chat_id: str | None = None,
        sender: str | None = None,
        start_iso: str | None = None,
        end_iso: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[MessageRecord]:
        with self._connect() as conn:
            # attributedBody is a binary archive whose class and attribute names
            # ("NSString", "__kIMMessagePartAttributeName", ...) would match raw
            # byte searches, so blob-only rows are checked against the decoded
            # text inside the query. That keeps LIMIT/OFFSET applied to genuine
            # matches.
            body_col = self._body_column(conn)
            conn.create_function(_BODY_MATCH_FUNCTION, 2, _body_contains, deterministic=True)
            body_clause = f"{_BODY_MATCH_FUNCTION}({body_col}, ?)"
            escaped_query = query.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            pattern = f"%{escaped_query}%"
            clauses = ["1"]
            params: list[object] = []
            if query.strip():
                clauses.append(
                    "(COALESCE(m.text, '') LIKE ? ESCAPE '!' OR COALESCE(m.subject, '') LIKE ? ESCAPE '!'"
                    f" OR (COALESCE(m.text, '') = '' AND {body_col} IS NOT NULL AND {body_clause}))"
                )
                params += [pattern, pattern, query]
            order = "m.date"
            if chat_id is not None:
                chat_rowid = self._rowid(conn, "chat", chat_id)
                if chat_rowid is None:
                    return []
                clauses.append("cmj.chat_id = ?")
                params.append(chat_rowid)
                order = self._chat_message_date(conn, chat_rowid)
            if sender is not None:
                # Messages stores the recipient as the handle of a message sent from this Mac.
                handles = self._handles(conn, sender)
                clauses.append(f"m.handle_id IN ({','.join('?' * len(handles))}) AND COALESCE(m.is_from_me, 0) = 0")
                params += handles
            if start_iso is not None:
                clauses.append("m.date >= ?")
                params.append(self._iso_to_messages_date(start_iso))
            if end_iso is not None:
                clauses.append("m.date <= ?")
                params.append(self._iso_to_messages_date(end_iso))
            params.extend([limit, offset])
            rows = conn.execute(
                f"""
                SELECT m.ROWID AS message_rowid, m.guid AS message_guid, (SELECT COALESCE(guid, ROWID) FROM chat WHERE ROWID = cmj.chat_id) AS chat_id, m.text, {body_col} AS attributed_body, m.subject, m.service AS service_name, m.date,
                       COALESCE(m.is_from_me, 0) AS is_from_me, COALESCE(m.cache_has_attachments, 0) AS has_attachments,
                       h.id AS sender_address, h.service AS sender_service, h.uncanonicalized_id AS sender_uncanonicalized_address
                FROM message m
                LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                LEFT JOIN handle h ON h.ROWID = m.handle_id
                WHERE {' AND '.join(clauses)}
                ORDER BY {order} DESC
                LIMIT ? OFFSET ?
                """,
                params,
            ).fetchall()
            return [self._message_record(row) for row in rows]

    def list_attachments(self, chat_id: str | None = None, message_id: str | None = None, limit: int = 50, offset: int = 0) -> list[AttachmentRecord]:
        with self._connect() as conn:
            clauses = []
            params: list[object] = []
            if chat_id is not None:
                clauses.append("cmj.chat_id = ?")
                params.append(self._rowid(conn, "chat", chat_id))
            if message_id is not None:
                clauses.append("m.ROWID = ?")
                params.append(self._rowid(conn, "message", message_id))
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.extend([limit, offset])
            rows = conn.execute(
                f"""
                SELECT a.ROWID AS attachment_rowid, a.guid AS attachment_guid, a.filename, a.mime_type, a.transfer_name,
                       m.guid AS message_guid, m.ROWID AS message_rowid
                FROM attachment a
                JOIN message_attachment_join maj ON maj.attachment_id = a.ROWID
                JOIN message m ON m.ROWID = maj.message_id
                LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                {where_sql}
                ORDER BY a.ROWID DESC
                LIMIT ? OFFSET ?
                """,
                params,
            ).fetchall()
            return [
                AttachmentRecord(
                    attachment_id=str(row["attachment_guid"] or row["attachment_rowid"]),
                    message_id=str(row["message_guid"] or row["message_rowid"]),
                    path=row["filename"],
                    transfer_name=row["transfer_name"],
                    mime_type=row["mime_type"],
                )
                for row in rows
            ]

    def latest_service_for_chat(self, chat_id: str) -> str | None:
        """Service ("iMessage", "SMS", "RCS") of a chat's most recent successful message.

        Received and sent messages both count, so a thread whose latest
        activity is an incoming SMS reports SMS. Messages that failed to send
        (``message.error`` non-zero, shown as "Not Delivered") are skipped: a
        failed iMessage to an SMS-only number must not switch the thread's
        replies to iMessage.
        """
        with self._connect() as conn:
            chat_rowid = self._rowid(conn, "chat", chat_id)
            if chat_rowid is None:
                return None
            columns = {row[1] for row in conn.execute("PRAGMA table_info(message)").fetchall()}
            failed_filter = " AND COALESCE(m.error, 0) = 0" if "error" in columns else ""
            row = conn.execute(
                f"""
                SELECT m.service
                FROM chat_message_join cmj
                JOIN message m ON m.ROWID = cmj.message_id
                WHERE cmj.chat_id = ? AND COALESCE(m.service, '') != ''{failed_filter}
                ORDER BY m.date DESC
                LIMIT 1
                """,
                (chat_rowid,),
            ).fetchone()
            return str(row[0]) if row is not None else None

    def participant_addresses_for_chat(self, chat_id: str) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT h.id
                FROM handle h
                JOIN chat_handle_join chj ON chj.handle_id = h.ROWID
                JOIN chat c ON c.ROWID = chj.chat_id
                WHERE c.guid = ? OR CAST(c.ROWID AS TEXT) = ?
                ORDER BY h.id
                """,
                (chat_id, chat_id),
            ).fetchall()
            return [str(row["id"]) for row in rows if row["id"]]

    def _connect(self) -> sqlite3.Connection:
        if not self.db_path.exists():
            raise MessagesDBBridgeError("DB_NOT_FOUND", f"Messages database '{self.db_path}' was not found.", "Confirm Messages has been used on this Mac and retry.")
        try:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        except sqlite3.OperationalError as exc:
            raise self._database_error(exc) from exc
        conn.row_factory = sqlite3.Row
        return conn

    def _database_error(self, exc: sqlite3.DatabaseError) -> MessagesDBBridgeError:
        message = str(exc)
        lowered = message.lower()
        if (
            getattr(exc, "sqlite_errorcode", None) in {sqlite3.SQLITE_AUTH, sqlite3.SQLITE_PERM}
            or "authorization denied" in lowered
            or "permission denied" in lowered
            or ("unable to open database file" in lowered and self.db_path.exists())
        ):
            return MessagesDBBridgeError(
                "PERMISSION_DENIED",
                "Full Disk Access is required to read Apple Messages history.",
                "Grant Full Disk Access to the host app or terminal and retry.",
            )
        return MessagesDBBridgeError("DB_OPEN_FAILED", message, "Inspect the Messages database path and retry.")

    def _conversation_summary(self, conn: sqlite3.Connection, row: sqlite3.Row, unread_count: int | None = None) -> ConversationSummary:
        chat_rowid = int(row["rowid"])
        participants = conn.execute(
            """
            SELECT h.id, h.service, h.uncanonicalized_id
            FROM handle h
            JOIN chat_handle_join chj ON chj.handle_id = h.ROWID
            WHERE chj.chat_id = ?
            ORDER BY h.id
            """,
            (chat_rowid,),
        ).fetchall()
        participant_records = [
            ParticipantRecord(
                handle_id=str(item["id"]),
                address=str(item["id"]),
                service=item["service"],
                uncanonicalized_address=item["uncanonicalized_id"],
            )
            for item in participants
            if item["id"]
        ]
        if unread_count is None:
            # Start from the few unread messages, not the whole chat: CROSS JOIN fixes the order, and
            # one count per is_from_me value lets the index skip sent messages, which stay unread.
            unread_count = sum(
                conn.execute(
                    """
                    SELECT COUNT(*)
                    FROM message m
                    CROSS JOIN chat_message_join cmj ON cmj.message_id = m.ROWID AND cmj.chat_id = ?
                    WHERE m.is_read = 0 AND m.is_from_me IS ?
                    """,
                    (chat_rowid, is_from_me),
                ).fetchone()[0]
                for is_from_me in (0, None)
            )
        body_col = self._body_column(conn)
        last_message_row = conn.execute(
            f"""
            SELECT m.text, {body_col} AS attributed_body, m.subject, m.date, m.is_from_me, m.cache_has_attachments
            FROM chat_message_join cmj
            JOIN message m ON m.ROWID = cmj.message_id
            WHERE cmj.chat_id = ?
            ORDER BY {self._chat_message_date(conn, chat_rowid)} DESC
            LIMIT 1
            """,
            (chat_rowid,),
        ).fetchone()
        preview = None
        last_activity = None
        from_me = None
        if last_message_row is not None:
            from_me = bool(last_message_row["is_from_me"])
            preview = _row_text(last_message_row) or last_message_row["subject"] or ("[attachment]" if last_message_row["cache_has_attachments"] else None)
            last_activity = self._messages_date_to_iso(last_message_row["date"])
        return ConversationSummary(
            chat_id=str(row["guid"] or chat_rowid),
            guid=row["guid"],
            display_name=row["display_name"] or row["chat_identifier"],
            service_name=row["service_name"],
            participants=participant_records,
            unread_count=int(unread_count),
            last_activity_at=last_activity,
            last_message_preview=preview,
            last_message_is_from_me=from_me,
        )

    def _message_record(self, row: sqlite3.Row) -> MessageRecord:
        sender = None
        # A message sent from this Mac carries the recipient's handle, which is not its sender.
        if row["sender_address"] and not row["is_from_me"]:
            sender = ParticipantRecord(
                handle_id=str(row["sender_address"]),
                address=str(row["sender_address"]),
                service=row["sender_service"],
                uncanonicalized_address=row["sender_uncanonicalized_address"],
            )
        return MessageRecord(
            message_id=str(row["message_guid"] or row["message_rowid"]),
            guid=row["message_guid"],
            chat_id=str(row["chat_id"]) if row["chat_id"] is not None else None,
            sender=sender,
            text=_row_text(row),
            subject=row["subject"],
            service_name=row["service_name"],
            sent_at=self._messages_date_to_iso(row["date"]),
            is_from_me=bool(row["is_from_me"]),
            has_attachments=bool(row["has_attachments"]),
        )

    def _messages_date_to_iso(self, raw_value: int | float | str | None) -> str | None:
        if raw_value is None:
            return None
        numeric = int(raw_value)
        if numeric == 0:
            return None
        if abs(numeric) > 10_000_000_000:
            seconds = numeric / 1_000_000_000
        else:
            seconds = float(numeric)
        return (APPLE_EPOCH + timedelta(seconds=seconds)).astimezone().isoformat(timespec="seconds")

    def _iso_to_messages_date(self, value: str) -> int:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
        delta = parsed - APPLE_EPOCH
        return int(delta.total_seconds() * 1_000_000_000)
