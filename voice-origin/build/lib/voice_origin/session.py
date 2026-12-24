"""Consent and session lifecycle, independent of Discord.

The rule this module enforces: audio is accepted only between an explicit yes from the
participant and the moment they stop, leave, or the time limit passes. Consent is never
remembered between sessions and never given by someone else.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from .pipeline import AnalysisPipeline

log = logging.getLogger(__name__)


class SessionError(RuntimeError):
    """Something the user asked for is not possible now. The message is shown to them."""


@dataclass
class Session:
    user_id: int
    name: str
    expires_at: float
    pipeline: AnalysisPipeline
    paused: bool = False
    ended: bool = False
    receive_stats: Callable[[], object] | None = field(default=None, repr=False)

    def on_frame(self, frame: np.ndarray, now: float) -> None:
        if not self.paused and not self.ended:
            self.pipeline.push_frame(frame, now)


class SessionManager:
    """Holds at most one session. One participant at a time keeps consent unambiguous."""

    def __init__(
        self,
        make_pipeline: Callable[[], AnalysisPipeline],
        max_minutes: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._make_pipeline = make_pipeline
        self._max_seconds = max_minutes * 60
        self._clock = clock
        self.current: Session | None = None

    def begin(self, *, consenting_user_id: int, participant_id: int, name: str) -> Session:
        """Start listening. Only the participant's own yes counts."""
        if consenting_user_id != participant_id:
            raise SessionError("Only the participant can agree to being analysed.")
        if self.current:
            raise SessionError(f"A session with {self.current.name} is already running.")
        pipeline = self._make_pipeline()
        self.current = Session(participant_id, name, self._clock() + self._max_seconds, pipeline)
        pipeline.start()
        return self.current

    def pause(self, user_id: int) -> None:
        session = self._own(user_id)
        session.paused = True
        session.pipeline.discard_buffered()

    def resume(self, user_id: int) -> None:
        self._own(user_id).paused = False

    def end(self) -> Session | None:
        """Stop listening and erase the audio buffer, tallies and estimate."""
        session, self.current = self.current, None
        if session:
            session.ended = True
            session.pipeline.stop()
        return session

    def tick(self) -> bool:
        """Call about once a second. Returns True if the session has just expired."""
        session = self.current
        if session is None:
            return False
        now = self._clock()
        if now >= session.expires_at:
            self.end()
            return True
        session.pipeline.poll(now)
        return False

    def _own(self, user_id: int) -> Session:
        if self.current is None:
            raise SessionError("No session is running.")
        if self.current.user_id != user_id:
            raise SessionError("Only the participant can do that.")
        return self.current

    def snapshot(self) -> dict:
        """Everything the dashboard shows, as plain JSON types."""
        session = self.current
        if session is None:
            return {"phase": "idle"}
        pipeline, status = session.pipeline, session.pipeline.status
        estimate = pipeline.estimate
        stats = session.receive_stats() if session.receive_stats else None
        return {
            "phase": "paused" if session.paused and status.phase != "failed" else status.phase,
            "participant": session.name,
            "error": status.error,
            "minutes_left": max(0, round((session.expires_at - self._clock()) / 60)),
            "windows_dropped": status.windows_dropped,
            "audio_frames": getattr(stats, "frames", None),
            "undecryptable_frames": getattr(stats, "e2ee_errors", None),
            "estimate": estimate.to_dict() if estimate else None,
        }
