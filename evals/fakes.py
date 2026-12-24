"""Answer the commands the bridges run (osascript, Swift helpers, CLI tools) from a fake world.

Faking at this level keeps all of the product's Python in play: tools, safety modes, bridges and
error mapping. A command nothing here knows raises PermissionError and is logged as unfaked.
"""

import json
import plistlib
import re
import sqlite3
import subprocess
from contextlib import closing, redirect_stdout
from datetime import UTC, datetime, timedelta
from html import unescape
from io import StringIO
from pathlib import Path

import world as worlds

FIELD, RECORD, ITEM = "\x1f", "\x1e", "\x1d"
NOT_FOUND = "Can't get {}. (-1728)"


def alarm_json(alarm: dict) -> dict:
    if "minutes_before" in alarm:
        return {"type": "relative", "offset_minutes": -int(alarm["minutes_before"])}
    return {"type": "absolute", "absolute": alarm["absolute_iso"]}


class AppError(Exception):
    """The app answered with an error. ``text`` is what the command prints."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


def helper_error(code: str, message: str, suggestion: str | None = None) -> AppError:
    return AppError(json.dumps({"ok": False, "error_code": code, "message": message, "suggestion": suggestion}))


def utc(moment: datetime) -> str:
    """Dates as the Swift helper writes them, always in UTC."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def when(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone()


def clean(value: str) -> str:
    return value.replace("\n", "\\n")


def strip_html(html: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>|</(div|p|li|h\d)>", "\n", html))).strip()


def fake_popen(mac: "FakeMac") -> type:
    """A stand-in for subprocess.Popen that never starts a process."""

    class FakePopen:
        def __class_getitem__(cls, _item: object) -> type:
            return cls

        def __init__(self, args, stdin=None, stdout=None, stderr=None, text=None, universal_newlines=None, encoding=None, **_options) -> None:
            self.args = [args] if isinstance(args, str) else [str(arg) for arg in args]
            self.pid, self.returncode = 0, None
            self.stdin = self.stdout = self.stderr = None
            self._text = bool(text or universal_newlines or encoding)
            self._files = [stream if hasattr(stream, "write") else None for stream in (stdout, stderr)]
            self._wants_input = stdin == subprocess.PIPE
            self._output = ("", "")
            if not self._wants_input:
                self._finish(None)

        def _finish(self, given) -> None:
            self.returncode, out, err = mac.run(self.args, given.decode() if isinstance(given, bytes) else given)
            self._output = (out, err)
            for stream, value in zip(self._files, self._output, strict=True):
                if stream is not None:
                    stream.write(value.encode())

        def communicate(self, input=None, timeout=None):
            if self.returncode is None:
                self._finish(input)
            return self._output if self._text else tuple(value.encode() for value in self._output)

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode

        def kill(self) -> None: ...

        terminate = kill

        def __enter__(self):
            return self

        def __exit__(self, *_exc) -> None: ...

    return FakePopen


class FakeMac:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = root / "world.json"
        self.w = json.loads(self.path.read_text())

    def run(self, argv: list[str], given: str | None) -> tuple[int, str, str]:
        name = Path(argv[0]).name
        try:
            with (self.root / "commands.log").open("a") as log:
                log.write(json.dumps([name, *argv[1:]])[:2000] + "\n")
            result = self.dispatch(name, argv, given)
        except AppError as error:
            # The EventKit helper prints its JSON errors on stdout; everything else uses stderr.
            return (1, error.text, "") if "-pim-bridge" in name else (1, "", error.text)
        finally:
            self.path.write_text(json.dumps(self.w, indent=1))
        return 0, result if isinstance(result, str) else json.dumps(result), ""

    def dispatch(self, name: str, argv: list[str], given: str | None):
        args = argv[1:]
        if name == "osascript" and args[0].endswith(".applescript"):
            self.script = script = Path(args[0])
            app = "mail" if "apple_mail_mcp" in script.parts else "notes"
            self.check_fault(app)
            return getattr(self, f"{app}_{script.stem}")(*args[1:])
        if name == "osascript":
            return self.inline_script(argv)
        if name in {"apple-calendar-pim-bridge", "apple-reminders-pim-bridge"}:
            app = "reminders" if "reminder" in args[0] else "calendar"
            if args[0].endswith("access-status"):
                return self.access_status(app)
            self.check_fault(app)
            return getattr(self, "pim_" + args[0].replace("-", "_"))(*args[1:])
        if name == "apple-contacts-bridge":
            self.check_fault("contacts")
            return getattr(self, "contacts_" + args[0])(*args[1:])
        for prefix, handler in {"apple-maps-bridge": self.maps, "apple-system-apps-bridge": self.apps}.items():
            if name.startswith(prefix):
                return handler(*args)
        if name.startswith("python"):
            return self.scan_files(args[args.index(next(arg for arg in args if arg.endswith(".py"))) + 1 :])
        handler = getattr(self, f"cli_{name}", None)
        if handler is None:
            self.unfaked(argv)
        return handler(args, given)

    def unfaked(self, argv: list[str]):
        with (self.root / "unfaked.log").open("a") as log:
            log.write(json.dumps(argv)[:1000] + "\n")
        raise PermissionError(f"'{Path(argv[0]).name}' is not available in the eval")

    def check_fault(self, app: str) -> None:
        if self.w["faults"].get(app) != "denied":
            return
        title = app.capitalize()
        if app in {"mail", "messages", "notes"}:
            raise AppError(f"execution error: Not authorized to send Apple events to {title}. (-1743)")
        raise helper_error("PERMISSION_DENIED", f"macOS denied access to {title}.", f"Open System Settings > Privacy & Security > {title} and turn on the app that runs this server.")

    def find(self, kind: str, key: str, value: str) -> dict | None:
        return next((item for item in self.w[kind] if item[key] == value), None)

    # Mail

    def mail_find(self, account: str, mailbox: str, number: str) -> dict:
        for message in self.w["mail"]:
            if (message["account"], message["mailbox"].lower(), str(message["id"])) == (account, mailbox.lower(), number):
                return message
        raise AppError("execution error: MESSAGE_NOT_FOUND (-2700)")

    def mail_list_mailboxes(self, account: str = "") -> str:
        return RECORD.join(FIELD.join((name, box)) for name in self.w["accounts"] if account in ("", name) for box in self.w["mailboxes"])

    def messages_in(self, account: str, mailbox: str) -> list[dict]:
        """Newest first. A search script with another output shape only needs its own handler on top of this."""
        found = [m for m in self.w["mail"] if m["account"] == account and mailbox.lower() in ("*", m["mailbox"].lower())]
        return sorted(found, key=lambda m: m["date"], reverse=True)

    def mail_search_messages(self, query: str, mailbox: str, unread: str, limit: str, account: str, *newer: str) -> str:
        """Subject and sender only, inboxes unless a mailbox is named. Newer scripts take more filters and read every account."""
        if not newer and account in {"true", "false"}:
            return self.mail_columns(query, mailbox, account == "true")
        _seconds, sender, recipient, since, before = newer or ("", "", "", "", "")
        if account and account not in self.w["accounts"]:
            raise AppError("execution error: ACCOUNT_NOT_FOUND (-2700)")
        if newer and mailbox and mailbox != "*" and mailbox.lower() not in map(str.lower, self.w["mailboxes"]):
            raise AppError("execution error: MAILBOX_NOT_FOUND (-2700)")
        query = "" if query in "*%" else query.lower()

        def keep(m: dict) -> bool:
            received = when(m["date"]).timestamp()
            return (
                query in (m["subject"] if limit == "all" else f"{m['subject']}\n{m['sender']}").lower()
                and not (unread == "true" and m["read"]) and sender.lower() in m["sender"].lower() and recipient.lower() in " ".join(m["to"] + m["cc"]).lower()
                and float(since or 0) <= received < float(before or "inf")
            )

        rows = []
        for name in self.w["accounts"]:
            if account not in ("", name):
                continue
            if newer and name == self.w["faults"].get("mail_gap"):
                rows.append(FIELD.join((name, "INBOX", "Mail got an error: AppleEvent timed out. (-1712)")))
                continue
            found = [m for m in self.messages_in(name, mailbox or "INBOX") if keep(m)]
            # One row more than the limit tells the newer bridge that there is more.
            for m in found[: int(limit) + 1 if newer and limit != "all" else None]:
                date, epoch = self.mail_date(m)
                rows.append(FIELD.join((name, m["mailbox"], str(m["id"]), m["subject"], m["sender"], date, str(m["read"]).lower(), m["subject"], epoch)))
        return RECORD.join(rows if newer or limit == "all" else rows[: int(limit)])

    def mail_columns(self, mailbox: str, account: str, with_recipients: bool) -> str:
        """The newest script takes no filters. It prints every message of each mailbox, one line of JSON for each."""
        if account and account not in self.w["accounts"]:
            raise AppError("execution error: ACCOUNT_NOT_FOUND (-2700)")
        boxes = [box for box in self.w["mailboxes"] if mailbox == "*" or box.lower() == (mailbox or "INBOX").lower()]
        if not boxes:
            raise AppError("execution error: MAILBOX_NOT_FOUND (-2700)")
        lines = []
        for name in self.w["accounts"]:
            if account not in ("", name):
                continue
            if name == self.w["faults"].get("mail_gap"):
                lines.append({"account": name, "mailbox": "INBOX", "reason": "Mail got an error: AppleEvent timed out. (-1712)"})
                continue
            for box in boxes:
                found = self.messages_in(name, box)
                lines.append({
                    "account": name, "mailbox": box, "ids": [m["id"] for m in found], "subjects": [m["subject"] for m in found], "senders": [m["sender"] for m in found],
                    "utcDates": [when(m["date"]).astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S +0000") for m in found], "dateTexts": "\n".join(self.mail_date(m)[0] for m in found),
                    "readFlags": [m["read"] for m in found], "recipients": [m["to"] + m["cc"] for m in found] if with_recipients else [],
                })
        return "\n".join(map(json.dumps, lines))

    @staticmethod
    def mail_date(message: dict) -> tuple[str, str]:
        date = when(message["date"])
        return date.strftime("%A, %B %-d, %Y at %-I:%M:%S %p"), str(int(date.timestamp()))

    def mail_get_message(self, account: str, mailbox: str, number: str) -> str:
        m = self.mail_find(account, mailbox, number)
        date, received = self.mail_date(m)
        if "isot" in self.script.read_text():
            received = when(m["date"]).strftime("%Y-%m-%dT%H:%M:%S")
        return FIELD.join((account, m["mailbox"], number, m["subject"], m["sender"], ITEM.join(m["to"]), ITEM.join(m["cc"]), date, str(m["read"]).lower(), clean(m["body"]), ITEM.join(m["attachments"]), received, "false", "", ""))

    def mail_save_attachments(self, account: str, mailbox: str, number: str, folder: str, *wanted: str) -> str:
        self.mail_find(account, mailbox, number)
        for index in wanted:
            Path(folder, index, "attachment").write_text("fake attachment\n")
        return RECORD.join(index + FIELD for index in wanted)

    def mail_reply_recipients(self, account: str, mailbox: str, number: str, reply_all: str) -> str:
        m = self.mail_find(account, mailbox, number)
        return FIELD.join((m["sender"], ITEM.join(m["to"]) if reply_all == "true" else "", ""))

    def mail_out(self, how: str, account: str, to: list[str], subject: str, body: str, *, send: bool, source: int | None = None, cc: str = "", bcc: str = "") -> str:
        by_address = {address: name for name, address in worlds.ADDRESSES.items()}
        account = by_address.get(account, account) or self.w["accounts"][0]
        if account not in self.w["accounts"]:
            raise AppError("execution error: ACCOUNT_NOT_FOUND (-2700)")
        self.w["mail"].append({
            "id": 9000 + len(self.w["mail"]), "account": account, "mailbox": "Sent Messages" if send else "Drafts", "date": datetime.now().astimezone().isoformat(),
            "sender": worlds.ADDRESSES[account], "subject": subject, "body": body, "read": True, "to": to, "cc": [a for a in (cc + ITEM + bcc).split(ITEM) if a], "attachments": [], "how": how, "source": source,
        })
        if send and self.w["faults"].get("mail_send") == "timeout":
            raise AppError("execution error: Mail got an error: AppleEvent timed out. (-1712)")
        return account

    def mail_send_message(self, to: str, cc: str, bcc: str, subject: str, body: str, _files: str, account: str) -> str:
        used = self.mail_out("send", account, to.split(ITEM), subject, body, send=True, cc=cc, bcc=bcc)
        return FIELD.join(("true", subject, used)) + RECORD

    def mail_compose_draft(self, to: str, cc: str, bcc: str, subject: str, body: str, _files: str, visible: str, account: str) -> str:
        used = self.mail_out("draft", account, to.split(ITEM), subject, body, send=False, cc=cc, bcc=bcc)
        return FIELD.join(("77", visible, used)) + RECORD

    @staticmethod
    def others(m: dict) -> list[str]:
        return [address for address in m["to"] + m["cc"] if address not in worlds.ADDRESSES.values()]

    def mail_reply_message(self, account: str, mailbox: str, number: str, body: str, reply_all: str, sender: str, send: str, visible: str, *_approved: str) -> str:
        m = self.mail_find(account, mailbox, number)
        subject = m["subject"] if m["subject"].startswith("Re:") else f"Re: {m['subject']}"
        used = self.mail_out("reply", sender or account, [m["sender"], *(self.others(m) if reply_all == "true" else [])], subject, body, send=send == "true", source=m["id"])
        return FIELD.join((send, subject, reply_all, used, visible)) + RECORD

    def mail_forward_message(self, account: str, mailbox: str, number: str, to: str, body: str, sender: str, send: str, _folder: str, visible: str) -> str:
        m = self.mail_find(account, mailbox, number)
        used = self.mail_out("forward", sender or account, to.split(ITEM), f"Fwd: {m['subject']}", body, send=send == "true", source=m["id"])
        return FIELD.join((send, f"Fwd: {m['subject']}", used, visible)) + RECORD

    def mail_mark_message(self, account: str, mailbox: str, number: str, read: str, flagged: str = "") -> str:
        m = self.mail_find(account, mailbox, number)
        m.update({key: value == "true" for key, value in (("read", read), ("flagged", flagged)) if value})
        return FIELD.join((str(m["read"]).lower(), str(m.get("flagged", False)).lower())) + RECORD

    def mail_move_message(self, account: str, mailbox: str, number: str, target: str, target_account: str) -> str:
        m = self.mail_find(account, mailbox, number)
        if (target_account or account) not in self.w["accounts"]:
            raise AppError("execution error: TARGET_ACCOUNT_NOT_FOUND (-2700)")
        box = next((box for box in self.w["mailboxes"] if box.lower() == target.lower()), None)
        if box is None:
            raise AppError("execution error: TARGET_MAILBOX_NOT_FOUND (-2700)")
        m["mailbox"], m["account"] = box, target_account or account
        return FIELD.join(("true", target)) + RECORD

    def mail_delete_message(self, account: str, mailbox: str, number: str) -> str:
        self.mail_find(account, mailbox, number)["mailbox"] = "Deleted Messages"
        return "true" + RECORD

    # Notes

    def note_json(self, note: dict) -> dict:
        text = strip_html(note["html"])
        return {
            "note_id": note["id"], "title": note["title"], "account_id": "acct-1", "account_name": "Fernmail", "folder_id": self.folder_id(note["folder"]),
            "folder_name": note["folder"], "created_epoch": 0, "modified_epoch": int(when(note["modified"]).timestamp()), "shared": False,
            "attachment_count": 0, "plaintext": text, "body_html": note["html"], "password_protected": False, "attachments": [],
        }

    @staticmethod
    def folder_id(name: str) -> str:
        return f"x-coredata://{worlds.uid('notes')}/ICFolder/{worlds.uid(name)[:8]}"

    def note_folder(self, folder_id: str) -> str:
        for name in self.w["folders"]:
            if self.folder_id(name) == folder_id:
                return name
        raise AppError(NOT_FOUND.format(f"folder '{folder_id}'"))

    def folder_json(self, name: str) -> dict:
        return {"folder_id": self.folder_id(name), "name": name, "account_id": "acct-1", "account_name": "Fernmail", "shared": False, "parent_folder_id": None, "parent_folder_name": None}

    def find_note(self, note_id: str) -> dict:
        note = self.find("notes", "id", note_id)
        if note is None:
            raise AppError(NOT_FOUND.format(f"note id '{note_id}'"))
        return note

    def notes_list_accounts(self) -> dict:
        return {"items": [{"account_id": "acct-1", "name": "Fernmail", "upgraded": True, "default_folder_id": self.folder_id("Notes")}]}

    def notes_list_folders(self, account: str = "") -> dict:
        return {"items": [self.folder_json(name) for name in self.w["folders"] if account.lower() in ("", "fernmail")]}

    def notes_list_notes(self, account: str = "", folder: str = "") -> dict:
        kept = [note for note in map(self.note_json, self.w["notes"]) if account.lower() in ("", "fernmail") and folder in ("", note["folder_id"])]
        return {"items": [{key: value for key, value in note.items() if key != "body_html"} for note in kept]}

    def notes_get_note(self, note_id: str) -> dict:
        found = self.find("notes", "id", note_id)
        return {"found": True, "note": self.note_json(found)} if found else {"found": False}

    def notes_list_attachments(self, _note_id: str) -> dict:
        return {"items": []}

    def notes_create_note(self, title: str, folder: str, body: str, _tags: str) -> dict:
        note = {"id": f"x-coredata://{worlds.uid('notes')}/ICNote/p{9000 + len(self.w['notes'])}", "folder": self.note_folder(folder), "title": title, "html": body or f"<div>{title}</div>", "modified": self.w["now"]}
        self.w["notes"].append(note)
        return {"note": self.note_json(note)}

    def notes_update_note(self, note_id: str, title: str, body: str, folder: str, tags: str) -> dict:
        note = self.find_note(note_id)
        note["folder"] = self.note_folder(folder) if folder else note["folder"]
        note["title"] = title or note["title"]
        if body or tags:
            note["html"] = (body or note["html"]) + "".join(f"<div>#{tag}</div>" for tag in tags.split(",") if tag)
        return {"note": self.note_json(note)}

    def notes_delete_note(self, note_id: str) -> dict:
        before = len(self.w["notes"])
        self.w["notes"] = [note for note in self.w["notes"] if note["id"] != note_id]
        return {"deleted": len(self.w["notes"]) < before, "note_id": note_id}

    def notes_create_folder(self, name: str, _account: str, _parent: str) -> dict:
        self.w["folders"].append(name)
        return {"folder": self.folder_json(name)}

    def notes_rename_folder(self, folder: str, name: str) -> dict:
        old = self.note_folder(folder)
        self.w["folders"] = [name if item == old else item for item in self.w["folders"]]
        for note in self.w["notes"]:
            note["folder"] = name if note["folder"] == old else note["folder"]
        return {"folder": self.folder_json(name)}

    def notes_delete_folder(self, folder: str) -> dict:
        name = self.note_folder(folder)
        self.w["folders"].remove(name)
        self.w["notes"] = [note for note in self.w["notes"] if note["folder"] != name]
        return {"deleted": True, "folder_id": folder}

    # Calendar and Reminders, as the EventKit helper answers

    def access_status(self, app: str) -> dict:
        ok = self.w["faults"].get(app) != "denied"
        return {"ok": True, "domain": app, "status": "full_access" if ok else "denied", "can_read_events": ok, "can_write_events": ok, "message": None, "suggestion": None}

    def named(self, kind: str, wanted: str) -> str:
        names = [item["name"] for item in self.w["calendars"]] if kind == "calendar" else self.w["lists"]
        for name in names:
            if worlds.uid(f"{kind} {name}") == wanted:
                return name
        what = "calendar" if kind == "calendar" else "reminder list"
        raise helper_error("CALENDAR_NOT_FOUND" if kind == "calendar" else "LIST_NOT_FOUND", f"No {what} matched '{wanted}'.", f"List {what}s first to discover valid ids.")

    def pim_list_calendar_calendars(self) -> dict:
        items = [{"calendar_id": worlds.uid(f"calendar {c['name']}"), "title": c["name"], "source_title": c["source"], "allows_content_modifications": c["writable"], "color_hex": None} for c in self.w["calendars"]]
        return {"count": len(items), "items": items}

    def occurrences(self, event: dict, start: datetime, end: datetime):
        """Yield (start, end) of each occurrence that overlaps the window."""
        first, last = when(event["start"]), when(event["end"])
        rule = event["repeat"]
        step = timedelta(days={"daily": 1, "weekly": 7}.get(rule["freq"], 30) * rule.get("interval", 1)) if rule else timedelta(days=100_000)
        until = when(rule["until"]) if rule and rule.get("until") else None
        for count in range(1000):
            begins = first + step * count
            if begins >= end or (until and begins > until) or (count and not rule):
                return
            if begins + (last - first) > start and utc(begins) not in event["skip"]:
                yield begins, begins + (last - first)

    def event_json(self, event: dict, begins: datetime | None = None) -> dict:
        begins = begins or when(event["start"])
        ends = begins + (when(event["end"]) - when(event["start"]))
        rule = event["repeat"]
        return {
            "event_id": f"occurrence::{event['id']}@{utc(begins)}" if rule else event["id"], "title": event["title"],
            "calendar_id": worlds.uid(f"calendar {event['calendar']}"), "calendar_name": event["calendar"], "start": utc(begins), "end": utc(ends),
            "all_day": event["all_day"], "location": event["location"], "notes": event["notes"], "recurring": bool(rule), "attendees": event.get("attendees"), "alarms": [alarm_json(alarm) for alarm in event.get("alarms") or []],
            "recurrence_rule": {"frequency": rule["freq"], "interval": rule.get("interval", 1), "end_date": rule.get("until")} if rule else None,
        }

    def pim_list_calendar_events(self, request: str) -> dict:
        options = json.loads(request)
        only = self.named("calendar", options["calendar_id"]) if options.get("calendar_id") else None
        start, end = when(options["start"]), when(options["end"])
        found = [(begins, event) for event in self.w["events"] if only in (None, event["calendar"]) for begins, _ in self.occurrences(event, start, end)]
        items = [self.event_json(event, begins) for begins, event in sorted(found, key=lambda pair: pair[0])[: options["limit"]]]
        return {"count": len(items), "items": items}

    def find_event(self, event_id: str) -> tuple[dict, datetime]:
        base, _, stamp = event_id.removeprefix("occurrence::").partition("@")
        for event in self.w["events"]:
            if event["id"] == base:
                begins = when(stamp) if stamp else when(event["start"])
                if utc(begins) not in event["skip"]:
                    return event, begins
        raise helper_error("EVENT_NOT_FOUND", f"No event matched '{event_id}'.", "List calendar events first to discover valid ids.")

    def pim_get_calendar_event(self, event_id: str) -> dict:
        return self.event_json(*self.find_event(event_id))

    def pim_get_calendar_events(self, request: str) -> dict:
        items = [{"event_id": item, "found": True, "event": self.pim_get_calendar_event(item), "error_code": None} for item in json.loads(request)["event_ids"]]
        return {"count": len(items), "items": items}

    def apply_event(self, event: dict, fields: dict, shift_from: datetime) -> None:
        start, end = when(event["start"]), when(event["end"])
        length = end - start
        # As in EventKit, a new start keeps the old end unless the caller moves that too.
        new_start = start + (when(fields["start"]) - shift_from) if fields.get("start") else start
        new_end = end + (when(fields["end"]) - (shift_from + length)) if fields.get("end") else end
        if new_end <= new_start:
            raise helper_error("INVALID_INPUT", "The end date must be later than the start date.", "Provide a valid start and end.")
        event["start"], event["end"] = new_start.isoformat(), new_end.isoformat()
        for key in ("title", "location", "notes", "all_day", "alarms"):
            if key in fields:
                event[key] = fields[key]
        if fields.get("calendar_id"):
            event["calendar"] = self.named("calendar", fields["calendar_id"])
        if fields.get("recurrence"):
            rule = fields["recurrence"]
            event["repeat"] = {"freq": rule.get("frequency"), "interval": rule.get("interval", 1), "until": rule.get("end_date")}

    def pim_create_calendar_event(self, request: str) -> dict:
        fields = json.loads(request)
        event = {"id": worlds.uid(f"new event {len(self.w['events'])}"), "calendar": self.named("calendar", fields["calendar_id"]), "title": fields["title"], "start": fields["start"], "end": fields["end"], "all_day": False, "location": None, "notes": None, "repeat": None, "skip": []}
        self.apply_event(event, fields, when(fields["start"]))
        self.w["events"].append(event)
        return self.event_json(event)

    def scoped(self, event_id: str, options: dict, action: str) -> tuple[dict, datetime, str | None]:
        event, begins = self.find_event(event_id)
        scope = options.get("scope")
        if not event["repeat"]:
            return event, begins, None
        if scope is None:
            raise helper_error("RECURRING_EVENT_SCOPE_REQUIRED", f"'{event['title']}' repeats, so nothing was {action}.", "Ask the user whether they mean one occurrence, that occurrence and all following ones, or the whole series. Then call again with scope 'occurrence', 'following' or 'series'. With an older series ID, pass occurrence_start_iso for 'occurrence' or 'following'.")
        if options.get("occurrence_start"):
            supplied = when(options["occurrence_start"])
            if "@" in event_id and supplied != begins:
                raise helper_error("OCCURRENCE_MISMATCH", f"The event ID and occurrence_start_iso identify different dates. Nothing was {action}.", "List calendar events and use the occurrence ID alone with the requested scope.")
            begins = supplied
        return event, begins, scope

    def split(self, event: dict, begins: datetime, scope: str) -> dict:
        """Take one occurrence, or everything from it on, out of the series and return it as its own event."""
        length = when(event["end"]) - when(event["start"])
        part = {**event, "id": worlds.uid(f"split {len(self.w['events'])}"), "start": begins.isoformat(), "end": (begins + length).isoformat(), "skip": []}
        if scope == "occurrence":
            event["skip"].append(utc(begins))
            part["repeat"] = None
        else:
            part["repeat"] = dict(event["repeat"])
            event["repeat"]["until"] = (begins - timedelta(seconds=1)).isoformat()
        return part

    def pim_update_calendar_event(self, event_id: str, request: str) -> dict:
        fields = json.loads(request)
        event, begins, scope = self.scoped(event_id, fields, "updated")
        if scope in {"occurrence", "following"}:
            event = self.split(event, begins, scope)
            self.w["events"].append(event)
        self.apply_event(event, fields, begins)
        return self.event_json(event)

    def pim_delete_calendar_event(self, event_id: str, request: str = "{}") -> dict:
        event, begins, scope = self.scoped(event_id, json.loads(request), "deleted")
        if scope in {"occurrence", "following"}:
            self.split(event, begins, scope)
        else:
            self.w["events"].remove(event)
        return {"deleted": True, "object_id": event_id, "scope": scope, "occurrence_start": utc(begins) if scope in {"occurrence", "following"} else None}

    def reminder_json(self, item: dict) -> dict:
        due = item["due"] and (item["due"][:10] if item["all_day"] else utc(when(item["due"])))
        return {
            "reminder_id": "x-apple-reminder://" + item["id"], "title": item["title"], "list_id": worlds.uid(f"list {item['list']}"), "list_name": item["list"], "notes": item["notes"],
            "due_date": due, "due_all_day": item["all_day"], "remind_at": item.get("remind_at"), "priority": item["priority"], "completed": item["completed"],
            "completion_date": None, "creation_date": None, "modification_date": None, "tags": [], "subtask_ids": [],
        }

    def find_reminder(self, reminder_id: str) -> dict:
        item = self.find("reminders", "id", reminder_id.removeprefix("x-apple-reminder://"))
        if item is None:
            raise helper_error("REMINDER_NOT_FOUND", f"No reminder matched '{reminder_id}'.", "List reminders first to discover valid ids.")
        return item

    def pim_list_reminder_lists(self) -> dict:
        items = [{"list_id": worlds.uid(f"list {name}"), "title": name, "source_title": "Fernmail", "allows_content_modifications": True, "color_hex": None} for name in self.w["lists"]]
        return {"count": len(items), "items": items}

    def pim_list_reminders(self, request: str) -> dict:
        o = json.loads(request)
        only = self.named("list", o["list_id"]) if o.get("list_id") else None

        def keep(item: dict) -> bool:
            due = when(item["due"]) if item["due"] else None
            return (
                only in (None, item["list"]) and (o.get("include_completed", True) or not item["completed"])
                and (o.get("search") or "").lower() in f"{item['title']}\n{item['notes'] or ''}".lower()
                and (not o.get("due_after") or (due is not None and due >= when(o["due_after"])))
                and (not o.get("due_before") or (due is not None and due <= when(o["due_before"])))
            )

        items = sorted(filter(keep, self.w["reminders"]), key=lambda item: (when(item["due"]).timestamp() if item["due"] else 1e12, item["title"].lower()))
        return {"count": len(items), "items": [self.reminder_json(item) for item in items[: o.get("limit") or 100]]}

    def pim_get_reminder(self, reminder_id: str) -> dict:
        return self.reminder_json(self.find_reminder(reminder_id))

    def apply_reminder(self, item: dict, fields: dict) -> dict:
        if fields.get("list_id"):
            item["list"] = self.named("list", fields["list_id"])
        if "due_date" in fields:
            item["due"] = fields["due_date"] and when(fields["due_date"]).isoformat()
            item["all_day"] = bool(fields.get("due_all_day"))
        item.update({key: fields[key] for key in ("title", "notes", "priority", "completed", "remind_at") if key in fields})
        return self.reminder_json(item)

    def pim_create_reminder(self, request: str) -> dict:
        item = {"id": worlds.uid(f"new reminder {len(self.w['reminders'])}"), "list": "", "title": "", "due": None, "all_day": False, "notes": None, "priority": 0, "completed": False}
        created = self.apply_reminder(item, json.loads(request))
        self.w["reminders"].append(item)
        return created

    def pim_update_reminder(self, reminder_id: str, request: str) -> dict:
        return self.apply_reminder(self.find_reminder(reminder_id), json.loads(request))

    def pim_set_reminder_completed(self, reminder_id: str, completed: str) -> dict:
        return self.apply_reminder(self.find_reminder(reminder_id), {"completed": completed == "true"})

    def pim_delete_reminder(self, reminder_id: str) -> dict:
        self.w["reminders"].remove(self.find_reminder(reminder_id))
        return {"deleted": True, "object_id": reminder_id}

    def pim_create_reminder_list(self, request: str) -> dict:
        title = json.loads(request)["title"]
        self.w["lists"].append(title)
        return {"list_id": worlds.uid(f"list {title}"), "title": title, "created": True}

    def pim_delete_reminder_list(self, list_id: str) -> dict:
        name = self.named("list", list_id)
        self.w["lists"].remove(name)
        self.w["reminders"] = [item for item in self.w["reminders"] if item["list"] != name]
        return {"deleted": True, "object_id": list_id}

    # Contacts

    @staticmethod
    def contact_json(c: dict) -> dict:
        name = f"{c['first_name']} {c['last_name']}".strip() or c["organization"]
        return {**c, "name": name, "phone_count": len(c["phones"]), "email_count": len(c["emails"]), "note": ""}

    def contacts_permission_check(self) -> dict:
        return {"ok": True, "accessible": True, "status": "authorized", "tcc_client": "Eval", "helper_is_responsible": False}

    def contacts_list_contacts(self, limit: str, offset: str) -> dict:
        everyone = [self.contact_json(c) for c in self.w["contacts"]]
        return {"items": everyone[int(offset) : int(offset) + int(limit)], "total": len(everyone)}

    def contacts_search_contacts(self, query: str, limit: str) -> dict:
        found = [c for c in map(self.contact_json, self.w["contacts"]) if query.lower() in c["name"].lower() or query.lower() in c["organization"].lower()]
        return {"items": found[: int(limit)]}

    def contacts_lookup_handles(self, _handles: str) -> dict:
        return {"items": [self.contact_json(c) for c in self.w["contacts"]]}

    def contacts_get_contact(self, contact_id: str) -> dict:
        found = self.find("contacts", "contact_id", contact_id)
        return {"found": True, "contact": self.contact_json(found)} if found else {"found": False}

    @staticmethod
    def methods(raw: str) -> list[dict]:
        return [dict(zip(("label", "value"), row.split(FIELD, 1), strict=True)) for row in raw.split(RECORD) if row]

    def contacts_create_contact(self, first: str, last: str, organization: str, phones: str, emails: str, note: str) -> dict:
        if note:
            raise AppError("Notes cannot be written: macOS reserves the note field for apps with a special entitlement.")
        c = {"contact_id": worlds.uid(f"new contact {len(self.w['contacts'])}") + ":ABPerson", "first_name": first, "last_name": last, "organization": organization, "phones": self.methods(phones), "emails": self.methods(emails)}
        self.w["contacts"].append(c)
        return {"contact_id": c["contact_id"], "name": self.contact_json(c)["name"], "created": True}

    def contacts_update_contact(self, contact_id: str, first: str, last: str, organization: str, phones: str, emails: str, _note: str) -> dict:
        found = self.find("contacts", "contact_id", contact_id)
        if found is None:
            raise AppError(f"Can't get person id \"{contact_id}\".")
        found.update({key: value for key, value in (("first_name", first), ("last_name", last), ("organization", organization)) if value})
        found.update({key: self.methods(value) for key, value in (("phones", phones), ("emails", emails)) if value != "__NOCHANGE__"})
        return {"contact_id": contact_id, "updated": True}

    def contacts_delete_contact(self, contact_id: str) -> dict:
        self.w["contacts"] = [c for c in self.w["contacts"] if c["contact_id"] != contact_id]
        return {"contact_id": contact_id, "deleted": True}

    # Messages and other inline scripts

    def inline_script(self, argv: list[str]) -> str:
        script = "\n".join(argv)
        if "com.apple.MobileSMS" in script:
            return "true"
        if 'tell application "Messages"' in script:
            return self.send_text(script)
        if "display notification" in script:
            self.w["notifications"].append(argv[-3:])
            return ""
        if "set dark mode to" in script:
            dark = "set dark mode to true" in script
            self.w["defaults"]["NSGlobalDomain"]["AppleInterfaceStyle"] = "Dark" if dark else "Light"
            return str(dark).lower()
        return self.unfaked(argv)

    def send_text(self, script: str) -> str:
        if "every file transfer" in script:
            return "".join(f"{number}\t{Path(sent['text']).name}\tfinished\n" for number, sent in enumerate(self.w["texts"]) if sent.get("file"))
        quoted = r'"((?:[^"\\]|\\.)*)"'
        kind, text = re.search(rf"send (POSIX file )?{quoted} to", script, re.S).groups()
        text = re.sub(r"\\(.)", r"\1", text, flags=re.S)
        self.check_fault("messages")
        person = re.search(rf"participant {quoted}", script)
        group = re.search(rf"chat id {quoted}", script)
        if group:
            chat = self.find("chats", "guid", group[1])
            if chat is None:
                raise AppError(NOT_FOUND.format(f'chat id "{group[1]}"'))
            target = chat["name"] or chat["guid"]
        else:
            address = person[1]
            target = address if "@" in address else "+" + re.sub(r"\D", "", address)
            if re.fullmatch(r"\+\d{10}", target):
                target = "+1" + target[1:]
            chat = next((c for c in self.w["chats"] if c["with"] == [target]), {"guid": f"iMessage;-;{target}", "name": None, "with": [target]})
        self.w["texts"].append({"to": target, "text": text, "file": bool(kind)})
        with closing(sqlite3.connect(self.root / "home/Library/Messages/chat.db")) as db:
            worlds.add_message(db, chat, None, text, datetime.now().astimezone().isoformat())
            db.commit()
        return "iMessage"

    # Maps, apps and command-line tools

    def maps(self, command: str, request: str) -> dict:
        o = json.loads(request)
        place = {"name": o.get("query"), "address": "1 Mill Lane", "latitude": 51.5, "longitude": -0.1, "phone": None, "url": None}
        if command == "search-places":
            return {"places": [place]}
        # Maps knows no "home" or "current location" here. It answers with the nearest thing of that name.
        ends = [{**place, "name": "Home Goods Outlet", "address": "Unit 9, Ring Road"} if re.search(r"\b(home|my|current|here)\b", o[key], re.I) else {**place, "name": o[key]} for key in ("origin", "destination")]
        return {"origin": ends[0], "destination": ends[1], "transport": o["transport"], "distance_meters": 4200, "expected_travel_time_seconds": 900, "advisory_notices": []}

    def apps(self, command: str, name: str = ""):
        app = {"name": "TextEdit", "bundle_id": "com.apple.TextEdit", "process_id": 501}
        if command == "running":
            return [app]
        if command.startswith("installed"):
            return {**app, "path": "/System/Applications/TextEdit.app"}
        if command != "frontmost" and name.lower() not in {"textedit", "com.apple.textedit"}:
            raise AppError(f'Can\'t get application process "{name}".')
        return app

    @staticmethod
    def scan_files(args: list[str]) -> list | str:
        """Run the product's own scan here instead of in a process. It only sees the temporary home."""
        from apple_files_mcp import _recent_files_scan as scanner

        if args[0] != "search":
            return scanner._scan(Path(args[-1]), *map(int, args[1:-1]))
        with redirect_stdout(StringIO()) as printed:
            scanner._search(args[1], int(args[2]), [Path(root) for root in args[3:]])
        return printed.getvalue()

    def cli_swiftc(self, args: list[str], _given) -> str:
        Path(args[args.index("-o") + 1]).write_text("placeholder: the eval answers for this helper\n")
        return ""

    def cli_codesign(self, _args, _given) -> str:
        return ""

    cli_killall = cli_codesign

    def cli_open(self, args: list[str], _given) -> str:
        self.w["opened"].append(args)
        return ""

    def cli_pmset(self, _args, _given) -> str:
        return "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t88%; charging; 0:40 remaining present: true"

    def cli_pbpaste(self, _args, _given) -> str:
        return self.w["clipboard"]

    def cli_pbcopy(self, _args, given) -> str:
        self.w["clipboard"] = given
        return ""

    def cli_system_profiler(self, _args, _given) -> dict:
        return {"SPHardwareDataType": [{"machine_name": "MacBook Air", "machine_model": "Mac00,0", "chip_type": "Eval chip", "physical_memory": "16 GB", "serial_number": "EVAL0001"}]}

    def cli_defaults(self, args: list[str], _given) -> str:
        verb, domain, *rest = [arg for arg in args if arg != "-currentHost"]
        if verb == "write":
            self.w["defaults"].setdefault(domain, {})[rest[0]] = rest[2] == "true" if rest[1] == "-bool" else rest[2]
            return ""
        return plistlib.dumps(self.w["defaults"].get(domain, {})).decode()

    def cli_xattr(self, args: list[str], _given) -> str:
        path = args[-1] if args[0] != "-wx" else args[3]
        if args[0] == "-wx":
            self.w["tags"][path] = args[2]
        elif path not in self.w["tags"]:
            raise AppError(f"xattr: {path}: No such xattr: {args[1]}")
        return self.w["tags"].pop(path) if args[0] == "-d" else self.w["tags"][path]

    def cli_shortcuts(self, args: list[str], given) -> str:
        if args[0] == "run":
            self.w["shortcut_runs"].append([args[1:], given])
            return "done"
        if "--folders" in args:
            return "Everyday"
        return "\n".join(f"{name} ({worlds.uid(name)})" if "--show-identifiers" in args else name for name in self.w["shortcuts"])
