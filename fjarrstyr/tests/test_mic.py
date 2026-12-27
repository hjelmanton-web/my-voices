import asyncio
import json
import threading
import time

import pytest

import mic
import server
from mic import PIECE, Mic, Pieces
from test_server import FakePC, auth, client, do_pair, open_ws, origin  # noqa: F401

CABLE = {"speaker": "S", "mic": "cable", "loud": False}


class MicPC(FakePC):
    def __init__(self):
        super().__init__()
        self.mics, self.ends, self.heard = ["mine", "mine", "headset"], dict(CABLE), []

    def cable(self):
        return self.ends

    def default_mics(self):
        return list(self.mics)

    def set_default_mics(self, ids):
        self.mics = [new or old for new, old in zip(ids, self.mics)]

    def play_voice(self, speaker, rate, next_piece, started):
        started()
        while (piece := next_piece()) is not None:
            self.heard.append((piece, list(self.mics)))


@pytest.fixture
def pc():
    return MicPC()


async def until(check):
    for _ in range(300):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("too slow")


async def told(ws):
    while True:
        msg = await ws.receive(timeout=5)
        if msg.type == server.WSMsgType.TEXT and (m := json.loads(msg.data))["t"] == "mic":
            return m


def test_pieces_come_out_whole_and_in_order():
    p, sound = Pieces(), bytes(i % 251 for i in range(PIECE * 5))
    for i in range(0, len(sound), 100):
        p.put(sound[i:i + 100])
    assert b"".join(p.next() for _ in range(5)) == sound


def test_pieces_wait_for_a_few_before_starting_and_after_a_gap():
    p, out = Pieces(), []
    thread = threading.Thread(target=lambda: [out.append(x) for x in iter(p.next, None)])
    thread.start()
    p.put(bytes(PIECE * 2))
    time.sleep(0.05)
    assert not out
    p.put(bytes(PIECE))
    time.sleep(0.05)
    assert len(out) == 3
    p.put(bytes(PIECE))
    time.sleep(0.05)
    assert len(out) == 3  # it ran dry, so it collects again
    p.close()
    thread.join(2)
    assert not thread.is_alive()


def test_old_sound_is_dropped_when_too_much_waits():
    p = Pieces()
    p.put(b"".join(bytes([i]) * PIECE for i in range(40)))
    assert len(p.waiting) == mic.READY and p.next()[0] == 37


def test_microphone_is_put_back(pc, tmp_path):
    m, p, notes = Mic(pc, tmp_path / "mic.json"), Pieces(), []
    p.put(bytes(PIECE * 3))
    thread = threading.Thread(target=m.talk, args=(p, notes.append))
    thread.start()
    time.sleep(0.1)
    assert pc.mics == ["cable"] * 3 and notes == [None]
    p.close()
    thread.join(2)
    assert pc.mics == ["mine", "mine", "headset"] and not (tmp_path / "mic.json").exists()


def test_microphone_is_put_back_after_a_crash(pc, tmp_path):
    (tmp_path / "mic.json").write_text(json.dumps(["mine", "mine", "headset"]))
    pc.mics = ["cable", "other", "cable"]  # the user has changed one since then
    Mic(pc, tmp_path / "mic.json").restore()
    assert pc.mics == ["mine", "other", "headset"] and not (tmp_path / "mic.json").exists()


def test_says_so_when_windows_refuses_to_switch(pc, tmp_path, monkeypatch):
    def refuse(ids):
        raise OSError("no")
    monkeypatch.setattr(pc, "set_default_mics", refuse, raising=False)
    m, p, notes = Mic(pc, tmp_path / "mic.json"), Pieces(), []
    p.put(bytes(PIECE * 3))
    thread = threading.Thread(target=m.talk, args=(p, notes.append))
    thread.start()
    time.sleep(0.1)
    p.close()
    thread.join(2)
    assert notes == [mic.MANUAL] and len(pc.heard) == 3


def test_a_second_phone_takes_over(pc, tmp_path):
    m, first, second = Mic(pc, tmp_path / "mic.json"), Pieces(), Pieces()
    threads = [threading.Thread(target=m.talk, args=(p, lambda note: None)) for p in (first, second)]
    threads[0].start()
    time.sleep(0.05)
    threads[1].start()
    threads[0].join(2)
    assert first.closed and not threads[0].is_alive()
    time.sleep(0.05)
    assert pc.mics == ["cable"] * 3
    second.close()
    threads[1].join(2)
    assert pc.mics == ["mine", "mine", "headset"]


@pytest.mark.parametrize("ends, note", [(None, mic.MISSING), ({**CABLE, "loud": True}, mic.LOUD), (CABLE, None)])
async def test_the_phone_is_told_if_it_can_talk(client, auth, pc, ends, note):
    await do_pair(client, auth)
    pc.ends = ends
    ws = await open_ws(client)
    await ws.send_json({"t": "mic"})
    assert await told(ws) == {"t": "mic", "state": "failed" if note else "ready", "note": note}


async def test_sound_from_the_phone_is_played(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    more, sound = asyncio.Event(), bytes(range(256)) * 10  # four pieces

    async def upload():
        yield sound[:1000]
        yield sound[1000:]
        await more.wait()
    sending = asyncio.create_task(client.post("/mic", data=upload(), headers=origin(client)))
    assert await told(ws) == {"t": "mic", "state": "live", "note": None}
    await until(lambda: len(pc.heard) == 4)
    assert b"".join(piece for piece, _ in pc.heard) == sound and pc.heard[0][1] == ["cable"] * 3
    more.set()
    assert (await sending).status == 200
    assert pc.mics == ["mine", "mine", "headset"]


async def test_microphone_goes_off_when_the_phone_vanishes(client, auth, pc, monkeypatch):
    monkeypatch.setattr(server, "MIC_SILENCE", 0.2)
    await do_pair(client, auth)

    async def upload():
        yield bytes(PIECE * 3)
        await asyncio.sleep(30)
    sending = asyncio.create_task(client.post("/mic", data=upload(), headers=origin(client)))
    await until(lambda: pc.mics == ["cable"] * 3)
    await until(lambda: pc.mics == ["mine", "mine", "headset"])
    sending.cancel()


async def test_failure_is_explained(client, auth, pc, monkeypatch):
    def broken(*a):
        raise RuntimeError("no such device")
    monkeypatch.setattr(pc, "play_voice", broken, raising=False)
    await do_pair(client, auth)
    ws = await open_ws(client)
    await client.post("/mic", data=bytes(PIECE * 3), headers=origin(client))
    assert (await told(ws))["state"] == "failed"
    assert pc.mics == ["mine", "mine", "headset"]


async def test_strangers_can_not_talk(client, auth):
    assert (await client.post("/mic", data=b"x", headers=origin(client))).status == 401
    await do_pair(client, auth)
    assert (await client.post("/mic", data=b"x", headers={"Origin": "http://evil.example"})).status == 403


async def test_download_page_opens_on_the_pc(client, auth, pc):
    await do_pair(client, auth)
    ws = await open_ws(client)
    await ws.send_json({"t": "mic", "get": True})
    await until(lambda: ("launch", server.CABLE_PAGE) in pc.calls)
