import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
from mcp import Client

from apple_agent_mcp import media, tools
from apple_agent_mcp.config import load_settings


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    for key in ("APPLE_PHOTOS_ENABLED", "APPLE_MUSIC_MODE", "APPLE_HOME_SNAPSHOT"):
        monkeypatch.delenv(key, raising=False)
    load_settings.cache_clear()
    yield
    load_settings.cache_clear()


def call(name, **arguments):
    async def query():
        async with Client(tools.mcp) as client:
            result = await client.call_tool(name, arguments)
            return result.structured_content["result"]

    return asyncio.run(query())


def test_optional_off_by_default(monkeypatch):
    monkeypatch.setattr(media.subprocess, "run", lambda *args, **kwargs: pytest.fail("Unexpected automation"))
    assert call("apple_search_photos")["error"]["error_code"] == "PHOTOS_DISABLED"
    assert call("apple_get_music")["error"]["error_code"] == "MUSIC_DISABLED"
    assert call("apple_control_music", action="play")["error"]["error_code"] == "MUSIC_DISABLED"
    assert call("apple_get_home")["error"]["error_code"] == "HOME_DISABLED"


def test_media_arguments_and_read_mode(monkeypatch):
    monkeypatch.setenv("APPLE_MUSIC_MODE", " Read ")
    monkeypatch.setenv("APPLE_PHOTOS_ENABLED", " 1 ")
    sent = []

    def run(command, **kwargs):
        assert command[:3] == ["/usr/bin/osascript", "-l", "JavaScript"]
        assert Path(command[3]).is_file()
        sent.append(json.loads(command[4]))
        return subprocess.CompletedProcess(command, 0, '{"items":[]}')

    monkeypatch.setattr(media.subprocess, "run", run)
    assert call("apple_control_music", action="next")["error"]["error_code"] == "PLAYBACK_DISABLED"
    assert call("apple_get_music", action="playlist", query="wrong")["error"]["error_code"] == "INVALID_PLAYLIST"
    assert call("apple_search_photos", action="album")["error"]["error_code"] == "INVALID_QUERY"
    query = 'July "trip"\n東京'
    assert call("apple_search_photos", action="search", query=query, limit=2)["items"] == []
    assert call("apple_get_music", action="playlist", query="112")["ok"]
    assert sent == [
        {"app": "Photos", "action": "search", "query": query, "limit": 2},
        {"app": "Music", "action": "playlist", "query": "112", "limit": 10},
    ]


def test_music_automation_failure(monkeypatch):
    monkeypatch.setenv("APPLE_MUSIC_MODE", "playback")
    monkeypatch.setattr(
        media.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], 1, "", "private (-1743)")
    )
    error = call("apple_control_music", action="pause")["error"]
    assert error["error_code"] == "AUTOMATION_DENIED" and "private" not in error["message"]


def test_home_snapshot(tmp_path, monkeypatch):
    path = tmp_path / "home.json"
    monkeypatch.setenv("APPLE_HOME_SNAPSHOT", str(path))
    path.write_text(
        json.dumps(
            {
                "captured_at": "2026-01-01T00:00:00Z",
                "home": "Flat",
                "rooms": ["Den", "Hall"],
                "scenes": ["Evening"],
                "accessories": [
                    {
                        "room": "Den",
                        "name": "Lamp",
                        "reachable": True,
                        "readings": {"Lamp.power": 1},
                        "serial": "private",
                    },
                    {"room": "Hall", "name": "Light", "reachable": False, "readings": {}},
                ],
            }
        )
    )
    result = call("apple_get_home", section="accessories", room=" Den ")
    assert result["items"] == [{"room": "Den", "name": "Lamp", "reachable": True, "readings": {"Lamp.power": 1}}]
    assert result["live"] is False and result["captured_at"].startswith("2026-01-01")
    assert call("apple_get_home", section="accessories", room="  ")["error"]["error_code"] == "INVALID_ROOM_FILTER"
    assert call("apple_get_home", section="accessories", limit=1)["truncated"]
    assert call("apple_get_home", limit=1)["truncated"]
    assert call("apple_get_home", section="scenes")["items"] == ["Evening"]
    path.write_text('{"home":"private"}')
    assert call("apple_get_home")["error"]["error_code"] == "INVALID_HOME_SNAPSHOT"


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires JavaScript for Automation")
def test_automation_script_with_synthetic_apps(tmp_path):
    # Replace the app factory before evaluation so this check never sends Apple Events.
    script = Path(media.__file__).with_name("media.js").read_text()
    fake = """
    function FakeApp(name) {
        const photo = {id:()=> "p", filename:()=> "pic.jpg", date:()=> "2026-01-01", favorite:()=>true};
        const song = {name:()=> "Song", artist:()=> "Artist", album:()=> "Album"};
        const collection = {0:{id:()=>1, name:()=>"First"}, length:2};
        collection.id = ()=>[1,2];
        collection.name = ()=>["First","Second"];
        collection.byId = id => {
            if (id === "p") return {mediaItems:[photo]};
            if (id === 1) return {tracks:[song]};
            throw Error("unexpected ID");
        };
        if (name === "com.apple.Photos") return {albums:collection, search:q=>q.for ? [photo,photo] : null};
        if (closed) return {running:()=>false};
        return {running:()=>true, playlists:collection, sources:{whose:()=>[{libraryPlaylists:["library"]}]},
                search:(library, q)=>library==="library" && q.for ? [song] : null,
                playerState:()=> "playing", currentTrack:song, pause:()=>{}};
    }
    """
    path = tmp_path / "test.js"

    def run(app, action, query="test", limit=1, *, closed=False):
        path.write_text(f"const closed = {json.dumps(closed)};\n" + fake + script.replace("Application(", "FakeApp("))
        request = json.dumps({"app": app, "action": action, "query": query, "limit": limit})
        return json.loads(
            subprocess.check_output(["/usr/bin/osascript", "-l", "JavaScript", str(path), request], timeout=5)
        )

    photos = run("Photos", "search")
    assert photos["truncated"] and len(photos["items"]) == 1
    assert run("Photos", "search", "")["items"] == []
    assert run("Photos", "albums", limit=2)["items"][1]["name"] == "Second"
    assert run("Photos", "album", "p")["items"][0]["filename"] == "pic.jpg"
    assert run("Music", "playlists")["truncated"]
    assert run("Music", "playlist", "1")["items"][0]["artist"] == "Artist"
    assert run("Music", "search")["items"][0]["title"] == "Song"
    assert run("Music", "status")["track"]["title"] == "Song"
    assert run("Music", "pause") == {"requested": "pause"}
    assert run("Music", "status", closed=True) == {"state": "stopped", "track": None}
    assert run("Music", "pause", closed=True)["already_stopped"]


@pytest.mark.skipif(sys.platform != "darwin", reason="Requires Swift Foundation on macOS")
def test_swift_snapshot_permissions_and_mcp_read(tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[2] / "Companions/Home/Snapshot.swift"
    path = tmp_path / "private" / "home.json"
    script = tmp_path / "test.swift"
    script.write_text(
        source.read_text()
        + """
    let url = URL(fileURLWithPath: CommandLine.arguments[1])
    let lamp = Accessory(room: "Office", name: "Desk lamp", reachable: true, readings: ["Lamp.power": 1])
    for name in ["Previous", "Current"] {
        try Snapshot(captured_at: Date(), home: name, rooms: ["Office"], scenes: [], accessories: [lamp]).save(to: url)
    }
    """
    )
    subprocess.run(["swift", str(script), str(path)], check=True, timeout=90)
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
    monkeypatch.setenv("APPLE_HOME_SNAPSHOT", str(path))
    result = call("apple_get_home", section="accessories")
    assert result["home"] == "Current"
    assert result["items"][0]["readings"] == {"Lamp.power": 1}
