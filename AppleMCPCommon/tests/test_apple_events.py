import pytest

from apple_mcp_common import apple_events


# Captured with app-free `osascript -e 'error number N' -- -AppleLanguages '(de)'`.
# For JXA, throw Error(message) with errorNumber set to the same number.
@pytest.mark.parametrize(
    "number,kind,offset,english,german,japanese",
    [
        (-1743, "automation_denied", 18, "Not authorized to send Apple events to current application.",
         "Keine Berechtigung zum Senden von Apple-Events an current application.",
         "current applicationにApple Eventsを送信する権限がありません。"),
        (-1744, "automation_consent_required", 18, "An error of type -1744 has occurred.",
         "Es ist ein Fehler „-1744“ aufgetreten.", "タイプ-1744のエラーが起きました。"),
        (-1712, "timeout", 18, "AppleEvent timed out.",
         "AppleEvent lieferte eine Zeitüberschreitung.", "AppleEventがタイムアウトしました。"),
        (-1728, "object_not_found", 18, "Can\u2019t get «script».",
         "„«script»“ kann nicht gelesen werden.", "«script»を取り出すことはできません。"),
        (-10004, "privilege_violation", 19, "A privilege violation occurred.",
         "Die Zugriffsrechte wurden verletzt.", "アクセス権の違反が起きました。"),
    ],
)
def test_apple_event_errors_in_applescript_and_jxa(monkeypatch, number, kind, offset, english, german, japanese):
    monkeypatch.setattr(apple_events, "_responsible_app_name", lambda: "Terminal")
    for message in (english, german, japanese):
        for prefix in (f"0:{offset}: execution error: ", "execution error: Error: Error: "):
            failure = apple_events.classify_apple_event_error(f"{prefix}{message} ({number})\n", "Calendar")
            assert failure is not None
            assert failure.kind == kind
            assert "Calendar" in failure.suggestion
            if number in {-1743, -1744}:
                assert "System Settings > Privacy & Security > Automation > Terminal > Calendar" in failure.suggestion
            if number == -1744:
                assert "could not show" in failure.suggestion
                assert "signed in" in failure.suggestion
            if number == -1712:
                assert "may still complete" in failure.suggestion
                assert "Do not assume it failed" in failure.suggestion
                assert "Check" in failure.suggestion


@pytest.mark.parametrize(
    "stderr",
    ["", "execution error: Error: Automation failed", "execution error: Error: Text (-1743) inside the message (-2700)"],
)
def test_unrecognized_stderr_falls_back(stderr):
    assert apple_events.classify_apple_event_error(stderr, "Calendar") is None


def test_unidentified_host_names_the_app_running_this_server(monkeypatch):
    monkeypatch.setattr(apple_events, "_responsible_app_name", lambda: None)
    failure = apple_events.classify_apple_event_error("execution error: Error: Error: An error occurred. (-1743)", "Calendar")

    assert failure is not None
    assert "System Settings > Privacy & Security > Automation > the app running this server > Calendar" in failure.suggestion
    assert "Claude, Terminal, or your editor" in failure.suggestion


def test_permission_guidance_uses_the_named_target_when_two_apps_are_involved(monkeypatch):
    monkeypatch.setattr(apple_events, "_responsible_app_name", lambda: "Terminal")
    failure = apple_events.classify_apple_event_error(
        "31:55: execution error: Keine Berechtigung zum Senden von Apple-Events an System Events. (-1743)",
        "Mail", other_target="System Events",
    )

    assert failure is not None
    assert "System Settings > Privacy & Security > Automation > Terminal > System Events" in failure.suggestion
