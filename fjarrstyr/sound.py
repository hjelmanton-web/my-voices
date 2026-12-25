"""Sends what the PC plays to the phones that listen."""
import struct
import threading
import time

try:
    import audioop
except ImportError:  # the program still works without sound
    audioop = None

RATE = 48000
FRAMES = 960  # 20 ms
SILENCE = 2  # loudest sample that counts as silence


def clock():
    """Milliseconds, for telling the phone when a sound was played on the PC."""
    return int(time.monotonic() * 1000) & 0xFFFFFFFF


def pack(number, at, pcm, states):
    """One message: running number, time, decoder state for left and right, then 4-bit ADPCM.

    Each message can be decoded on its own, so dropping one does no lasting harm.
    """
    head, body, after = struct.pack("<II", number & 0xFFFFFFFF, at), b"", []
    for channel, state in enumerate(states):
        mono = audioop.tomono(pcm, 2, 1 - channel, channel)
        data, new = audioop.lin2adpcm(mono, 2, state)
        head += struct.pack("<hBx", *state)
        body += data
        after.append(new)
    return head + body, after


class Sound:
    """Captures on one thread while anyone listens. Listeners are called from that thread
    with bytes, or with None if the sound can't be captured."""

    def __init__(self, record):
        self.record = record  # generator function that yields 20 ms of 16-bit stereo
        self.listeners = set()
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.thread = None

    def listen(self, listener):
        with self.lock:
            self.listeners.add(listener)
            # The thread is kept for good: Windows ties the sound system to it.
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
        self.wake.set()

    def leave(self, listener):
        with self.lock:
            self.listeners.discard(listener)

    def _tell(self, message):
        with self.lock:
            listeners = list(self.listeners)
        for listener in listeners:
            listener(message)

    def _run(self):
        failures = 0
        while True:
            if not self.listeners:
                failures = 0
                self.wake.wait()
                self.wake.clear()
                continue
            started = time.monotonic()
            try:
                self._capture()
            except Exception as e:
                # Also happens when headphones are unplugged, so try a few times.
                failures = 1 if time.monotonic() - started > 3 else failures + 1
                if failures >= 3:
                    print("Kan inte läsa av ljudet:", repr(e), flush=True)
                    self._tell(None)
                    failures = 0
                time.sleep(0.5)

    def _capture(self):
        if audioop is None:
            raise RuntimeError("audioop saknas")
        states, number = [(0, 0), (0, 0)], 0
        chunks = self.record(RATE, FRAMES)
        try:
            for pcm in chunks:
                if not self.listeners:
                    return
                number += 1
                if audioop.max(pcm, 2) > SILENCE:  # send nothing, and use no data, when silent
                    message, states = pack(number, (clock() - 1000 * FRAMES // RATE) & 0xFFFFFFFF, pcm, states)
                    self._tell(message)
        finally:
            chunks.close()
