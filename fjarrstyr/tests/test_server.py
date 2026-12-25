import audioop
import json
import math
import struct
import sys
import time
from pathlib import Path

import pytest
from aiohttp import WSServerHandshakeError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
from auth import MAX_FAILS, PAUSE_SECONDS, Auth


def tone(start, frames, rate):
    t = [2 * math.pi * 440 * (start + n) / rate for n in range(frames)]
    return struct.pack(f"<{frames * 2}h", *(v for x in t for v in (int(20000 * math.sin(x)), int(5000 * math.sin(x)))))


class FakeScreen:
    def monitors(self):
        return [{"left": 0, "top": 0, "width": 1001, "height": 501},
                {"left": -1001, "top": 0, "width": 1001, "height": 501}]

    def grab(self, monitor, width, quality, force):
        return b"jpeg" if force else None

    def close(self):
        pass


class FakePC:
    Screen = FakeScreen

    def __init__(self):
        self.calls = []
        self.locked = False
        self.at = 0, 0

    def record_sound(self, rate, frames):
        """A tone to the left, a quieter one to the right, then silence, then again."""
        for i in range(10**6):
            time.sleep(0.002)
            if i % 40 < 30:
                yield tone(i * frames, frames, rate)
            else:
                yield bytes(frames * 4)

    def is_locked(self):
        return self.locked

    def cursor(self):
        return self.at

    def move(self, x, y):
        self.at = x, y
        self.calls.append(("move", x, y))

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append((name, *a))


@pytest.fixture
def pc():
    return FakePC()


@pytest.fixture
def auth(tmp_path):
    return Auth(tmp_path / "m.json")


@pytest.fixture
async def client(aiohttp_client, pc, auth):
    return await aiohttp_client(server.make_app(auth, pc, server.DEFAULT_CONFIG))


def origin(client):
    return {"Origin": f"http://127.0.0.1:{client.port}"}


async def do_pair(client, auth):
    r = await client.post("/api/pair", json={"code": auth.code}, headers=origin(client))
    assert r.status == 200
    return r


async def open_ws(client):
    """Connect and wait until the screen is known."""
    ws = await client.ws_connect("/ws", headers=origin(client))
    while (await ws.receive()).data != b"jpeg":
        pass
    return ws


async def settle(ws):
    """Commands are handled in order, so a new picture means the earlier ones are done."""
    await ws.send_json({"t": "view", "on": True})
    while (await ws.receive()).data != b"jpeg":
        pass


def test_code_works_once_and_tokens_are_hashed(auth):
    code = auth.code
    token = auth.pair(f"{code[:4]} {code[4:]}")
    assert auth.check(token) and not auth.check("x") and not auth.check(None)
    assert auth.pair(code) is None
    assert token not in auth.path.read_text()


def test_wrong_codes_pause_pairing(tmp_path):
    now = [0.0]
    auth = Auth(tmp_path / "m.json", clock=lambda: now[0])
    first = auth.code
    for _ in range(MAX_FAILS):
        assert auth.pair("nej") is None
    assert auth.code != first
    assert auth.pair(auth.code) is None and auth.wait_seconds() == PAUSE_SECONDS
    now[0] = PAUSE_SECONDS + 1
    assert auth.pair(auth.code)


async def test_everything_needs_pairing(client, pc):
    assert (await client.get("/")).status == 200
    assert (await client.get("/api/me")).status == 401
    with pytest.raises(WSServerHandshakeError) as e:
        await client.ws_connect("/ws", headers=origin(client))
    assert e.value.status == 401 and pc.calls == []


async def test_pairing_cookie(client, auth):
    r = await do_pair(client, auth)
    cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert (await client.get("/api/me")).status == 200


async def test_other_sites_are_refused(client, auth):
    await do_pair(client, auth)
    for headers in ({"Origin": "http://evil.example"}, {}):
        with pytest.raises(WSServerHandshakeError) as e:
            await client.ws_connect("/ws", headers=headers)
        assert e.value.status == 403
        assert (await client.post("/api/pair", json={"code": auth.code}, headers=headers)).status == 403
    assert (await client.get("/", headers={"Host": "evil.example"})).status == 403


async def test_files_outside_web_are_not_served(client):
    for path in ("/../server.py", "/%2e%2e/server.py", "/..%5cserver.py", "/server.py"):
        assert (await client.get(path)).status in (403, 404)


async def test_commands(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    pc.calls.clear()
    for m in ({"t": "click", "x": 0.5, "y": 0.5}, {"t": "click", "x": 9, "y": -9, "button": "right"},
              {"t": "scroll", "x": 0, "y": 0, "dy": 99999}, {"t": "text", "text": "åäö"},
              {"t": "key", "key": "c", "mods": ["ctrl"]}, {"t": "launch", "i": 1}):
        await ws.send_json(m)
    await settle(ws)
    assert pc.calls == [("move", 500, 250), ("click", "left"), ("move", 1000, 0), ("click", "right"),
                        ("move", 0, 0), ("scroll", 0, 2400), ("type_text", "åäö"),
                        ("press", "c", ["ctrl"]), ("launch", "explorer.exe")]


async def test_second_monitor(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    await ws.send_json({"t": "monitor", "i": 1})
    await settle(ws)
    assert ("move", -501, 250) in pc.calls  # the mouse comes along
    pc.calls.clear()
    await ws.send_json({"t": "monitor", "i": 1})  # already there: left alone
    await ws.send_json({"t": "move", "x": 0.5, "y": 0})
    await settle(ws)
    assert pc.calls == [("move", -501, 0)]


async def test_click_and_drag_where_the_mouse_is(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    pc.calls.clear()
    for m in ({"t": "down"}, {"t": "up"}, {"t": "down", "button": "right"}, {"t": "up", "button": "right"},
              {"t": "up"}, {"t": "scroll", "dy": -120}):
        await ws.send_json(m)
    await settle(ws)
    assert pc.calls == [("button", "left", True), ("button", "left", False), ("button", "right", True),
                        ("button", "right", False), ("scroll", 0, -120)]


async def test_joystick_moves_scrolls_and_stops(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    pc.at = 100, 100
    await ws.send_json({"t": "stick", "x": 1, "y": 0})
    await server.asyncio.sleep(0.3)
    await ws.send_json({"t": "stick", "scroll": 1})
    await server.asyncio.sleep(0.3)
    await ws.send_json({"t": "stick"})
    await settle(ws)
    x, y = pc.at
    assert 180 < x < 420 and y == 100
    scrolled = sum(c[2] for c in pc.calls if c[0] == "scroll")
    assert 300 < scrolled < 1000
    await server.asyncio.sleep(0.1)
    assert pc.at == (x, y)


async def test_joystick_stops_at_the_edge_and_when_the_phone_goes_quiet(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    pc.at = 20, 250
    await ws.send_json({"t": "stick", "x": -1, "y": 0})
    await server.asyncio.sleep(server.STICK_SILENCE + 0.2)
    assert pc.at == (0, 250)
    pc.calls.clear()
    await server.asyncio.sleep(0.1)
    assert pc.calls == []


async def test_bad_messages_do_not_disconnect(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    pc.calls.clear()
    for raw in ("x", "[]", "1", "{}", '{"t":"nope"}', '{"t":"launch","i":-1}', '{"t":"launch","i":99}',
                '{"t":"move","x":NaN,"y":0}', '{"t":"quality","value":[]}', '{"t":"monitor","i":Infinity}',
                '{"t":"stick","x":NaN}', '{"t":"keys","down":["w","win"]}', '{"t":"keys","down":5}', '{"t":"scroll","dy":NaN}'):
        await ws.send_str(raw)
    await settle(ws)
    assert pc.calls == []


async def test_mouse_button_released_on_disconnect(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    await ws.send_json({"t": "down", "x": 0, "y": 0})
    await settle(ws)
    await ws.close()
    for _ in range(50):
        if ("button", "left", False) in pc.calls:
            return
        await server.asyncio.sleep(0.02)
    pytest.fail("button still held")


async def test_locked_screen_is_reported(client, auth, pc):
    pc.locked = True
    await do_pair(client, auth)
    ws = await client.ws_connect("/ws", headers=origin(client))
    assert (await ws.receive_json())["problem"] == "locked"


async def test_capture_failure_is_not_called_locked_and_recovers(client, auth, monkeypatch):
    def broken(*a):
        raise OSError("BitBlt")
    monkeypatch.setattr(FakeScreen, "grab", broken)
    await do_pair(client, auth)
    ws = await client.ws_connect("/ws", headers=origin(client))
    assert (await ws.receive_json())["problem"] == "capture"
    monkeypatch.undo()
    assert (await ws.receive_json(timeout=5))["problem"] is None
    while (await ws.receive(timeout=5)).data != b"jpeg":
        pass


async def test_forgotten_phone_is_disconnected(client, auth):
    await do_pair(client, auth)
    ws = await open_ws(client)
    auth.path.unlink()
    while not (msg := await ws.receive(timeout=8)).type == server.WSMsgType.CLOSE:
        pass
    assert msg.data == 4401


def test_tailscale_status():
    me = {"TailscaleIPs": ["fd7a::1", "100.101.2.3"], "DNSName": "Dator.tail1.ts.net."}
    assert server.parse_tailscale({"BackendState": "Running", "Self": me}) == (
        "100.101.2.3", ["dator.tail1.ts.net", "dator"])
    assert server.parse_tailscale({"BackendState": "Stopped", "Self": me}) == (None, [])
    me["TailscaleIPs"] = ["192.168.1.2"]
    assert server.parse_tailscale({"BackendState": "Running", "Self": me})[0] is None


def test_config_is_created_and_read(tmp_path):
    path = tmp_path / "config.json"
    assert server.load_config(path) == server.DEFAULT_CONFIG
    path.write_text(json.dumps({"port": 1}), encoding="utf-8-sig")
    assert server.load_config(path)["port"] == 1


async def test_through_tailscale_https(aiohttp_client, pc, auth):
    client = await aiohttp_client(server.make_app(auth, pc, server.DEFAULT_CONFIG, ["dator.t.ts.net"]))
    headers = {"Host": "dator.t.ts.net", "Origin": "https://dator.t.ts.net"}
    r = await client.post("/api/pair", json={"code": auth.code}, headers=headers)
    assert r.status == 200 and "Secure" in r.headers["Set-Cookie"]
    token = r.cookies[server.COOKIE].value
    ws = await client.ws_connect("/ws", headers={**headers, "Cookie": f"{server.COOKIE}={token}"})
    assert (await ws.receive_json())["t"] == "state"


def test_serve_status():
    def web(host, target):
        return {"Web": {host: {"Handlers": {"/": {"Proxy": target}}}}}
    ok = "http://127.0.0.1:8765"
    assert server.parse_serve(web("dator.t.ts.net:443", ok), 8765) == "https://dator.t.ts.net"
    assert server.parse_serve(web("dator.t.ts.net:443", "http://127.0.0.1:3000"), 8765) is None
    assert server.parse_serve(web("dator.t.ts.net:8443", ok), 8765) is None
    assert server.parse_serve({}, 8765) is None


async def test_wasd_keys_are_held_until_released(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    pc.calls.clear()
    for down in (["w"], ["w"], ["w", "d"], ["d", "space"], []):
        await ws.send_json({"t": "keys", "down": down})
    await settle(ws)
    assert [c[1:] for c in pc.calls] == [("w", True), ("d", True), ("w", False), ("space", True),
                                         ("d", False), ("space", False)]


async def test_wasd_keys_released_when_quiet_and_on_disconnect(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    await ws.send_json({"t": "keys", "down": ["w"]})
    await server.asyncio.sleep(server.STICK_SILENCE + 0.25)
    assert pc.calls[-1] == ("game_key", "w", False)
    await ws.send_json({"t": "keys", "down": ["a"]})
    await settle(ws)
    assert pc.calls[-1] == ("game_key", "a", True)
    await ws.close()
    await server.asyncio.sleep(0.1)
    assert ("game_key", "a", False) in pc.calls


async def test_joystick_in_wasd_mode_sends_real_movement(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    pc.calls.clear()
    await ws.send_json({"t": "stick", "x": 1, "y": 0, "game": True})
    await server.asyncio.sleep(0.3)
    await ws.send_json({"t": "stick"})
    await settle(ws)
    assert {c[0] for c in pc.calls} == {"move_by"}
    assert 80 < sum(c[1] for c in pc.calls) < 330


def test_game_keys_match():
    source = (Path(server.__file__).parent / "windows.py").read_text(encoding="utf-8")
    line = next(x for x in source.splitlines() if x.startswith("GAME_KEYS"))
    assert set(eval(line.split("=", 1)[1])) == server.GAME_KEYS


async def open_sound(client):
    return await client.ws_connect("/sound", headers=origin(client))


async def test_sound_needs_pairing_and_the_right_page(client, auth):
    with pytest.raises(WSServerHandshakeError) as e:
        await open_sound(client)
    assert e.value.status == 401
    await do_pair(client, auth)
    with pytest.raises(WSServerHandshakeError) as e:
        await client.ws_connect("/sound", headers={"Origin": "http://evil.example"})
    assert e.value.status == 403


async def test_sound_can_be_decoded_and_silence_is_not_sent(client, auth):
    await do_pair(client, auth)
    ws = await open_sound(client)
    messages = [await ws.receive_bytes(timeout=5) for _ in range(70)]
    numbers = [struct.unpack_from("<I", m)[0] for m in messages]
    assert all((n - 1) % 40 < 30 for n in numbers) and numbers == sorted(numbers)
    m = messages[20]
    assert len(m) == 12 + server.Sound.__init__.__globals__["FRAMES"]
    start = (numbers[20] - 1) * 960
    for channel, (offset, wanted) in enumerate(((4, 20000), (8, 5000))):
        state = struct.unpack_from("<hB", m, offset)
        pcm, _ = audioop.adpcm2lin(m[12 + channel * 480:12 + (channel + 1) * 480], 2, state)
        original = audioop.tomono(tone(start, 960, 48000), 2, 1 - channel, channel)
        assert audioop.max(original, 2) > wanted * 0.9
        error = audioop.rms(audioop.add(pcm, audioop.mul(original, 2, -1), 2), 2)
        assert error < audioop.rms(original, 2) * 0.1


async def test_sound_capture_stops_when_nobody_listens(client, auth):
    await do_pair(client, auth)
    ws = await open_sound(client)
    await ws.receive_bytes(timeout=5)
    source = client.app[server.SOUND]
    assert len(source.listeners) == 1
    await ws.close()
    await server.asyncio.sleep(0.1)
    assert not source.listeners
    ws = await open_sound(client)  # and starts again
    assert await ws.receive_bytes(timeout=5)


async def test_sound_failure_is_explained(client, auth, pc, monkeypatch):
    def broken(rate, frames):
        raise RuntimeError("no speaker")
        yield
    monkeypatch.setattr(client.app[server.SOUND], "record", broken)
    await do_pair(client, auth)
    ws = await open_sound(client)
    assert (await ws.receive_json(timeout=5))["t"] == "error"
