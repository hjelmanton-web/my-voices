import audioop
import json
import math
import shutil
import struct
import sys
import time
import zipfile
from pathlib import Path

import pytest
from aiohttp import WSServerHandshakeError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import files
import server
import share
import update
from auth import MAX_FAILS, PAUSE_SECONDS, Auth


def tone(start, frames, rate):
    t = [2 * math.pi * 440 * (start + n) / rate for n in range(frames)]
    return struct.pack(f"<{frames * 2}h", *(v for x in t for v in (int(20000 * math.sin(x)), int(5000 * math.sin(x)))))


class FakeScreen:
    def monitors(self):
        return [{"left": 0, "top": 0, "width": 1001, "height": 501},
                {"left": -1001, "top": 0, "width": 1001, "height": 501}]

    changing = False
    count = 0

    def shot(self, monitor):
        FakeScreen.count += self.changing
        return 160, 90, bytes([FakeScreen.count % 256, 90, 160, 255]) * (160 * 90)

    def close(self):
        pass


class FakePC:
    Screen = FakeScreen

    def __init__(self):
        self.calls = []
        self.locked = False
        self.at = 0, 0
        self.places = {}

    def record_sound(self, rate, frames):
        """A tone to the left, a quieter one to the right, then silence, then again."""
        for i in range(10**6):
            time.sleep(0.002)
            if i % 40 < 30:
                yield tone(i * frames, frames, rate)
            else:
                yield bytes(frames * 4)

    def folders(self):
        return self.places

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


async def picture(ws):
    while (msg := await ws.receive(timeout=5)).type != server.WSMsgType.BINARY:
        assert msg.type == server.WSMsgType.TEXT
    return msg.data


async def open_ws(client):
    """Connect and wait until the screen is known."""
    ws = await client.ws_connect("/ws", headers=origin(client))
    await picture(ws)
    return ws


async def settle(ws):
    """Commands are handled in order, so a new picture means the earlier ones are done."""
    await ws.send_json({"t": "view", "on": True})
    await picture(ws)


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
    assert (await info(ws, "state"))["problem"] == "locked"


async def test_capture_failure_is_not_called_locked_and_recovers(client, auth, monkeypatch):
    def broken(*a):
        raise OSError("BitBlt")
    monkeypatch.setattr(FakeScreen, "shot", broken)
    await do_pair(client, auth)
    ws = await client.ws_connect("/ws", headers=origin(client))
    assert (await info(ws, "state"))["problem"] == "capture"
    monkeypatch.undo()
    assert (await info(ws, "state"))["problem"] is None
    await picture(ws)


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
    await info(ws, "state")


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
    assert len(m) == 16 + server.Sound.__init__.__globals__["FRAMES"]
    start = (numbers[20] - 1) * 960
    for channel, (offset, wanted) in enumerate(((8, 20000), (12, 5000))):
        state = struct.unpack_from("<hB", m, offset)
        pcm, _ = audioop.adpcm2lin(m[16 + channel * 480:16 + (channel + 1) * 480], 2, state)
        original = audioop.tomono(tone(start, 960, 48000), 2, 1 - channel, channel)
        assert audioop.max(original, 2) > wanted * 0.9
        error = audioop.rms(audioop.add(pcm, audioop.mul(original, 2, -1), 2), 2)
        assert error < audioop.rms(original, 2) * 0.1


async def test_sound_says_when_it_was_played(client, auth):
    await do_pair(client, auth)
    ws = await open_sound(client)
    await ws.send_str("123.5")
    while (msg := await ws.receive(timeout=5)).type != server.WSMsgType.TEXT:
        pass
    answer = msg.json()
    assert answer["asked"] == 123.5 and abs(answer["clock"] - server.clock()) < 1000
    at = struct.unpack_from("<I", await ws.receive_bytes(timeout=5), 4)[0]
    assert 15 <= server.clock() - at < 500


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


async def test_jpeg_until_the_phone_asks_for_video(client, auth):
    await do_pair(client, auth)
    ws = await client.ws_connect("/ws", headers=origin(client))
    assert (await picture(ws))[:2] == b"\xff\xd8"
    await ws.send_json({"t": "ack"})
    await ws.send_json({"t": "video", "on": True})
    decoder = server.video.av.CodecContext.create("h264", "r")
    data = await picture(ws)
    assert data[:3] in (b"\0\0\0", b"\0\0\1")
    frame = decoder.decode(server.video.av.Packet(data)) + decoder.decode(None)
    pixel = frame[0].to_ndarray(format="bgr24")[40, 80]
    assert (frame[0].width, frame[0].height) == (160, 96) and abs(pixel.astype(int) - (0, 90, 160)).max() < 8


async def test_still_video_goes_quiet_and_unanswered_video_pauses(client, auth, monkeypatch):
    await do_pair(client, auth)
    ws = await client.ws_connect("/ws", headers=origin(client))
    await ws.send_json({"t": "video", "on": True})

    async def count(seconds, ack):
        end, n = time.monotonic() + seconds, 0
        while (left := end - time.monotonic()) > 0:
            try:
                msg = await ws.receive(timeout=left)
            except (server.asyncio.TimeoutError, TimeoutError):
                break
            if msg.type == server.WSMsgType.BINARY:
                n += 1
                if ack:
                    await ws.send_json({"t": "ack"})
        return n
    await count(0.7, True)
    assert await count(0.5, True) == 0  # nothing changes, nothing is sent
    monkeypatch.setattr(FakeScreen, "changing", True)
    assert 20 <= await count(1, True) <= 33  # an even 30 per second
    assert 3 <= await count(1.5, False) <= 14  # stops soon when the phone does not keep up


async def test_pictures_go_on_after_video_fails(client, auth, monkeypatch):
    monkeypatch.setattr(FakeScreen, "changing", True)
    await do_pair(client, auth)
    ws = await client.ws_connect("/ws", headers=origin(client))
    await ws.send_json({"t": "video", "on": True})
    for _ in range(6):
        await picture(ws)  # never answered
    await ws.send_json({"t": "video", "on": False})
    got = 0
    while got < 8:
        data = await picture(ws)
        if data[:2] == b"\xff\xd8":
            got += 1
            await ws.send_json({"t": "ack"})


def test_video_size_is_whole_blocks():
    assert server.video.size_for(1920, 1080, 1280) == (1280, 720)
    assert server.video.size_for(1366, 768, 1792) == (1360, 768)
    assert server.video.size_for(1080, 1920, 1280) == (1072, 1904)


# ---------- video call ----------

def test_candidates_get_the_known_address():
    line = "candidate:1 1 udp 2113937151 2d4a-x.local 54040 typ host generation 0 ufrag a"
    assert share.candidate_for(line, "100.64.1.2").split()[4:6] == ["100.64.1.2", "54040"]
    assert share.candidate_for(line.replace("udp", "tcp"), "100.64.1.2") is None
    assert share.candidate_for(line.replace("host", "srflx"), "100.64.1.2") is None
    assert share.candidate_for("nonsense", "100.64.1.2") is None
    assert share.without_candidates("v=0\r\na=candidate:1 x\r\na=mid:0\r\n") == "v=0\r\na=mid:0\r\n"


class FakeProcess:
    done = None

    def poll(self):
        return self.done

    def terminate(self):
        self.done = 0


@pytest.fixture
def shares(client, pc, monkeypatch):
    pc.browsers = lambda: ["browser"]
    pc.screen_order = lambda monitors: range(len(monitors))
    opened = []

    def open_browser(host, browser, name):
        opened.append((host, name, FakeProcess()))
        return opened[-1][2]
    monkeypatch.setattr(share.Host, "open_browser", open_browser)
    client.app[server.SHARES].opened = opened
    return client.app[server.SHARES]


async def info(ws, kind):
    while True:
        msg = await ws.receive(timeout=5)
        if msg.type == server.WSMsgType.TEXT and (m := msg.json())["t"] == kind:
            return m
        assert msg.type in (server.WSMsgType.TEXT, server.WSMsgType.BINARY)


async def until(check):
    for _ in range(300):
        if check():
            return
        await server.asyncio.sleep(0.01)
    raise AssertionError("did not happen")


THUMB = [share.Shares.thumb(*FakeScreen().shot(None))[0]] * (32 * 18)


async def test_video_call(client, auth, shares):
    await do_pair(client, auth)
    phone = await client.ws_connect("/ws", headers=origin(client))
    await phone.send_json({"t": "call", "on": True})
    await until(lambda: shares.opened)
    host, name, process = shares.opened[0]
    for bad in ("/share", "/share?key=wrong"):
        with pytest.raises(WSServerHandshakeError) as e:
            await client.ws_connect(bad, headers=origin(client))
        assert e.value.status == 403
    with pytest.raises(WSServerHandshakeError):
        await client.ws_connect(f"/share?key={host.key}", headers={"Origin": "http://evil.example"})
    page = await client.ws_connect(f"/share?key={host.key}", headers=origin(client))
    with pytest.raises(WSServerHandshakeError):  # the key works once
        await client.ws_connect(f"/share?key={host.key}", headers=origin(client))
    await page.send_json({"t": "ready", "cursor": True, "thumb": THUMB})
    join = await info(page, "join")
    assert (join["width"], join["fps"]) == (1280, 60)
    await page.send_json({"t": "offer", "id": join["id"], "sdp": "v=0\r\n"})
    assert (await info(phone, "offer"))["sdp"] == "v=0\r\n"
    await phone.send_json({"t": "answer", "sdp": "v=1\r\n"})
    assert await info(page, "answer") == {"t": "answer", "sdp": "v=1\r\n", "id": join["id"]}
    await phone.send_json({"t": "candidate", "mid": "0", "line": "candidate:1 1 udp 1 x.local 5000 typ host"})
    assert "127.0.0.1 5000" in (await info(page, "candidate"))["line"]
    session = next(iter(client.app[server.SESSIONS]))
    await phone.send_json({"t": "live", "on": True})
    await until(lambda: session.live)
    await phone.send_json({"t": "quality", "value": "low"})
    assert (await info(page, "params"))["width"] == 1024
    await page.close()  # the window is closed on the PC: ordinary pictures again
    await info(phone, "call_ended")
    await picture(phone)
    assert not session.live and process.done == 0 and not shares.hosts


async def test_sharing_stops_after_the_phone_left(client, auth, shares, monkeypatch):
    monkeypatch.setattr(share, "LINGER", 0.2)
    await do_pair(client, auth)
    phone = await client.ws_connect("/ws", headers=origin(client))
    await phone.send_json({"t": "call", "on": True})
    await until(lambda: shares.opened)
    host, _, process = shares.opened[0]
    page = await client.ws_connect(f"/share?key={host.key}", headers=origin(client))
    await page.send_json({"t": "ready", "cursor": True, "thumb": THUMB})
    await info(page, "join")
    await phone.close()
    await info(page, "leave")
    await until(lambda: process.done == 0 and not shares.hosts)


async def test_failing_call_keeps_the_pictures(client, auth, shares):
    await do_pair(client, auth)
    phone = await client.ws_connect("/ws", headers=origin(client))
    await phone.send_json({"t": "call", "on": True})
    for attempt in range(2):  # English names, then Swedish
        await until(lambda: len(shares.opened) > attempt)
        host = shares.opened[attempt][0]
        page = await client.ws_connect(f"/share?key={host.key}", headers=origin(client))
        # Black instead of what is on the screen, and a refusal.
        await page.send_json([{"t": "ready", "cursor": True, "thumb": [0] * 576}, {"t": "failed", "failed": "nej"}][attempt])
    await info(phone, "call_ended")
    await phone.send_json({"t": "ack"})
    await phone.send_json({"t": "quality", "value": "low"})
    await picture(phone)
    assert shares.join(None, 0, [1]) is None  # no new attempt for a while


# ---------- files ----------

@pytest.fixture
def home(pc, tmp_path):
    for name in ("Hämtade filer", "Dokument"):
        (tmp_path / "home" / name).mkdir(parents=True)
        pc.places[name] = str(tmp_path / "home" / name)
    (tmp_path / "home" / "secret.txt").write_text("no")
    docs = tmp_path / "home" / "Dokument"
    (docs / "Räkningar").mkdir()
    (docs / "Räkningar" / "el & vatten.pdf").write_bytes(b"pdf" * 100)
    (docs / ".hidden").write_text("x")
    return tmp_path / "home"


async def test_files_need_pairing(client, auth, home):
    for path in ("/api/files", "/api/files?folder=Dokument", "/api/file?folder=Dokument&path=a"):
        assert (await client.get(path)).status == 401
    assert (await client.post("/api/upload?name=a", data=b"x", headers=origin(client))).status == 401
    await do_pair(client, auth)
    assert (await client.post("/api/upload?name=a", data=b"x", headers={"Origin": "http://evil.example"})).status == 403
    assert not list((home / "Hämtade filer").iterdir())


async def test_browse_and_download(client, auth, home):
    await do_pair(client, auth)
    assert (await (await client.get("/api/files")).json())["folders"] == ["Hämtade filer", "Dokument"]
    assert (await (await client.get("/api/files?folder=Dokument")).json()) == {
        "folders": ["Räkningar"], "files": [], "more": False}
    r = await client.get("/api/files", params={"folder": "Dokument", "path": "Räkningar"})
    assert (await r.json())["files"] == [{"name": "el & vatten.pdf", "size": 300}]
    r = await client.get("/api/file", params={"folder": "Dokument", "path": "Räkningar/el & vatten.pdf"})
    assert await r.read() == b"pdf" * 100 and r.headers["Content-Disposition"].startswith("attachment")


async def test_files_outside_the_folders_are_refused(client, auth, home):
    (home / "Dokument" / "link").symlink_to(home)
    await do_pair(client, auth)
    for path in ("../secret.txt", "/etc/passwd", "link/secret.txt", "Räkningar/../../secret.txt", "..\\secret.txt",
                 "C:\\x", "a:b"):
        r = await client.get("/api/file", params={"folder": "Dokument", "path": path})
        assert r.status == 404, path
    assert (await client.get("/api/files?folder=Annat")).status == 404


async def test_upload(client, auth, home):
    await do_pair(client, auth)
    data = bytes(range(256)) * 5000  # far more than an ordinary request may hold
    for wanted in ("bild.jpg", "bild (2).jpg"):  # never replaces a file
        r = await client.post("/api/upload", params={"name": "../../bild.jpg"}, data=data, headers=origin(client))
        assert (await r.json())["name"] == wanted
        assert (home / "Hämtade filer" / wanted).read_bytes() == data


async def test_half_an_upload_leaves_nothing(client, auth, home):
    await do_pair(client, auth)
    cookie = next(iter(client.session.cookie_jar))
    reader, writer = await server.asyncio.open_connection("127.0.0.1", client.port)
    writer.write(f"POST /api/upload?name=a.bin HTTP/1.1\r\nHost: 127.0.0.1:{client.port}\r\nContent-Length: 9000000\r\n"
                 f"Origin: http://127.0.0.1:{client.port}\r\nCookie: {cookie.key}={cookie.value}\r\n\r\n".encode() + b"x" * 300000)
    await writer.drain()
    folder = home / "Hämtade filer"
    await until(lambda: list(folder.iterdir()))
    writer.close()
    await until(lambda: not list(folder.iterdir()))


def test_safe_names():
    assert files.safe_name("a/b\\c?.txt") == "c_.txt"
    assert files.safe_name("CON.txt") == "_CON.txt"
    assert files.safe_name("x. . ") == "x"
    assert files.safe_name("..") == "fil"
    assert files.safe_name("å" * 300 + ".jpeg").endswith(".jpeg") and len(files.safe_name("å" * 300 + ".jpeg")) == 150


# ---------- updates ----------

def release(path, version, server_code="import sys; sys.exit(0)", extra=()):
    with zipfile.ZipFile(path, "w") as z:
        for name, text in (("version.json", json.dumps({"version": version, "news": "nytt"})), ("server.py", server_code),
                           ("requirements.txt", "same"), ("web/app.js", "new"), ("tests/x.py", "no"), *extra):
            z.writestr(f"my-voices-x/fjarrstyr/{name}", text)
        z.writestr("my-voices-x/index.html", "not ours")


@pytest.fixture
def old(tmp_path, monkeypatch):
    here = tmp_path / "app"
    (here / "web").mkdir(parents=True)
    for name, text in (("version.json", '{"version": 1}'), ("server.py", "old"), ("requirements.txt", "same"),
                       ("web/app.js", "old"), ("config.json", "mine")):
        (here / name).write_text(text)
    monkeypatch.setattr(update, "HERE", here)
    monkeypatch.setenv("FJARRSTYR_START", "1")
    data, archive, told = tmp_path / "data", tmp_path / "r.zip", []
    data.mkdir()

    def fetch(url, target=None):
        assert url.startswith("https://")
        if target is None:
            return zipfile.ZipFile(archive).read("my-voices-x/fjarrstyr/version.json")
        shutil.copy(archive, target)
    monkeypatch.setattr(update, "fetch", fetch)
    monkeypatch.setattr(update, "installed", lambda folder=here: json.loads((Path(folder) / "version.json").read_text()))
    return here, data, archive, told, update.Updater(data, told.append)


async def test_update(old):
    here, data, archive, told, updater = old
    release(archive, 2)
    await updater.look()
    assert told[-1]["latest"] == 2 and told[-1]["possible"] and not updater.restart.is_set()
    await updater.install()
    assert updater.restart.is_set()
    assert (here / "web/app.js").read_text() == "new" and (here / "config.json").read_text() == "mine"
    assert not (here / "tests").exists() and not (here / "index.html").exists()
    assert (data / "forra/web/app.js").read_text() == "old" and (data / "uppdaterad.txt").exists()
    update.settle(data)
    assert not (data / "forra").exists() and not (data / "uppdaterad.txt").exists()


async def test_cleaning_up_does_not_disturb_an_update(old, monkeypatch):
    here, data, archive, told, updater = old
    release(archive, 2)
    real = update.run

    def slow(*args, **kwargs):
        time.sleep(0.3)
        return real(*args, **kwargs)
    monkeypatch.setattr(update, "run", slow)
    job = server.asyncio.create_task(updater.install())
    await server.asyncio.sleep(0.15)
    await updater.settle()  # what happens 15 seconds after the start
    await job
    assert updater.restart.is_set() and (data / "forra").exists() and (data / "uppdaterad.txt").exists()


@pytest.mark.parametrize("version, code", [(2, "import nothing_like_this"), (1, "")])
async def test_bad_update_changes_nothing(old, version, code):
    here, data, archive, told, updater = old
    release(archive, version, code)
    await updater.install()
    assert not updater.restart.is_set() and not told[-1]["busy"] and "gick inte" in told[-1]["note"]
    assert (here / "server.py").read_text() == "old" and not (data / "uppdaterad.txt").exists()


async def test_version_that_did_not_start_is_not_offered_again(old):
    here, data, archive, told, _ = old
    (data / "misslyckad.txt").write_text("2")
    updater = update.Updater(data, told.append)
    release(archive, 2)
    await updater.look(True)
    assert told[-1]["latest"] == 1 and "startade inte" in told[-1]["note"]
    release(archive, 3)
    await updater.look()
    assert told[-1]["latest"] == 3 and not told[-1]["note"]


def test_update_stays_in_its_folder(tmp_path):
    release(tmp_path / "r.zip", 2, extra=[("../../../evil.txt", "x")])
    with pytest.raises(ValueError):
        update.unpack(tmp_path / "r.zip", tmp_path / "ny")
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path.parent / "evil.txt").exists()


async def test_new_phone_app_can_be_fetched_without_pairing(client):
    r = await client.get("/app")
    assert r.status == 200 and (await r.read())[:2] == b"PK"
    assert "Fjarrstyr.apk" in r.headers["Content-Disposition"]


def test_sharing_waits_longer_after_each_failure(tmp_path):
    class Pc:
        browsers = staticmethod(lambda: [])

    def pause(shares):
        shares.failed("x")
        return round(shares.paused_until - time.monotonic())

    shares = share.Shares(Pc(), 1, tmp_path)
    assert pause(shares) == share.PAUSE and shares.problem == "x"  # it has never worked here
    shares = share.Shares(Pc(), 1, tmp_path)
    shares.good = "browser", ()
    assert [pause(shares) for _ in range(4)] == [20, 60, 180, 300]
    shares.paused_until = 0
    assert shares.join(None, 0, [{}]) is None and "Chrome" in shares.problem
