import json

import pytest

import discord
import server
import voice
from test_server import FakePC, auth, client, do_pair, info, open_ws, pc, until  # noqa: F401

APPS = {"Steam": "steam.lnk", "Discord": "discord.lnk", "Microsoft Word": "word.lnk", "Counter-Strike 2": "steam://rungameid/730",
        "Minecraft Launcher": "mc.lnk"}


@pytest.fixture
def v(tmp_path):
    return voice.Voice(voice.Phrases(tmp_path / "fraser.json"), server.DEFAULT_CONFIG["program"])


def opened(v, *texts):
    note, steps = v.understand(list(texts), APPS, {"Hämtade filer": "C:\\dl"})
    return steps[0]["target"] if steps else note


@pytest.mark.parametrize("said, target", [
    ("open Steam", "steam.lnk"), ("Öppna Discord.", "discord.lnk"), ("can you open Word please", "word.lnk"),
    ("start counter strike 2", "steam://rungameid/730"), ("play Minecraft", "mc.lnk"), ("open Notepad", "notepad.exe"),
    ("öppna youtube", "https://www.youtube.com"), ("open my downloads", "C:\\dl"), ("gå till svt.se", "https://svt.se"),
    ("discord", "discord.lnk"), ("öppna Spotify", "spotify:"),
])
def test_open(v, said, target):
    assert opened(v, said) == target


def test_unknown_things_do_nothing(v):
    for said in ("open the pod bay doors", "I had a nice day", "close discord", "discard", ""):
        assert v.understand([said], APPS, {})[1] == [], said


def test_next_guess_is_used(v):
    assert opened(v, "open steel mill", "open steam") == "steam.lnk"


@pytest.mark.parametrize("said, step", [
    ("Volume up", {"t": "key", "key": "volup", "mods": [], "times": 5}), ("pausa musiken", {"t": "key", "key": "playpause", "mods": [], "times": 1}),
    ("byt skärm", {"t": "swap"}), ("switch the screen", {"t": "swap"}), ("starta om datorn", {"t": "power", "how": "restart"}),
    ("skriv Hej, jag kommer", {"t": "text", "text": "Hej, jag kommer"}), ("call captain teapot on Discord", {"t": "call", "name": "captain teapot"}),
    ("close the window", {"t": "key", "key": "f4", "mods": ["alt"], "times": 1}), ("tryck på enter", {"t": "key", "key": "enter", "mods": [], "times": 1}),
    ("sök efter pizza & öl", {"t": "web", "url": "https://www.google.com/search?q=pizza+%26+%C3%B6l"}),
])
def test_commands(v, said, step):
    assert v.understand([said], APPS, {})[1][0] == step


def test_own_phrases(v, tmp_path):
    assert "förstår inte" in v.phrases.save("hi", ["dance"])
    assert v.phrases.save("", ["mute"]) and v.phrases.save("hi", [" "])
    assert v.phrases.save("Release the kraken", ["call captain teapot on discord"]) is None
    assert v.phrases.save("game time", ["open steam", "", "volume 40"]) is None
    for said in (["release the kraken"], ["Release the Kraken!"], ["please the kraken", "release the kraken"], ["release a kraken"]):
        assert v.understand(said, APPS, {})[1] == [{"t": "call", "name": "captain teapot"}], said
    for said in ("the kraken", "release", "rock the boat", "someone rang"):
        assert v.understand([said], APPS, {})[1] == [], said
    assert [s["t"] for s in v.understand(["game time"], APPS, {})[1]] == ["open", "key", "key"]
    assert v.phrases.save("release the KRAKEN", ["mute"]) is None  # replaces
    again = voice.Phrases(tmp_path / "fraser.json")
    assert [p["say"] for p in again.all] == ["game time", "release the KRAKEN"]
    again.remove("game time")
    assert len(voice.Phrases(tmp_path / "fraser.json").all) == 1


# ---------- from the phone ----------

@pytest.fixture
def app_data(monkeypatch, tmp_path):
    monkeypatch.setattr(server.tempfile, "gettempdir", lambda: str(tmp_path))


async def say(ws, *texts, **more):
    await ws.send_json({"t": "say", "texts": list(texts), **more})
    return await info(ws, "said")


async def test_say(app_data, client, auth, pc, monkeypatch):
    await do_pair(client, auth)
    pc.apps = lambda: APPS
    ws = await open_ws(client)
    await ws.send_json({"t": "listen"})
    assert (await say(ws, "open steam"))["ok"]
    await until(lambda: ("launch", "steam.lnk") in pc.calls)
    assert not (await say(ws, "blah blah"))["ok"]
    assert (await say(ws, "byt skärm"))["ok"]
    assert (await info(ws, "said"))["swap"]
    await say(ws, "volume 10")
    await until(lambda: pc.calls.count(("press", "volup", [])) == 5)
    assert pc.calls.count(("press", "voldown", [])) == 50
    # Never without asking, also in the user's own phrases.
    await ws.send_json({"t": "phrases", "save": {"say": "good night", "do": "pause\nshut down the computer"}})
    assert (m := await info(ws, "phrases"))["saved"] and m["all"][0]["do"] == ["pause", "shut down the computer"]
    for text in ("shut down the computer", "good night"):
        m = await say(ws, text)
        assert m["ask"] == [text] and not [c for c in pc.calls if c[0] == "power"]
    assert (await say(ws, "good night", sure=True))["ok"]
    await until(lambda: ("power", "off") in pc.calls)
    pc.locked = True
    before = len(pc.calls)
    assert not (await say(ws, "mute"))["ok"] and not [c for c in pc.calls[before:] if c[0] == "press"]


async def test_call_reports_back(app_data, client, auth, pc, monkeypatch):
    await do_pair(client, auth)
    pc.apps = lambda: {}
    ws = await open_ws(client)
    called = []
    monkeypatch.setattr(discord, "call", lambda pc, name: called.append(name))
    assert (await say(ws, "call captain teapot"))["busy"]
    assert not (await info(ws, "said")).get("busy") and called == ["captain teapot"]

    def fails(pc, name):
        raise discord.Problem("nope")
    monkeypatch.setattr(discord, "call", fails)
    await say(ws, "call captain teapot")
    assert (await info(ws, "said")) == {"t": "said", "note": "nope", "ok": False}


# ---------- Discord ----------

class FakeDiscord:
    """Behaves like Discord on the PC: `people` is who the search finds."""
    def __init__(self, people=(), other=False):
        self.people, self.other, self.title, self.typed, self.did = people, other, None, "", []

    def focus(self, programs):
        return self.title is not None

    def launch(self, target):
        assert target.startswith("discord://")
        self.title = "Friends - Discord"

    def front_window(self):
        return ("game.exe", "Game") if self.other or self.title is None else ("Discord.exe", self.title)

    def press(self, key, mods=()):
        self.did.append((key, *mods))
        if key == "k":
            self.typed = ""
        elif key == "enter":
            self.title = next((f"@{p} - Discord" for p in self.people), self.title)

    def type_text(self, text):
        self.typed += text


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(discord, "START", 0.3)


def test_discord_call(quick):
    d = FakeDiscord(["Captain Teapot 🫖"])
    discord.call(d, "captain teapot", pause=0.02)
    assert d.typed == "@captain teapot" and d.did[-1] == ("discordcall", "ctrl")


@pytest.mark.parametrize("d", [FakeDiscord(["Someone else"]), FakeDiscord(), FakeDiscord(["Captain Teapot"], other=True)])
def test_never_calls_the_wrong_one(quick, d):
    with pytest.raises(discord.Problem):
        discord.call(d, "captain teapot", pause=0.02)
    assert ("discordcall", "ctrl") not in d.did
    if d.other:
        assert not d.did  # never types into another program
