"""Fjärrstyr: control this Windows PC from a phone over Tailscale.

Listens on this machine and on its Tailscale address only, never on the local
network or the internet.
"""
import argparse
import asyncio
import hmac
import ipaddress
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from aiohttp import WSMsgType, web

import discord
import video
from auth import Auth
from files import Files
from mic import Mic, Pieces
from share import Shares, candidate_for, without_candidates
from sound import Sound, clock
from update import RESTART, Updater, installed
from voice import ASK, Phrases, Voice

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
COOKIE = "fjarrstyr"
TAILNET = ipaddress.ip_network("100.64.0.0/10")
QUALITY = {  # max width, video bits per second, frames per second; the same for JPEG: width, quality, frames
    "low": ((1024, 1_200_000, 20), (960, 40, 5)),
    "mid": ((1280, 3_500_000, 30), (1366, 55, 10)),
    "high": ((1792, 8_000_000, 30), (1920, 75, 15)),
}
CALL = {  # the same for the video call
    "low": (1024, 1_500_000, 30),
    "mid": (1280, 4_000_000, 60),
    "high": (1920, 10_000_000, 60),
}
MAX_IN_FLIGHT = 2  # JPEG pictures sent but not yet shown, keeps the delay short on slow networks
MAX_DELAY = 0.25  # the same for video: pause when a frame has been on its way this long
MIN_RATE = 0.25  # share of the video bit rate to go down to on a slow network
SETTLE_FRAMES = 5  # video frames after the last change, for a sharp still picture
MAX_TEXT = 5000
MIC_SILENCE = 5  # seconds without anything from the phone's microphone until we give up
CABLE_PAGE = "https://vb-audio.com/Cable/"
APPS_AGE = 600  # seconds to remember which programs the PC has
STICK_SPEED = 0.8  # screen widths per second with the joystick at its edge
STICK_SCROLL = 2400  # wheel units per second, one notch is 120
STICK_SILENCE = 0.6  # stop when the phone has been quiet this long (it repeats while held)
GAME_KEYS = {"w", "a", "s", "d", "e", "space", "shift", "ctrl", "esc", "q", "r", "f", "1", "2", "3", "4"}
DEFAULT_CONFIG = {
    "port": 8765,
    "program": [
        {"namn": "Webbläsare", "oppna": "https://www.google.com"},
        {"namn": "Utforskaren", "oppna": "explorer.exe"},
        {"namn": "Spotify", "oppna": "spotify:"},
        {"namn": "YouTube", "oppna": "https://www.youtube.com"},
        {"namn": "Anteckningar", "oppna": "notepad.exe"},
    ],
}

AUTH = web.AppKey("auth", Auth)
PC = web.AppKey("pc", object)
CONFIG = web.AppKey("config", dict)
HOSTS = web.AppKey("hosts", set)
SESSIONS = web.AppKey("sessions", set)
SOUND = web.AppKey("sound", Sound)
JOBS = web.AppKey("jobs", set)
UPDATER = web.AppKey("updater", Updater)
VOICE = web.AppKey("voice", Voice)
APPS = web.AppKey("apps", dict)
SHARES = web.AppKey("shares", Shares)
MIC = web.AppKey("mic", Mic)
TAILSCALE_IP = web.AppKey("tailscale_ip", list)


def load_config(path):
    if not path.exists():
        path.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**DEFAULT_CONFIG, **json.loads(path.read_text(encoding="utf-8-sig"))}


# ---------- requests ----------

def hostname(request):
    return request.host.rsplit(":", 1)[0].lower()


def same_origin(request):
    return request.headers.get("Origin") in (f"http://{request.host}", f"https://{request.host}")


def paired(request):
    return request.app[AUTH].check(request.cookies.get(COOKIE))


@web.middleware
async def guard(request, handler):
    # Refusing unknown host names stops other web pages from reaching us via DNS tricks.
    if hostname(request) not in request.app[HOSTS]:
        raise web.HTTPForbidden(text="Okänd adress")
    return await handler(request)


async def add_headers(request, response):
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; img-src 'self' blob: data:; "
        f"connect-src 'self' ws://{request.host} wss://{request.host}; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-cache"


async def index(request):
    return web.FileResponse(WEB / "index.html")


async def me(request):
    if not paired(request):
        raise web.HTTPUnauthorized()
    return web.json_response({"program": [p["namn"] for p in request.app[CONFIG]["program"]],
                              "version": request.app[UPDATER].current})


def for_paired(handler, change=False):
    async def checked(request):
        if change and not same_origin(request):
            raise web.HTTPForbidden()
        if not paired(request):
            raise web.HTTPUnauthorized()
        return await handler(request)
    return checked


async def android_app(request):
    return web.FileResponse(HERE / "Fjarrstyr.apk", headers={
        "Content-Type": "application/vnd.android.package-archive",
        "Content-Disposition": "attachment; filename=Fjarrstyr.apk"})


async def pair(request):
    if not same_origin(request):
        raise web.HTTPForbidden()
    try:
        code = (await request.json())["code"]
    except (ValueError, KeyError, TypeError):
        raise web.HTTPBadRequest()
    auth = request.app[AUTH]
    token = auth.pair(code)
    if token is None:
        return web.json_response({"wait": auth.wait_seconds()}, status=403)
    response = web.json_response({"ok": True})
    https = request.headers["Origin"].startswith("https:")
    response.set_cookie(COOKIE, token, max_age=365 * 86400, httponly=True, samesite="Strict", secure=https)
    return response


def check_socket(request):
    if not same_origin(request):
        raise web.HTTPForbidden()
    if not paired(request):
        raise web.HTTPUnauthorized()


async def sound(request):
    """Sound has its own connection, so that it doesn't wait behind the pictures."""
    check_socket(request)
    # Small buffers: on a slow network, old sound should be dropped and not pile up.
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=1024, compress=False, writer_limit=4096)
    await ws.prepare(request)
    if request.transport:
        request.transport.set_write_buffer_limits(high=8192)
    loop, queue = asyncio.get_running_loop(), asyncio.Queue(10)

    def put(message):
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(message)

    def listener(message):
        try:
            loop.call_soon_threadsafe(put, message)
        except RuntimeError:
            pass  # the program is closing

    async def send():
        check = time.monotonic() + 5
        while True:
            message = await queue.get()
            if message is None:
                await ws.send_json({"t": "error", "text": "Datorn kunde inte skicka ljudet. Orsaken står i fönstret på datorn."})
                await ws.close()
                return
            if time.monotonic() > check:
                check = time.monotonic() + 5
                if not paired(request):
                    await ws.close(code=4401)
                    return
            await ws.send_bytes(message)

    source = request.app[SOUND]
    source.listen(listener)
    sender = asyncio.create_task(send())
    try:
        async for msg in ws:
            # The phone asks what our clock shows, to play the sound in time with the picture.
            if msg.type == WSMsgType.TEXT:
                await ws.send_json({"t": "clock", "asked": number(msg.data, 0, 1e15), "clock": clock()})
    except (ValueError, ConnectionError):
        pass
    finally:
        source.leave(listener)
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)
    return ws


async def mic(request):
    """The phone's microphone: one long upload of 16-bit mono sound, see mic.py."""
    app, loop, pieces = request.app, asyncio.get_running_loop(), Pieces()

    def started(note):
        loop.call_soon_threadsafe(tell_all, app, {"t": "mic", "state": "live", "note": note})

    async def receive():
        check = time.monotonic() + 5
        while not pieces.closed and (data := await asyncio.wait_for(request.content.readany(), MIC_SILENCE)):
            pieces.put(data)
            if time.monotonic() > check:
                check = time.monotonic() + 5
                if not paired(request):
                    break

    # A thread of its own: it lasts as long as someone talks.
    thread = ThreadPoolExecutor(1)
    playing = loop.run_in_executor(thread, app[MIC].talk, pieces, started)
    receiving = asyncio.create_task(receive())
    try:
        await asyncio.wait([playing, receiving], return_when=asyncio.FIRST_COMPLETED)
    finally:
        pieces.close()
        receiving.cancel()
        thread.shutdown(wait=False)
    results = await asyncio.gather(playing, receiving, return_exceptions=True)
    if isinstance(results[0], Exception):
        print("Kunde inte spela upp mobilens mikrofon:", repr(results[0]), flush=True)
        tell_all(app, {"t": "mic", "state": "failed",
                       "note": "Mobilens mikrofon gick inte att koppla på. Orsaken står i fönstret på datorn."})
    return web.json_response({})


def addresses(request):
    """(the phone's, ours) as they reach each other."""
    phone, ours = (request.transport.get_extra_info(k)[0] for k in ("peername", "sockname"))
    forwarded = request.headers.get("X-Forwarded-For", "").strip()
    if ipaddress.ip_address(phone).is_loopback and forwarded and request.app[TAILSCALE_IP]:
        # Through `tailscale serve`, which passes everything on from this PC.
        try:
            if ipaddress.ip_address(forwarded) in TAILNET:
                return forwarded, request.app[TAILSCALE_IP][0]
        except ValueError:
            pass
    return phone, ours


async def share(request):
    """For the browser on this PC that shares the screen, see share.py."""
    shares = request.app[SHARES]
    host = next((h for h in shares.hosts.values() if h.ws is None and not h.opened.is_set()
                 and hmac.compare_digest(h.key.encode(), request.query.get("key", "").encode())), None)
    if not host or not same_origin(request) or not ipaddress.ip_address(request.remote).is_loopback:
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 * 1024, compress=False)
    await ws.prepare(request)
    await host.talk(ws)
    return ws


async def websocket(request):
    check_socket(request)
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=64 * 1024, compress=False)
    await ws.prepare(request)
    session = Session(request.app, ws, request.cookies.get(COOKIE), addresses(request))
    await session.run()
    return ws


# ---------- one connected phone ----------

def number(value, low, high):
    value = float(value)
    if math.isnan(value):
        raise ValueError("not a number")
    return min(max(value, low), high)


class Session:
    def __init__(self, app, ws, token, addresses):
        self.app, self.ws, self.token, self.addresses = app, ws, token, addresses
        self.pc = app[PC]
        self.monitors = []
        self.index = 0
        self.quality = "mid"
        self.viewing = True
        self.sent = deque()  # when the frames that are on their way were sent
        self.video = False
        self.rate = 1.0
        self.force = True
        self.delays = []
        self.held = set()
        self.cur = None
        self.stick = (0.0, 0.0, 0.0)
        self.stick_time = 0.0
        self.stick_game = False
        self.driver = None
        self.keys = set()
        self.keys_time = 0.0
        self.key_guard = None
        self.last_error = None
        self.saying = None
        self.wake = asyncio.Event()
        self.wants_call = False
        self.call = None  # (host, number) in the video call
        self.live = False  # the phone shows the video call, so it needs no pictures

    def share_params(self):
        width, rate, fps = CALL[self.quality]
        return {"width": width, "rate": rate, "fps": fps}

    def start_call(self):
        self.end_call()
        if self.wants_call and self.monitors:
            index = min(self.index, len(self.monitors) - 1)
            self.call = self.app[SHARES].join(self, index, self.monitors)

    def end_call(self):
        call, self.call = self.call, None
        if call:
            call[0].leave(call[1])
        if self.live:
            self.live = False
            self.sent.clear()
            self.refresh()

    def share_ended(self):
        """Called when the browser on the PC is gone."""
        self.call = None
        self.end_call()
        asyncio.create_task(self.tell_call_ended())

    async def tell_call_ended(self):
        try:
            await self.ws.send_json({"t": "call_ended"})
        except ConnectionError:
            pass

    async def run(self):
        sessions = self.app[SESSIONS]
        sessions.add(self)
        self.pc.keep_awake(display=True)
        self.pc.wake_display()
        stream = asyncio.create_task(self.stream())
        try:
            await self.ws.send_json(self.app[UPDATER].state())
            async for msg in self.ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    await self.handle(json.loads(msg.data))
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as e:
                    print("Ignorerade ett felaktigt kommando:", type(e).__name__)
                except OSError:
                    await self.ws.send_json({"t": "error", "text": "Det gick inte att öppna programmet."})
        except ConnectionError:
            pass
        finally:
            # This task may itself be cancelled when the phone vanishes, so everything
            # that must happen is done before the first await.
            for name in self.held:  # never leave a mouse button pressed
                self.pc.button(name, False)
            self.hold_keys(set())
            self.end_call()
            sessions.discard(self)
            if not sessions:
                self.pc.keep_awake(display=False)
            tasks = [t for t in (stream, self.driver, self.key_guard) if t]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def monitor(self):
        if not self.monitors:
            raise ValueError("no screen yet")
        return self.monitors[min(self.index, len(self.monitors) - 1)]

    def go(self, m):
        """Move to the point in the message, if it has one."""
        if "x" in m:
            self.move(m)

    def move(self, m):
        mon = self.monitor()
        x, y = (number(m[k], 0, 1) for k in ("x", "y"))
        self.pc.move(mon["left"] + int(x * (mon["width"] - 1)), mon["top"] + int(y * (mon["height"] - 1)))

    async def handle(self, m):
        t = m["t"]
        if t == "ack":
            if self.sent:
                self.delays.append(time.monotonic() - self.sent.popleft())
            self.wake.set()
        elif t == "video":
            self.video = bool(m["on"]) and video.av is not None
            self.sent.clear()  # after a failure, the phone never answers the last frames
            self.refresh()
        elif t == "move":
            self.move(m)
        elif t == "click":
            self.go(m)
            self.pc.click("right" if m.get("button") == "right" else "left")
        elif t in ("down", "up"):
            name = "right" if m.get("button") == "right" else "left"
            self.go(m)
            if t == "down":
                self.held.add(name)
                self.pc.button(name, True)
            elif name in self.held:
                self.held.discard(name)
                self.pc.button(name, False)
        elif t == "scroll":
            self.go(m)
            self.pc.scroll(*(int(number(m.get(k, 0), -2400, 2400)) for k in ("dx", "dy")))
        elif t == "stick":
            self.stick = tuple(number(m.get(k, 0), -1, 1) for k in ("x", "y", "scroll"))
            self.stick_game = bool(m.get("game"))
            self.stick_time = time.monotonic()
            if any(self.stick) and (self.driver is None or self.driver.done()):
                self.driver = asyncio.create_task(self.drive())
        elif t == "keys":
            keys = {str(k) for k in m["down"]}
            if not keys <= GAME_KEYS:
                raise ValueError("unknown key")
            self.keys_time = time.monotonic()
            self.hold_keys(keys)
            if keys and (self.key_guard is None or self.key_guard.done()):
                self.key_guard = asyncio.create_task(self.guard_keys())
        elif t == "text":
            self.pc.type_text(str(m["text"])[:MAX_TEXT])
        elif t == "key":
            self.pc.press(str(m["key"]), [str(x) for x in m.get("mods", [])])
        elif t == "launch":
            i = int(m["i"])
            program = self.app[CONFIG]["program"]
            if not 0 <= i < len(program):
                raise ValueError("no such program")
            await asyncio.to_thread(self.pc.launch, program[i]["oppna"])
        elif t == "lock":
            self.pc.lock()
        elif t == "quality":
            if m["value"] not in QUALITY:
                raise ValueError("no such quality")
            self.quality = m["value"]
            if self.call:
                self.call[0].tell(self.call[1], {"t": "params", **self.share_params()})
            self.refresh()
        elif t == "monitor":
            self.index = max(0, int(m["i"]))
            self.refresh()
            self.start_call()
            if self.monitors:  # bring the mouse along
                mon, (x, y) = self.monitor(), self.pc.cursor()
                if not (0 <= x - mon["left"] < mon["width"] and 0 <= y - mon["top"] < mon["height"]):
                    self.move({"x": 0.5, "y": 0.5})
        elif t == "update":
            updater = self.app[UPDATER]
            self.job(updater.install() if m["install"] else updater.look(True))
        elif t == "mic":  # the phone asks before it turns its microphone on
            if m.get("get"):
                await asyncio.to_thread(self.pc.launch, CABLE_PAGE)
            else:
                self.job(self.check_mic())
        elif t == "listen":  # the phone listens now, so the names will soon be needed
            self.job(self.apps())
        elif t == "say":
            if self.saying and not self.saying.done():
                await self.said("Vänta lite, det förra kommandot är inte klart.", ok=False)
            else:
                self.saying = self.job(self.say([str(x)[:300] for x in m["texts"][:5]], m.get("sure") is True))
        elif t == "phrases":
            phrases, note = self.app[VOICE].phrases, None
            if "save" in m:
                note = phrases.save(m["save"]["say"], str(m["save"]["do"]).split("\n"))
            elif "remove" in m:
                phrases.remove(m["remove"])
            await self.ws.send_json({"t": t, "all": phrases.all, "note": note, "saved": "save" in m and not note})
        elif t == "call":
            self.wants_call = bool(m["on"])
            self.start_call()
        elif t == "live":  # the phone shows the video call now, or no longer
            self.live = bool(m["on"]) and self.call is not None
            self.sent.clear()
            self.refresh()
        elif t == "answer":
            if self.call:
                self.call[0].tell(self.call[1], {"t": t, "sdp": without_candidates(str(m["sdp"]))})
        elif t == "candidate":
            line = candidate_for(str(m["line"]), self.addresses[0])
            if self.call and line:
                self.call[0].tell(self.call[1], {"t": t, "line": line, "mid": str(m["mid"])})
        elif t == "view":
            self.viewing = bool(m["on"])
            self.sent.clear()
            self.refresh()
        else:
            raise ValueError("unknown command")

    def job(self, work):
        self.app[JOBS].add(job := asyncio.create_task(work))
        job.add_done_callback(self.app[JOBS].discard)
        return job

    async def check_mic(self):
        try:
            problem = await asyncio.get_running_loop().run_in_executor(self.app[MIC].checker, self.app[MIC].problem)
        except (OSError, RuntimeError) as e:
            print("Kan inte läsa av ljudenheterna:", repr(e), flush=True)
            problem = "Datorn kunde inte läsa av sina ljudenheter. Orsaken står i fönstret på datorn."
        try:
            await self.ws.send_json({"t": "mic", "state": "failed" if problem else "ready", "note": problem})
        except ConnectionError:
            pass

    # ---------- voice commands ----------

    async def apps(self):
        known = self.app[APPS]
        async with known.setdefault("turn", asyncio.Lock()):
            if time.monotonic() - known.get("at", -APPS_AGE) >= APPS_AGE:
                known["all"] = await asyncio.to_thread(self.pc.apps) or {}
                known["at"] = time.monotonic()
        return known["all"]

    async def said(self, note, **more):
        try:
            await self.ws.send_json({"t": "said", "note": note, **more})
        except ConnectionError:
            pass

    async def say(self, texts, sure):
        try:
            if self.pc.is_locked():
                return await self.said("Datorn är låst, så det går inte.", ok=False)
            note, steps = self.app[VOICE].understand(texts, await self.apps(), self.pc.folders() or {})
            if not steps:
                return await self.said(note, ok=False)
            power = next((s["how"] for s in steps if s["t"] == "power"), None)
            if power and not sure:
                return await self.said(ASK[power], ask=texts)
            slow = any(s["t"] == "call" for s in steps)
            await self.said(note + "…" * slow, ok=True, busy=slow)
            for n, step in enumerate(steps):
                if n and steps[n - 1]["t"] in ("open", "web", "call"):
                    await asyncio.sleep(1)  # time for the window to open
                await self.do(step)
            if slow:
                await self.said(note + ". Klart.", ok=True)
        except discord.Problem as e:
            await self.said(str(e), ok=False)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print("Röstkommandot gick inte:", repr(e))
            await self.said("Det gick inte. Orsaken står i fönstret på datorn.", ok=False)

    async def do(self, step):
        t = step["t"]
        if t == "key":
            for _ in range(step["times"]):
                self.pc.press(step["key"], step["mods"])
        elif t in ("open", "web"):
            await asyncio.to_thread(self.pc.launch, step["url" if t == "web" else "target"])
        elif t == "call":
            await asyncio.to_thread(discord.call, self.pc, step["name"])
        elif t == "power":
            await asyncio.to_thread(self.pc.power, step["how"])
        elif t == "swap":
            await self.said("Byter skärm" if len(self.monitors) > 1 else "Datorn har bara en skärm.", ok=len(self.monitors) > 1, swap=len(self.monitors) > 1)
        else:
            await self.handle(step)

    def refresh(self):
        self.force = True
        self.wake.set()

    def hold_keys(self, keys):
        """Hold exactly these keys."""
        for key in sorted(self.keys - keys):
            self.pc.game_key(key, False)
        for key in sorted(keys - self.keys):
            self.pc.game_key(key, True)
        self.keys = keys

    async def guard_keys(self):
        """Let go if the phone goes quiet, so that a game character does not run on."""
        while self.keys:
            await asyncio.sleep(0.1)
            if time.monotonic() - self.keys_time > STICK_SILENCE:
                self.hold_keys(set())

    async def drive(self):
        """Moves the mouse while the joystick is held. Runs here rather than in the phone,
        so that the movement is even also on a slow connection."""
        fx = fy = wheel = 0.0
        last = time.monotonic()
        try:
            while any(self.stick) and time.monotonic() - self.stick_time < STICK_SILENCE:
                await asyncio.sleep(1 / 60)
                now = time.monotonic()
                dt, last = min(now - last, 0.05), now
                x, y, scroll = self.stick
                if x or y:
                    mon = self.monitor()
                    # Squared, for precise small movements and fast large ones.
                    step = min(1.0, math.hypot(x, y)) * STICK_SPEED * mon["width"] * dt
                    fx, fy = fx + x * step, fy + y * step
                    dx, dy = int(fx), int(fy)
                    fx, fy = fx - dx, fy - dy
                    if self.stick_game:
                        if dx or dy:
                            self.pc.move_by(dx, dy)
                    else:
                        cx, cy = self.pc.cursor()
                        self.pc.move(min(max(cx + dx, mon["left"]), mon["left"] + mon["width"] - 1),
                                     min(max(cy + dy, mon["top"]), mon["top"] + mon["height"] - 1))
                    await self.send_cursor(mon)
                wheel += scroll * abs(scroll) * STICK_SCROLL * dt
                if abs(wheel) >= 40:
                    self.pc.scroll(0, int(wheel))
                    wheel -= int(wheel)
        except (ConnectionError, ValueError):
            pass

    async def send_cursor(self, mon):
        x, y = self.pc.cursor()
        cur = {"t": "cursor", "x": round((x - mon["left"]) / mon["width"], 4),
               "y": round((y - mon["top"]) / mon["height"], 4)}
        if cur != self.cur:
            self.cur = cur
            await self.ws.send_json(cur)

    def congested(self):
        if not self.video:
            return len(self.sent) >= MAX_IN_FLIGHT
        return bool(self.sent) and time.monotonic() - self.sent[0] > MAX_DELAY

    async def stream(self):
        # Windows screen capture must stay on one thread, so each session has its own.
        # Compression has another, so that the next picture is taken meanwhile.
        camera, packer = ThreadPoolExecutor(1), ThreadPoolExecutor(1)
        loop = asyncio.get_running_loop()
        screen = await loop.run_in_executor(camera, self.pc.Screen)

        async def take(at):
            await asyncio.sleep(max(0, at - time.monotonic()))
            return await loop.run_in_executor(camera, self.capture, screen)

        upcoming = state = encoder = last = None
        settle, calm = 0, 0
        due = time.monotonic()  # when to take the next picture
        next_check = time.monotonic() + 5
        window, blocked, frames, size = time.monotonic(), 0.0, 0, 0
        try:
            while not self.ws.closed:
                started = time.monotonic()
                if started >= next_check:
                    next_check = started + 5
                    if not self.app[AUTH].check(self.token):  # phone was forgotten on the PC
                        await self.ws.close(code=4401)
                        return
                if started - window >= 2:
                    # Lower the bit rate when the network can't keep up, raise it again when calm.
                    share = blocked / (started - window)
                    calm = calm + 1 if share == 0 else 0
                    if share > 0.3:
                        self.rate = max(MIN_RATE, self.rate * 0.7)
                    elif calm >= 4 and self.rate < 1:
                        self.rate, calm = min(1.0, self.rate * 1.3), 0
                    delay = sum(self.delays) / len(self.delays) if self.delays else 0
                    if not self.live:
                        await self.ws.send_json({
                            "t": "stats", "fps": round(frames / (started - window)), "video": self.video,
                            "mbit": round(size * 8 / (started - window) / 1e6, 1), "delay": round(delay * 1000),
                            "why": self.app[SHARES].problem})
                    window, blocked, frames, size = started, 0.0, 0, 0
                    self.delays.clear()
                if not self.viewing or self.congested():
                    self.wake.clear()
                    try:
                        await asyncio.wait_for(self.wake.wait(), 1)
                    except asyncio.TimeoutError:
                        pass
                    if self.viewing:
                        blocked += time.monotonic() - started
                    if upcoming:  # too old by now
                        await upcoming
                        upcoming = None
                    continue

                width, rate, fps = QUALITY[self.quality][0 if self.video or self.live else 1]
                force, self.force = self.force, False
                if force and upcoming:
                    await upcoming
                    upcoming = None
                problem, monitors, index, shot = await (upcoming or take(0))
                upcoming = None
                first, self.monitors = not self.monitors, monitors
                if first and monitors and not self.call:
                    self.start_call()
                new_state = {"t": "state", "problem": problem, "monitors": len(monitors), "monitor": index}
                if new_state != state:
                    state = new_state
                    await self.ws.send_json(state)
                if problem:
                    self.force = True
                    await asyncio.sleep(1)
                    continue
                due = max(due + 1 / fps, time.monotonic())
                upcoming = asyncio.create_task(take(due))
                await self.send_cursor(monitors[index])
                if self.live or shot is None:
                    encoder = last = None
                    continue
                if force or shot != last:
                    last, settle = shot, SETTLE_FRAMES if self.video else 1
                if not settle:
                    continue
                settle -= 1
                if self.video:
                    key = (*shot[:2], width, int(rate * self.rate), fps)
                    if encoder is None or encoder.key != key:
                        encoder = await loop.run_in_executor(packer, video.Encoder, *key)
                    data = await loop.run_in_executor(packer, encoder.encode, shot[2])
                else:
                    encoder = None
                    data = await loop.run_in_executor(packer, video.jpeg, shot[2], *shot[:2], width, rate)
                self.sent.append(time.monotonic())
                frames, size = frames + 1, size + len(data)
                await self.ws.send_bytes(data)
        except ConnectionError:
            pass
        except Exception as e:
            print("Skärmvisningen stannade:", repr(e), flush=True)
            await self.ws.close()
        finally:
            if upcoming:
                upcoming.cancel()
            camera.submit(screen.close)
            camera.shutdown(wait=False)
            packer.shutdown(wait=False)

    def capture(self, screen):
        """(problem, monitors, monitor index, picture or None)"""
        if self.pc.is_locked():
            return "locked", self.monitors, self.index, None
        try:
            monitors = screen.monitors()
            index = min(self.index, len(monitors) - 1)
            shot = None if self.live else screen.shot(monitors[index])
            self.last_error = None
            return None, monitors, index, shot
        except Exception as e:
            # Happens briefly when screens change; keep trying, but say so if it is new.
            if repr(e) != self.last_error:
                self.last_error = repr(e)
                print("Kan inte läsa av skärmen:", self.last_error, flush=True)
            screen.close()
            return "capture", self.monitors, self.index, None


# ---------- start ----------

def tell_all(app, message):
    async def tell(session):
        try:
            await session.ws.send_json(message)
        except ConnectionError:
            pass
    for session in app[SESSIONS]:
        app[JOBS].add(job := asyncio.create_task(tell(session)))
        job.add_done_callback(app[JOBS].discard)


def make_app(auth, pc, config, hosts=(), data=None):
    app = web.Application(middlewares=[guard], client_max_size=4096)
    app[AUTH], app[PC], app[CONFIG] = auth, pc, config
    app[HOSTS] = {"127.0.0.1", "localhost", *hosts}
    app[SESSIONS] = set()
    app[SOUND] = Sound(pc.record_sound)
    app[SHARES] = Shares(pc, int(config["port"]), data or Path(tempfile.gettempdir()))
    app[TAILSCALE_IP] = []
    app[JOBS] = set()
    app[UPDATER] = Updater(data or Path(tempfile.gettempdir()), lambda state: tell_all(app, state))
    app[VOICE] = Voice(Phrases((data or Path(tempfile.gettempdir())) / "fraser.json"), config["program"])
    app[APPS] = {}
    app[MIC] = Mic(pc, (data or Path(tempfile.gettempdir())) / "mikrofon.json")
    files = Files(pc.folders)
    app.on_response_prepare.append(add_headers)
    app.router.add_get("/", index)
    app.router.add_get("/api/me", me)
    app.router.add_post("/api/pair", pair)
    app.router.add_get("/app", android_app)
    app.router.add_get("/api/files", for_paired(files.list))
    app.router.add_get("/api/file", for_paired(files.get))
    app.router.add_post("/api/upload", for_paired(files.receive, change=True))
    app.router.add_post("/mic", for_paired(mic, change=True))
    app.router.add_get("/ws", websocket)
    app.router.add_get("/sound", sound)
    app.router.add_get("/share", share)
    app.on_shutdown.append(lambda app: app[SHARES].close())
    app.router.add_static("/", WEB)
    return app


def parse_tailscale(status):
    """(address, names) from `tailscale status --json`, or (None, [])."""
    if status.get("BackendState") != "Running":
        return None, []
    me = status.get("Self") or {}
    ip = next((a for a in me.get("TailscaleIPs") or [] if ipaddress.ip_address(a) in TAILNET), None)
    dns = (me.get("DNSName") or "").rstrip(".").lower()
    return ip, [n for n in (dns, dns.split(".")[0]) if n]


def parse_serve(status, port):
    """The https address that Tailscale passes on to us, or None."""
    for host, conf in (status.get("Web") or {}).items():
        target = ((conf.get("Handlers") or {}).get("/") or {}).get("Proxy")
        if host.endswith(":443") and target == f"http://127.0.0.1:{port}":
            return f"https://{host.removesuffix(':443')}"
    return None


def tailscale_exe():
    return shutil.which("tailscale") or os.path.expandvars(r"%ProgramFiles%\Tailscale\tailscale.exe")


def tailscale_json(*args):
    try:
        out = subprocess.run([tailscale_exe(), *args, "--json"], capture_output=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return json.loads(out) or {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def tailscale():
    return parse_tailscale(tailscale_json("status"))


def setup_android(port):
    """Give the app an https address in the tailnet, which Chrome needs to install it."""
    if not tailscale()[0]:
        return "  Tailscale är inte igång på datorn. Starta det, logga in och försök igen."
    print("\n  Om det visas en länk här under: öppna den på datorn, godkänn, och kom tillbaka hit.\n", flush=True)
    try:
        subprocess.run([tailscale_exe(), "serve", "--bg", f"http://127.0.0.1:{port}"])
    except OSError as e:
        return f"  Det gick inte att köra Tailscale: {e}"
    address = parse_serve(tailscale_json("serve", "status"), port)
    if not address:
        return "  Det blev inte klart. Godkänn länken ovanför och kör den här filen igen."
    print(f"\n  Klart. Öppna den här adressen i Chrome i mobilen:   {address}"
          "\n  Välj sedan menyn med tre prickar och  Installera app  (eller Lägg till på startskärmen)."
          "\n  Första gången kan det ta upp till en minut innan sidan visas.\n")
    return None


async def follow_tailscale(app, runner, port):
    """Listen on the Tailscale address, also when Tailscale starts later or changes address."""
    site = current = None
    warned = False
    while True:
        ip, names = await asyncio.to_thread(tailscale)
        if ip and ip != current:
            if site:
                await site.stop()
                site = current = None
            new = web.TCPSite(runner, ip, port)
            try:
                await new.start()
            except OSError:
                pass  # the address is not ready yet; try again below
            else:
                site, current = new, ip
                app[HOSTS].update([ip, *names])
                app[TAILSCALE_IP][:] = [ip]
                secure = parse_serve(await asyncio.to_thread(tailscale_json, "serve", "status"), port)
                print(f"\n  Öppna den här adressen i mobilen:   {secure or f'http://{ip}:{port}'}\n", flush=True)
        elif not ip and not current and not warned:
            warned = True
            print("\n  Tailscale är inte igång på datorn. Installera det från tailscale.com/download,"
                  "\n  logga in, så hittar programmet det av sig självt.\n", flush=True)
        await asyncio.sleep(30 if current else 5)


def show_code(code):
    print(f"  Kod för att koppla en ny mobil:   {code[:4]} {code[4:]}", flush=True)


async def serve(pc, config, devices):
    auth = Auth(devices, show_code)
    app = make_app(auth, pc, config, data=devices.parent)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    port = int(config["port"])
    try:
        await web.TCPSite(runner, "127.0.0.1", port).start()
    except OSError:
        await runner.cleanup()
        sys.exit("  Programmet verkar redan vara igång (porten är upptagen).")
    pc.keep_awake()
    await asyncio.get_running_loop().run_in_executor(app[MIC].checker, app[MIC].restore)  # in case we were stopped while the phone was talking
    print("\n  FJÄRRSTYR är igång. Låt fönstret vara öppet, minimera det gärna.\n")
    show_code(auth.code)
    updater = app[UPDATER]
    jobs = [asyncio.create_task(c) for c in (follow_tailscale(app, runner, port), updater.follow(), updater.restart.wait())]
    try:
        while not jobs[2].done():
            done, _ = await asyncio.wait([j for j in jobs if not j.done()], return_when=asyncio.FIRST_COMPLETED)
            if jobs[0] in done:
                jobs[0].result()
    finally:
        for job in jobs:
            job.cancel()
        await runner.cleanup()
    return RESTART


def try_out():
    """Run by the version before this one, before it lets this one take over."""
    import windows

    async def build():
        with tempfile.TemporaryDirectory() as folder:
            make_app(Auth(Path(folder) / "m.json", lambda code: None), windows, DEFAULT_CONFIG, data=Path(folder))
    asyncio.run(build())
    print("ok", installed()["version"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--glom-alla", action="store_true", help="koppla bort alla mobiler")
    parser.add_argument("--android", action="store_true", help="gör appen installerbar i Android")
    parser.add_argument("--prova", action="store_true", help="kolla att allt går att ladda, och avsluta")
    args = parser.parse_args()
    if args.prova:
        return try_out()
    data = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Fjarrstyr"
    data.mkdir(parents=True, exist_ok=True)
    devices = data / "mobiler.json"
    if args.glom_alla:
        devices.unlink(missing_ok=True)
        print("  Alla mobiler är bortkopplade.")
        return
    try:
        config = load_config(HERE / "config.json")
    except ValueError as e:
        sys.exit(f"  Det är ett fel i config.json: {e}")
    if args.android:
        sys.exit(setup_android(int(config["port"])))
    import windows
    windows.init()
    try:
        sys.exit(asyncio.run(serve(windows, config, devices)))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
