"""Lets the phone be the PC's microphone, for example in a Discord call.

The phone sends 16-bit mono sound. We play it into a virtual cable (VB-CABLE, installed by the
user), and the cable's other end is a microphone in Windows. While the phone talks, that is made
the default microphone. Afterwards the old one is put back, also if we were stopped in between.
"""
import json
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

RATE = 16000
PIECE = RATE // 50 * 2  # bytes in 20 ms
READY = 3  # pieces to collect before playing, so that an uneven network isn't heard
MOST = 12  # pieces; when more are waiting we are too far behind
MISSING = ("För att prata genom mobilen behöver datorn gratisprogrammet VB-CABLE. "
           "Så gör du står under Mer, Prata genom mobilen.")
LOUD = ("Datorns ljud går till VB-CABLE i stället för till högtalarna, så du skulle höra dig själv. "
        "Välj dina vanliga högtalare i Windows ljudinställningar och försök igen.")
MANUAL = "Datorn kunde inte byta mikrofon själv. Välj CABLE Output som mikrofon i Discord."


class Pieces:
    """Takes sound from the network on one side and gives it out in even pieces on the other."""

    def __init__(self):
        self.waiting, self.rest = deque(), b""
        self.filling, self.closed = True, False
        self.change = threading.Condition()

    def put(self, data):
        with self.change:
            data = self.rest + data
            whole = len(data) // PIECE * PIECE
            self.rest = data[whole:]
            self.waiting.extend(data[i:i + PIECE] for i in range(0, whole, PIECE))
            if len(self.waiting) > MOST:
                while len(self.waiting) > READY:
                    self.waiting.popleft()
            self.change.notify()

    def close(self):
        with self.change:
            self.closed = True
            self.change.notify()

    def next(self):
        """Waits for the next piece. None when there will be no more."""
        with self.change:
            if not self.waiting:
                self.filling = True
            while not self.closed and len(self.waiting) < (READY if self.filling else 1):
                self.change.wait()
            self.filling = False
            return None if self.closed else self.waiting.popleft()


class Mic:
    def __init__(self, pc, file):
        self.pc, self.file = pc, file  # the file remembers the microphone to go back to
        self.turn = threading.Lock()  # one phone at a time
        self.current = None
        # Windows sound calls change a thread for good, so they don't borrow one that opens programs.
        self.checker = ThreadPoolExecutor(1)

    def problem(self):
        """Why the phone can't be the microphone now, or None."""
        cable = self.pc.cable()
        return MISSING if not cable else LOUD if cable["loud"] else None

    def talk(self, pieces, started):
        """Runs on its own thread until the pieces are closed. Raises OSError or RuntimeError."""
        before, self.current = self.current, pieces
        if before:
            before.close()
        with self.turn:
            if pieces.closed:
                return
            cable = self.pc.cable()
            if not cable or cable["loud"]:
                raise RuntimeError(self.problem() or MISSING)
            switched = self.switch(cable["mic"])
            try:
                self.pc.play_voice(cable["speaker"], RATE, pieces.next, lambda: started(None if switched else MANUAL))
            finally:
                self.restore(cable["mic"])

    def switch(self, mic):
        try:
            now = self.pc.default_mics()
            if any(m != mic for m in now) and not self.file.exists():
                self.file.write_text(json.dumps(now), encoding="utf-8")
            self.pc.set_default_mics([mic] * 3)
            return True
        except OSError as e:
            print("Kunde inte byta mikrofon:", repr(e), flush=True)
            return False

    def restore(self, mic=None):
        """Put the old microphone back, unless the user has chosen another one meanwhile."""
        if not self.file.exists():
            return
        try:
            old = json.loads(self.file.read_text(encoding="utf-8"))
            if mic is None:
                cable = self.pc.cable()
                mic = cable and cable["mic"]
            now = self.pc.default_mics()
            self.pc.set_default_mics([o if n == mic else None for o, n in zip(old, now)])
        except (OSError, ValueError, RuntimeError) as e:
            print("Kunde inte ställa tillbaka mikrofonen:", repr(e), flush=True)
        self.file.unlink(missing_ok=True)
