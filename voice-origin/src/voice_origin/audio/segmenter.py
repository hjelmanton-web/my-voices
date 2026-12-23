"""Cut one person's live audio into windows long enough to say something about an accent.

Accent classifiers are unreliable below about three seconds, and people in a call
often say "yeah" and stop. So short utterances are joined until there is enough
speech, instead of being analysed one by one.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from .convert import DISCORD_RATE, resample


@dataclass
class AudioWindow:
    """16 kHz mono speech, held in memory only."""

    samples: np.ndarray

    @property
    def seconds(self) -> float:
        return len(self.samples) / 16_000

    def erase(self) -> None:
        """Overwrite the samples so they do not linger in memory until garbage collection."""
        self.samples.fill(0.0)
        self.samples = np.zeros(0, dtype=np.float32)


class SpeechSegmenter:
    """Feed it decoded frames; it calls `emit` with a window when one is ready.

    A window closes at a pause once it holds `target_seconds` of speech, at
    `max_seconds` regardless, or after `idle_seconds` without any audio.
    """

    def __init__(
        self,
        emit: Callable[[AudioWindow], None],
        *,
        target_seconds: float = 6.0,
        max_seconds: float = 12.0,
        min_seconds: float = 3.0,
        pause_seconds: float = 0.35,
        idle_seconds: float = 5.0,
        silence_rms: float = 0.004,
        rate: int = DISCORD_RATE,
    ) -> None:
        self._emit = emit
        self._target = target_seconds
        self._max = max_seconds
        self._min = min_seconds
        self._pause = pause_seconds
        self._idle = idle_seconds
        self._silence_rms = silence_rms
        self._rate = rate
        self._frames: list[np.ndarray] = []
        self._speech = 0.0  # seconds of non-silent audio in the window
        self._total = 0.0  # seconds in the window, pauses included
        self._quiet = 0.0  # length of the current pause
        self._last_audio = 0.0

    def push(self, frame: np.ndarray, now: float) -> None:
        if len(frame) == 0:
            return
        # Discord stops sending packets between utterances, so a gap in arrival is a pause too.
        if self._frames and now - self._last_audio >= self._pause:
            self._on_pause()
        self._last_audio = now

        duration = len(frame) / self._rate
        if float(np.sqrt(np.mean(frame * frame))) < self._silence_rms:
            self._quiet += duration
            if self._quiet >= self._pause:
                self._on_pause()
                return  # long silence carries no information; do not store it
            if not self._frames:
                return
        else:
            self._quiet = 0.0
            self._speech += duration
        self._frames.append(np.array(frame, dtype=np.float32))
        self._total += duration
        if self._total >= self._max:
            self._close()

    def poll(self, now: float) -> None:
        """Call regularly: flushes a window when the speaker has gone quiet."""
        if self._frames and now - self._last_audio >= self._idle and self._speech >= self._min:
            self._close()

    def reset(self) -> None:
        """Erase everything that has been buffered."""
        for frame in self._frames:
            frame.fill(0.0)
        self._frames.clear()
        self._speech = self._total = self._quiet = 0.0

    def _on_pause(self) -> None:
        if self._speech >= self._target:
            self._close()

    def _close(self) -> None:
        enough = self._speech >= self._min
        samples = resample(np.concatenate(self._frames), self._rate) if enough else None
        self.reset()
        if samples is not None:
            self._emit(AudioWindow(samples))
