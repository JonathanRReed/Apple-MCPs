"""Run the real search script against made-up mail.

Every handler that talks to Mail is replaced, so nothing here launches or reads Mail.
`eventTotal` adds up the Apple events that the replaced handlers would have sent.
"""

import re
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from apple_mail_mcp.config import Settings
from apple_mail_mcp.mail_bridge import AppleMailBridge, MailBridgeError
from apple_mail_mcp.tools import mail_search_messages

SCRIPT = Path(__file__).resolve().parents[1] / "src" / "apple_mail_mcp" / "applescripts" / "search_messages.applescript"
EVENTS = {
    "listAccounts": 2, "unifiedInboxes": 3, "mailboxesNamed": 2, "everyMailbox": 2, "accountEnabled": 1, "messageCount": 1,
    "receivedAt": 1, "datesOf": 1, "readColumns": 6, "recipientsOf": 2,
}

FAKE_MAIL = """
script fakeMail
    property parent : subjectScript
    property eventTotal : 0
    property reads : 0
    property accounts : {ACCOUNTS}
    property boxes : {BOXES}

    on boxNamed(boxKey)
        repeat with candidate in my boxes
            if boxKey of candidate is boxKey then return contents of candidate
        end repeat
    end boxNamed
    on listAccounts()
        set my eventTotal to (my eventTotal) + 2
        set {names, ids} to {{}, {}}
        repeat with entry in my accounts
            set end of names to item 1 of entry
            set end of ids to item 2 of entry
        end repeat
        return {names, ids}
    end listAccounts
    on unifiedInboxes()
        set my eventTotal to (my eventTotal) + 3
        set {owners, names, found} to {{}, {}, {}}
        repeat with candidate in my boxes
            if isInbox of candidate then
                set end of owners to owner of candidate
                set end of names to label of candidate
                set end of found to boxKey of candidate
            end if
        end repeat
        return {owners, names, found}
    end unifiedInboxes
    on mailboxesNamed(accountId, mailboxName)
        set my eventTotal to (my eventTotal) + 2
        set {names, found} to {{}, {}}
        repeat with candidate in my boxes
            if owner of candidate is accountId and label of candidate is mailboxName then
                set end of names to label of candidate
                set end of found to boxKey of candidate
            end if
        end repeat
        return {names, found}
    end mailboxesNamed
    on everyMailbox(accountId)
        set my eventTotal to (my eventTotal) + 2
        set {names, found} to {{}, {}}
        repeat with candidate in my boxes
            if owner of candidate is accountId then
                set end of names to label of candidate
                set end of found to boxKey of candidate
            end if
        end repeat
        return {names, found}
    end everyMailbox
    on accountEnabled(accountId)
        set my eventTotal to (my eventTotal) + 1
        return true
    end accountEnabled
    on messageCount(boxKey)
        set my eventTotal to (my eventTotal) + 1
        set candidate to my boxNamed(boxKey)
        if failure of candidate is not 0 then error "Mail got an error." number (failure of candidate)
        return count of mail of candidate
    end messageCount
    on receivedAt(boxKey, messageIndex)
        set my eventTotal to (my eventTotal) + 1
        return received of item messageIndex of mail of my boxNamed(boxKey)
    end receivedAt
    on messagesFrom(boxKey, firstIndex, lastIndex)
        return items firstIndex thru lastIndex of mail of my boxNamed(boxKey)
    end messagesFrom
    on matchesIn(boxKey, criteria, lowerDate)
        set candidate to my boxNamed(boxKey)
        if failure of candidate is not 0 then error "Mail got an error." number (failure of candidate)
        set matched to {}
        repeat with entry in mail of candidate
            set entry to contents of entry
            set keep to (queryText of criteria is "" or topic of entry contains queryText of criteria or author of entry contains queryText of criteria)
            if senderText of criteria is not "" and author of entry does not contain senderText of criteria then set keep to false
            if unreadOnly of criteria and seen of entry then set keep to false
            if lowerDate is not missing value and (received of entry < lowerDate or received of entry ≥ beforeDate of criteria) then set keep to false
            if keep then set end of matched to entry
        end repeat
        return matched
    end matchesIn
    on datesOf(theMessages)
        set my eventTotal to (my eventTotal) + 1
        set found to {}
        repeat with entry in theMessages
            set end of found to received of entry
        end repeat
        return found
    end datesOf
    on readColumns(theMessages)
        set my eventTotal to (my eventTotal) + 6
        set my reads to (my reads) + 1
        set columns to {{}, {}, {}, {}, {}, {}}
        repeat with entry in theMessages
            set end of item 1 of columns to messageId of entry
            set end of item 2 of columns to topic of entry
            set end of item 3 of columns to author of entry
            set end of item 4 of columns to received of entry
            set end of item 5 of columns to seen of entry
            set end of item 6 of columns to messageId of entry
        end repeat
        ON_READ
        return columns
    end readColumns
    on recipientsOf(boxKey, wantedId)
        set my eventTotal to (my eventTotal) + 2
        repeat with entry in mail of my boxNamed(boxKey)
            if messageId of entry is wantedId then return recipients of entry
        end repeat
    end recipientsOf
    OVERRIDE
end script
"""


def _quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def message(number: int, epoch: int, subject: str = "Hello", sender: str = "a@example.com", read: bool = True, to: str = "me@example.com") -> str:
    return (
        f"{{messageId:{number}, topic:{_quoted(subject)}, author:{_quoted(sender)}, received:subjectScript's dateFromEpoch({_quoted(str(epoch))}), "
        f"seen:{str(read).lower()}, recipients:{{{_quoted(to)}}}}}"
    )


def box(owner: str, label: str, messages: list[str], inbox: bool = True, failure: int = 0) -> str:
    return (
        f"{{boxKey:{_quoted(owner + '/' + label)}, owner:{_quoted(owner)}, label:{_quoted(label)}, isInbox:{str(inbox).lower()}, "
        f"failure:{failure}, mail:{{{', '.join(messages)}}}}}"
    )


@pytest.fixture(scope="module")
def compiled(tmp_path_factory) -> Path:
    if sys.platform != "darwin":
        pytest.skip("AppleScript compilation and execution require macOS")
    destination = tmp_path_factory.mktemp("search") / "search.scpt"
    subprocess.run(["osacompile", "-o", str(destination), str(SCRIPT)], check=True, capture_output=True, timeout=45)
    return destination


Search = Callable[..., tuple[AppleMailBridge, list[int]]]


@pytest.fixture
def fake_mail(compiled, monkeypatch) -> Search:
    def build(boxes: list[str], accounts: tuple[str, ...] = ("Work", "Home"), on_read: str = "", override: str = "") -> tuple[AppleMailBridge, list[int]]:
        events: list[int] = []
        source = FAKE_MAIL.replace("{ACCOUNTS}", "{" + ", ".join(f"{{{_quoted(name)}, {_quoted(name)}}}" for name in accounts) + "}")
        for name in re.findall(r"^on (\w+)", override):
            source = re.sub(rf"    on {name}\(.*?end {name}\n", "", source, flags=re.DOTALL)
        source = source.replace("{BOXES}", "{" + ", ".join(boxes) + "}").replace("ON_READ", on_read).replace("OVERRIDE", override)
        # A script object's properties are set before the variables of `run` exist, so both live in one handler.
        harness = (
            "on search(subjectScript, arguments)\n" + source + "\nset output to fakeMail's searchMail(arguments)\n"
            "return ((eventTotal of fakeMail) as text) & linefeed & output\nend search\n"
            "on run argv\nreturn my search(load script (POSIX file (item 1 of argv)), items 2 thru -1 of argv)\nend run\n"
        )
        bridge = AppleMailBridge(script_timeout=60)

        def run_script(name: str, args: list[str]) -> str:
            assert name == SCRIPT.name
            result = subprocess.run(["osascript", "-", str(compiled), *args], input=harness, capture_output=True, text=True, timeout=90, check=False)
            if result.returncode:
                raise MailBridgeError(result.stderr.strip())
            count, _, output = result.stdout.rstrip("\n").partition("\n")
            events.append(int(count))
            return output

        monkeypatch.setattr(bridge, "_run_script", run_script)
        return bridge, events

    return build


def ids(result) -> list[int]:
    return [int(item.message_id.rsplit("|", 1)[1]) for item in result.results]


def test_the_newest_messages_of_every_account_are_merged(fake_mail) -> None:
    work = [message(number, 1000 - number) for number in range(1, 6)]
    home = [message(number, 2000 - number) for number in range(11, 16)]
    bridge, _ = fake_mail([box("Work", "INBOX", work), box("Home", "INBOX", home)])

    result = mail_search_messages("*", limit=6, bridge=bridge, settings=Settings())

    assert ids(result) == [11, 12, 13, 14, 15, 1]
    assert (result.count, result.has_more, result.partial, result.not_searched) == (6, True, False, [])


def test_each_account_keeps_its_newest_message_within_the_limit(fake_mail) -> None:
    busy = [message(number, 1000 - number) for number in range(1, 9)]
    bridge, _ = fake_mail([box("Work", "INBOX", busy), box("Home", "INBOX", [message(21, 50), message(22, 40)]), box("Club", "INBOX", [message(31, 30)])], accounts=("Work", "Home", "Club"))

    def search(limit: int):
        return mail_search_messages("*", limit=limit, each_account=True, bridge=bridge, settings=Settings())

    assert ids(search(5)) == [1, 2, 3, 21, 31]
    assert ids(search(2)) == [1, 21], "with more accounts than room, the ones with the newest mail"
    assert search(5).has_more is True


def test_everything_that_fits_leaves_nothing_more(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 100), message(2, 50)])])

    result = mail_search_messages("*", limit=2, bridge=bridge, settings=Settings())

    assert (ids(result), result.has_more) == ([1, 2], False)


def test_a_localized_inbox_is_searched(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "Posteingang", [message(1, 100)]), box("Work", "INBOX", [message(9, 900)], inbox=False)])

    result = mail_search_messages("*", bridge=bridge, settings=Settings(), account="Work")

    assert [(item.mailbox, item.subject) for item in result.results] == [("Posteingang", "Hello")]


def test_an_account_missing_from_the_unified_inbox_falls_back_to_the_name_or_is_reported(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 100)], inbox=False), box("Home", "Posteingang", [message(2, 200)], inbox=False)])

    result = mail_search_messages("*", bridge=bridge, settings=Settings())

    assert ids(result) == [1]
    assert result.partial is True
    assert [(gap.account, gap.mailbox) for gap in result.not_searched] == [("Home", None)]
    assert "mail_list_mailboxes" in result.not_searched[0].reason


def test_a_mailbox_that_cannot_be_read_is_reported_next_to_the_results(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 100)]), box("Home", "INBOX", [], failure=-10000)])

    result = mail_search_messages("*", bridge=bridge, settings=Settings())

    assert ids(result) == [1]
    assert result.partial is True
    assert [(gap.account, gap.mailbox) for gap in result.not_searched] == [("Home", "INBOX")]
    assert "(-10000)" in result.not_searched[0].reason


def test_nothing_readable_is_an_error_not_an_empty_success(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [], failure=-10000)])

    result = mail_search_messages("*", bridge=bridge, settings=Settings(), account="Work")

    assert result.ok is False and "(-10000)" in result.message


def test_a_mistyped_mailbox_is_an_error_not_an_empty_result(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 100)]), box("Work", "Archive", [], inbox=False)])

    result = mail_search_messages("*", mailbox="Archvie", bridge=bridge, settings=Settings())
    assert result.ok is False and "MAILBOX_NOT_FOUND" in result.message

    # One account holding it is enough, even when it is empty.
    empty = mail_search_messages("*", mailbox="Archive", bridge=bridge, settings=Settings())
    assert (empty.count, empty.partial) == (0, False)


def test_the_result_says_where_it_looked(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 100)]), box("Work", "Archive", [message(2, 50, "Leeds")], inbox=False)], accounts=("Work",))

    def searched(query: str, **arguments) -> str:
        return mail_search_messages(query, bridge=bridge, settings=Settings(), **arguments).searched

    assert searched("Hello") == "Inboxes of every account"
    assert searched("Hello", account="Work") == "Inboxes of Work"
    assert searched("Leeds", mailbox="Archive") == "Archive in every account"
    assert searched("nothing", mailbox="Archive", account="Work") == "Archive in Work"
    empty = searched("Leeds")
    assert empty.startswith("Only the inboxes of every account")
    assert '"Archive"' in empty and '"*"' in empty and "mail_list_mailboxes" in empty


def test_a_star_searches_every_mailbox_for_one_event_each(fake_mail) -> None:
    quiet = [box("Work", f"Project {number}", [message(100 + number, 10)], inbox=False) for number in range(20)]
    bridge, events = fake_mail([box("Work", "INBOX", [message(1, 100)]), box("Work", "Archive", [message(2, 50, "Leeds trip")], inbox=False), *quiet], accounts=("Work",))

    result = mail_search_messages("Leeds", mailbox="*", bridge=bridge, settings=Settings())

    assert [(item.mailbox, item.subject) for item in result.results] == [("Archive", "Leeds trip")]
    assert result.searched == "Every mailbox in every account"
    # Two for the accounts, two to list the mailboxes, one date query for each of the 22, one more pass of six where there was a match.
    assert events == [2 + 2 + 22 + 6]


def test_many_unread_mailboxes_are_reported_together(fake_mail) -> None:
    slow = [box("Work", f"Project {number}", [], inbox=False, failure=-1712) for number in range(8)]
    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 100)]), *slow], accounts=("Work",))

    result = mail_search_messages("Hello", mailbox="*", bridge=bridge, settings=Settings())

    assert (ids(result), result.partial) == ([1], True)
    assert [(gap.account, gap.mailbox) for gap in result.not_searched] == [("Work", "Project 0, Project 1, Project 2 and 5 more")]


def test_an_account_that_could_not_answer_may_hold_the_mailbox(fake_mail) -> None:
    unanswered = """on mailboxesNamed(accountId, mailboxName)
        if ACCOUNTS then error "Mail got an error." number -10000
        return {{}, {}}
    end mailboxesNamed"""

    bridge, _ = fake_mail([], override=unanswered.replace("ACCOUNTS", 'accountId is "Home"'))
    result = mail_search_messages("*", mailbox="Archive", bridge=bridge, settings=Settings())
    assert (result.count, result.partial) == (0, True)
    assert [(gap.account, gap.mailbox) for gap in result.not_searched] == [("Home", "Archive")]

    bridge, _ = fake_mail([], override=unanswered.replace("ACCOUNTS", "true"))
    nobody = mail_search_messages("*", mailbox="Archive", bridge=bridge, settings=Settings())
    assert nobody.ok is False and "(-10000)" in nobody.message


def test_running_out_of_time_returns_what_was_found_and_says_so(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 100)]), box("Home", "INBOX", [message(2, 200)], failure=-1712)])

    result = mail_search_messages("*", bridge=bridge, settings=Settings())

    assert (ids(result), result.partial) == ([1], True)
    assert "ran out of time" in result.not_searched[0].reason and "since" in result.not_searched[0].reason


def test_the_script_stops_asking_mail_at_its_deadline(compiled) -> None:
    harness = f"set s to load script (POSIX file \"{compiled}\")\nset deadline of s to (current date) - 1\ns's secondsLeft()"
    result = subprocess.run(["osascript", "-e", harness], capture_output=True, text=True, timeout=90, check=False)

    assert "OUT_OF_TIME (-1712)" in result.stderr
    # Each handler that sends an event is bounded by the time that is left.
    source = SCRIPT.read_text()
    for name in EVENTS:
        body = source.split(f"on {name}(", 1)[1].split(f"end {name}", 1)[0]
        assert "with timeout of (my secondsLeft()) seconds" in body, name


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"query": "report"}, [3, 1]),
        ({"query": "*", "sender": "bob"}, [4, 3]),
        ({"query": "report", "sender": "bob"}, [3]),
        ({"query": "*", "unread_only": True}, [4, 2]),
        ({"query": "*", "since": "1970-01-01T00:03:20Z"}, [4, 3, 2]),
        ({"query": "*", "before": "1970-01-01T00:03:20Z"}, [1]),
        ({"query": "*", "since": "1970-01-01T00:03:20Z", "before": "1970-01-01T01:06:40+01:00"}, [3, 2]),
        ({"query": "*", "recipient": "TEAM@"}, [4, 2]),
        ({"query": "*", "recipient": "team@", "limit": 1}, [4]),
    ],
)
def test_filters(fake_mail, arguments, expected) -> None:
    mail = [
        message(1, 100, subject="Report A"),
        message(2, 200, read=False, to="team@example.com"),
        message(3, 300, subject="report B", sender="Bob <bob@example.com>"),
        message(4, 400, sender="bob@example.com", read=False, to="team@example.com"),
    ]
    bridge, _ = fake_mail([box("Work", "INBOX", mail)])

    result = mail_search_messages(**arguments, account="Work", bridge=bridge, settings=Settings())

    assert ids(result) == expected
    assert result.partial is False


def test_the_newest_matches_win_in_a_mailbox_that_is_not_in_date_order(fake_mail) -> None:
    order = [5, 1, 9, 3, 7, 2, 8]
    bridge, _ = fake_mail([box("Work", "INBOX", [message(number, number * 100, subject="report") for number in order])])

    result = mail_search_messages("report", limit=3, account="Work", bridge=bridge, settings=Settings())

    assert (ids(result), result.has_more) == ([9, 8, 7], True)


def test_the_newest_messages_are_read_from_a_mailbox_that_lists_the_oldest_first(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [message(number, number * 100) for number in range(1, 9)])])

    result = mail_search_messages("*", limit=2, account="Work", bridge=bridge, settings=Settings())

    assert (ids(result), result.has_more) == ([8, 7], True)


def test_mail_arriving_during_a_read_does_not_mix_up_rows(fake_mail) -> None:
    shifted = "if my reads is 1 then set item 6 of columns to {99} & item 6 of columns"
    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 100)])], on_read=shifted)
    assert ids(mail_search_messages("*", account="Work", bridge=bridge, settings=Settings())) == [1]

    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 100)])], on_read="set item 6 of columns to {99}")
    assert "kept changing" in mail_search_messages("*", account="Work", bridge=bridge, settings=Settings()).message


def test_a_recipient_search_past_its_bound_says_so(fake_mail) -> None:
    mail = [message(number, 1000 - number) for number in range(1, 204)]
    bridge, _ = fake_mail([box("Work", "INBOX", mail)])

    result = mail_search_messages("*", recipient="nobody@", account="Work", bridge=bridge, settings=Settings())

    assert (result.results, result.partial) == ([], True)
    assert "newest 200" in result.not_searched[0].reason


def test_a_thread_scan_never_settles_for_part_of_the_mailbox(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [], failure=-1712)])
    with pytest.raises(MailBridgeError, match="-1712"):
        bridge.search_messages("Hello", mailbox="INBOX", limit=None, account="Work")

    twice = [box("Work", "INBOX", [message(1, 100)]), box("Work", "inbox", [message(2, 100)])]
    bridge, _ = fake_mail(twice)
    with pytest.raises(MailBridgeError, match="MAILBOX_AMBIGUOUS"):
        bridge.search_messages("Hello", mailbox="INBOX", limit=None, account="Work")

    bridge, _ = fake_mail([box("Work", "INBOX", [message(number, number) for number in range(1, 150)])])
    assert len(bridge.search_messages("Hello", mailbox="INBOX", limit=None, account="Work")) == 149


def test_a_25_result_search_costs_a_fixed_number_of_events(fake_mail) -> None:
    def cost(size: int, **arguments) -> int:
        mail = [message(number, 10000 - number) for number in range(1, size + 1)]
        bridge, events = fake_mail([box("Work", "INBOX", mail)], accounts=("Work",))
        assert mail_search_messages(limit=25, bridge=bridge, settings=Settings(), **arguments).count == 25
        return events[0]

    assert cost(30, query="*") == cost(200, query="*") == 14
    assert cost(30, query="Hello") == cost(200, query="Hello") == 12


def test_the_event_counts_used_here_match_the_script() -> None:
    source = SCRIPT.read_text()
    for name, expected in EVENTS.items():
        body = source.split(f"on {name}(", 1)[1].split(f"end {name}", 1)[0]
        assert len(re.findall(r"\bget \w|to return (?:enabled|count|date received) of", body)) == expected, name


def test_date_received_iso_is_the_same_instant_with_an_offset(fake_mail) -> None:
    bridge, _ = fake_mail([box("Work", "INBOX", [message(1, 1767776400)])])

    item = mail_search_messages("*", account="Work", bridge=bridge, settings=Settings()).results[0]

    parsed = datetime.fromisoformat(item.date_received_iso)
    assert parsed.tzinfo is not None and parsed.timestamp() == 1767776400
    assert item.date_received and item.date_received != item.date_received_iso


@pytest.mark.parametrize("arguments", [{"since": "yesterday"}, {"before": ""}, {"since": "2026-02-01", "before": "2026-01-01"}])
def test_a_bad_date_is_refused_with_a_form_that_works(arguments) -> None:
    result = mail_search_messages("*", **arguments, bridge=AppleMailBridge(), settings=Settings())

    assert result.error_code == "INVALID_INPUT"
    assert "2026-01-31" in result.suggestion
