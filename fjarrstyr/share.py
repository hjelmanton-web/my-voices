"""Shares the screen like a video call (WebRTC), with the help of a browser on this PC.

The browser opens web/share.html in a small window, captures one screen and sends it straight
to the phones. We start it, pass on the messages that connect the two sides, and close it.
Whenever this doesn't work, the phone keeps getting pictures from server.py instead.
"""
import asyncio
import ipaddress
import secrets
import subprocess
import time

LINGER = 20  # seconds to keep sharing after the last phone left, for a quick return
START_LIMIT = 20  # for a browser to open our page
HURRY = 10  # seconds between telling Windows not to slow the browser down; it starts new helpers now and then
SHARE_LIMIT = 8  # for the page to begin sharing; longer means that no screen was picked
PAUSE = 300  # after a failure
SHORT_PAUSE = 20  # the first one when it has worked before, such as when a game changes the screen
THUMB = 32, 18
NAMES = (("Entire screen", "Screen {}"), ("Hela skärmen", "Skärm {}"))  # as the browser calls them


def candidate_for(line, address):
    """One way to reach the other side, with its real address. None for the ways we don't use.

    Browsers hide their address behind a random name that can't be looked up over Tailscale,
    but we know it: it is where the phone's connection to us comes from, or goes to."""
    parts = line.split()
    if len(parts) < 8 or not parts[0].startswith("candidate:") or parts[2].lower() != "udp" or parts[7] != "host":
        return None
    try:
        parts[4] = str(ipaddress.ip_address(address))
        parts[5] = str(int(parts[5]))
    except ValueError:
        return None
    return " ".join(parts)


def without_candidates(sdp):
    return "".join(l for l in sdp.splitlines(keepends=True) if not l.startswith("a=candidate"))


def difference(a, b):
    """How unlike two thumbnails are, 0 to 255."""
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


class Host:
    """One browser that shares one screen."""

    def __init__(self, shares, index):
        self.shares, self.index = shares, index
        self.viewers = {}  # number -> session
        self.key = secrets.token_urlsafe(24)
        self.ws = None
        self.opened, self.ready, self.changed = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.info = None
        self.outbox = asyncio.Queue()
        self.process = None
        self.task = asyncio.create_task(self.run())

    # ----- viewers -----

    def join(self, session):
        number = next(self.shares.numbers)
        self.viewers[number] = session
        self.changed.set()
        if self.ready.is_set():
            self.invite(number)
        return number

    def invite(self, number):
        self.outbox.put_nowait({"t": "join", "id": number, **self.viewers[number].share_params()})

    def leave(self, number):
        if self.viewers.pop(number, None):
            self.outbox.put_nowait({"t": "leave", "id": number})
            self.changed.set()

    def tell(self, number, message):
        self.outbox.put_nowait({**message, "id": number})

    # ----- the browser -----

    async def run(self):
        reason = None
        try:
            for browser, names in self.shares.ways():
                reason = await self.start(browser, names)
                if reason is None:
                    self.shares.good = browser, names
                    break
            else:
                self.shares.failed(reason)
                return
            self.shares.problem, self.shares.failures = None, 0
            for number in list(self.viewers):
                self.invite(number)
            hurry = asyncio.create_task(self.hurry())
            try:
                await self.wait_until_unused()
            finally:
                hurry.cancel()
        except Exception as e:  # never let this stop the rest of the program
            self.shares.failed(repr(e))
        finally:
            self.stop_browser()
            if self.shares.hosts.get(self.index) is self:
                del self.shares.hosts[self.index]
            viewers, self.viewers = self.viewers, {}
            for session in viewers.values():
                session.share_ended()

    async def hurry(self):
        while self.process:
            try:
                await asyncio.to_thread(self.shares.pc.hurry, self.process.pid)
            except (OSError, AttributeError) as e:
                print("Kunde inte prioritera skärmdelningen:", repr(e), flush=True)
                return
            await asyncio.sleep(HURRY)

    async def start(self, browser, names):
        """Returns None when the right screen is shared, or the reason why not."""
        for _ in range(2):  # again if it turned out to be another screen
            number, count = self.shares.number(self.index)
            self.stop_browser()
            self.opened.clear(), self.ready.clear()
            self.info = None
            self.key = secrets.token_urlsafe(24)
            name = names[0] if count == 1 else names[1].format(number)
            try:
                self.process = await asyncio.to_thread(self.open_browser, browser, name)
            except OSError as e:
                return f"{browser}: {e}"
            try:
                await asyncio.wait_for(self.opened.wait(), START_LIMIT)
                await asyncio.wait_for(self.ready.wait(), SHARE_LIMIT)
            except asyncio.TimeoutError:
                what = "ingen skärm valdes" if self.opened.is_set() else "sidan öppnades inte"
                return f"{browser}: {what}"
            if "failed" in self.info:
                return f"{browser}: {self.info['failed']}"
            await asyncio.to_thread(self.shares.pc.tuck_away, "Fjärrstyr delar skärmen")
            best, fits = await asyncio.to_thread(self.compare)
            if fits:
                return None
            if best is None:
                return f"{browser}: bilden stämmer inte med skärmen"
            # The browser counts the screens in another order than we thought.
            order = self.shares.order
            order[self.index], order[best] = order[best], order[self.index]
        return f"{browser}: fel skärm"

    def open_browser(self, browser, name):
        return subprocess.Popen(
            [browser, f"--app=http://127.0.0.1:{self.shares.port}/share.html#{self.key}",
             f"--user-data-dir={self.shares.data / f'delning-{self.index}'}",
             f"--auto-select-desktop-capture-source={name}", "--lang=en-US",
             "--disable-features=GetDisplayMediaRequiresUserActivation,CalculateNativeWinOcclusion,"
             "UseEcoQoSForBackgroundProcess,Translate",
             "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
             "--disable-background-timer-throttling", "--no-first-run", "--no-default-browser-check",
             "--hide-crash-restore-bubble", "--disable-extensions", "--disable-sync",
             "--window-size=420,200", *self.shares.extra],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **(self.shares.pc.quiet_start() or {}))

    def stop_browser(self):
        process, self.process = self.process, None
        if process and process.poll() is None:
            process.terminate()
        ws, self.ws = self.ws, None
        if ws:  # the page also stops by itself when it loses its connection to us
            self.shares.closing = asyncio.create_task(ws.close())

    def compare(self):
        """(index of the screen that looks like what the browser shares, whether it is ours)"""
        screen = self.shares.pc.Screen()
        try:
            for _ in range(3):  # what is on the screen may change between the two pictures
                diffs = [difference(self.info["thumb"], self.shares.thumb(*screen.shot(m))) for m in screen.monitors()]
                ours = diffs[self.index]
                best = min(range(len(diffs)), key=diffs.__getitem__)
                if ours < 12 or (best == self.index and ours < 45):
                    return self.index, True
                time.sleep(0.4)
            return (best, False) if diffs[best] < 12 else (None, ours < 45)
        finally:
            screen.close()

    async def wait_until_unused(self):
        while self.ws is not None:
            self.changed.clear()
            try:
                await asyncio.wait_for(self.changed.wait(), None if self.viewers else LINGER)
            except asyncio.TimeoutError:
                return

    async def talk(self, ws):
        """Runs while the page is connected."""
        self.ws = ws
        self.outbox = asyncio.Queue()
        self.opened.set()

        async def send():
            while True:
                await ws.send_json(await self.outbox.get())
        sender = asyncio.create_task(send())
        try:
            async for msg in ws:
                if self.ws is not ws:
                    break
                try:
                    await self.hear(msg.json())
                except (ValueError, KeyError, TypeError, AttributeError):
                    print("Skärmdelningen skickade något konstigt.", flush=True)
        finally:
            sender.cancel()
            if self.ws is ws:
                self.ws = None
            self.changed.set()

    async def hear(self, m):
        t = m["t"]
        if t in ("ready", "thumb", "failed"):
            self.info = {**(self.info or {}), **m}
            self.ready.set()
            return
        session = self.viewers.get(m["id"])
        if session is None:
            return
        if t == "candidate":
            line = candidate_for(str(m["line"]), session.addresses[0])
            message = line and {"t": t, "line": line, "mid": m["mid"]}
        elif t == "offer":
            message = {"t": t, "sdp": without_candidates(m["sdp"]), "cursor": self.info.get("cursor", True)}
        elif t == "sending":
            message = {"t": t, "fps": m["fps"], "limit": m["limit"], "seen": m.get("seen"), "card": m.get("card")}
        else:
            message = None
        if message:
            try:
                await session.ws.send_json(message)
            except ConnectionError:
                pass


class Shares:
    """All screens that are being shared."""

    def __init__(self, pc, port, data, extra=()):
        self.pc, self.port, self.data, self.extra = pc, port, data, list(extra)
        self.hosts = {}
        self.numbers = iter(range(1, 10 ** 9))
        self.order = []
        self.good = None
        self.paused_until = 0
        self.problem = None  # why the last try failed
        self.failures = 0  # in a row

    def join(self, session, index, monitors):
        """Returns (host, number) or None if screens can't be shared this way now."""
        if time.monotonic() < self.paused_until:
            return None
        if not self.pc.browsers():
            self.problem = "Chrome eller Edge hittades inte"
            return None
        if len(self.order) != len(monitors):
            self.order = list(self.pc.screen_order(monitors) or range(len(monitors)))
        host = self.hosts.get(index)
        if host is None:
            host = self.hosts[index] = Host(self, index)
        return host, host.join(session)

    def number(self, index):
        return self.order[index] + 1, len(self.order)

    def ways(self):
        ways = [(b, n) for n in NAMES for b in self.pc.browsers()]
        return sorted(ways, key=lambda w: w != self.good)

    def failed(self, reason):
        # Wait longer each time, so that browsers don't keep opening behind a game.
        self.failures += 1
        self.paused_until = time.monotonic() + (min(PAUSE, SHORT_PAUSE * 3 ** (self.failures - 1)) if self.good else PAUSE)
        self.problem = str(reason)[:200]
        print("Videosamtalet gick inte att starta, använder vanlig bild i stället:", reason, flush=True)

    @staticmethod
    def thumb(width, height, bgra):
        from PIL import Image
        image = Image.frombytes("RGB", (width, height), bgra, "raw", "BGRX")
        return list(image.resize(THUMB, Image.Resampling.BOX).convert("L").tobytes())

    async def close(self):
        tasks = [h.task for h in self.hosts.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
