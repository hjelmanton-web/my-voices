"""Connects audio windows to the analysers and keeps the running estimate.

    frames -> SpeechSegmenter -> queue -> worker thread -> Analyzer -> Estimator

Nothing here writes to disk. A window's samples are overwritten as soon as it is analysed, and
the transcript only lives inside `Analyzer.analyze`.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass

import numpy as np

from .analysis.acoustic import AcousticModels, pick_device
from .analysis.estimator import Estimate, Estimator
from .analysis.lexical import LexicalAnalyzer
from .analysis.pronunciation import PronunciationAnalyzer
from .audio import SAMPLE_RATE, AudioWindow, SpeechSegmenter
from .config import Settings
from .speech import PhonemeRecognizer, Transcriber

log = logging.getLogger(__name__)

MIN_SPEECH_SECONDS = 2.0


class Models:
    """The heavy, stateless part. Loaded once and shared by consecutive sessions."""

    def __init__(self, settings: Settings) -> None:
        device = pick_device(settings.device)
        expected = "en" if settings.focus_country == "GB" else None
        self.transcriber = Transcriber(settings.whisper_model, device, settings.language, expected)
        self.phonemes = PhonemeRecognizer(device) if settings.enable_phonemes else None
        self.acoustic = AcousticModels(device) if settings.enable_accent_models else None
        self.lexical = LexicalAnalyzer()
        self.focus_country = settings.focus_country


class Analyzer:
    """The per-session part: turns windows into an accumulating estimate."""

    def __init__(self, models: Models) -> None:
        self._models = models
        self._pronunciation = PronunciationAnalyzer()
        self._estimator = Estimator(focus=models.focus_country)

    def analyze(self, audio: np.ndarray) -> Estimate:
        models = self._models
        speech = models.transcriber.trim_to_speech(audio)
        seconds = len(speech) / SAMPLE_RATE
        if seconds >= MIN_SPEECH_SECONDS:
            transcript = models.transcriber.transcribe(speech)
            if transcript.words:
                language = transcript.language
                if models.phonemes:
                    phones = models.phonemes.recognize(speech)
                    self._pronunciation.update(transcript.words, phones, language)
                self._estimator.add_window(
                    seconds=seconds,
                    language=language,
                    acoustic=models.acoustic.score(speech, language) if models.acoustic else {},
                    lexical=models.lexical.analyze(transcript.text, language),
                    pronunciation=self._pronunciation.observations(),
                )
        speech.fill(0.0)
        return self._estimator.estimate()


@dataclass
class PipelineStatus:
    phase: str = "loading"  # loading, listening, failed
    error: str = ""
    windows_dropped: int = 0
    last_window_seconds: float = 0.0  # processing time, to spot a machine that cannot keep up


class AnalysisPipeline:
    """One consenting participant's live pipeline."""

    QUEUE_SIZE = 4

    def __init__(self, load_models) -> None:
        """`load_models` is called on the worker thread, because loading takes a while."""
        self._load_models = load_models
        self._queue: queue.Queue[AudioWindow] = queue.Queue(self.QUEUE_SIZE)
        self._stop = threading.Event()
        self._lock = threading.Lock()  # guards the segmenter: frames arrive on another thread
        self._segmenter = SpeechSegmenter(self._enqueue)
        self._worker = threading.Thread(target=self._run, name="voice-analysis", daemon=True)
        self.status = PipelineStatus()
        self.estimate: Estimate | None = None

    def start(self) -> None:
        self._worker.start()

    def push_frame(self, frame: np.ndarray, now: float) -> None:
        with self._lock:
            if not self._stop.is_set():
                self._segmenter.push(frame, now)

    def poll(self, now: float) -> None:
        with self._lock:
            if not self._stop.is_set():
                self._segmenter.poll(now)

    def discard_buffered(self) -> None:
        """Erase audio that has not been analysed yet (used by pause)."""
        with self._lock:
            self._segmenter.reset()
        self._drain()

    def stop(self) -> None:
        """Stop and erase everything. Returns at once; a running model call finishes unseen."""
        self._stop.set()
        self.discard_buffered()
        self.estimate = None

    def _enqueue(self, window: AudioWindow) -> None:
        try:
            self._queue.put_nowait(window)
        except queue.Full:
            # Slower than real time: skip speech rather than build up a backlog of audio.
            window.erase()
            self.status.windows_dropped += 1

    def _drain(self) -> None:
        while True:
            try:
                self._queue.get_nowait().erase()
            except queue.Empty:
                return

    def _run(self) -> None:
        try:
            analyzer = Analyzer(self._load_models())
        except Exception as error:
            log.exception("Could not load the models")
            self.status.phase, self.status.error = "failed", f"Could not load the models: {error}"
            return
        self.status.phase = "listening"
        while not self._stop.is_set():
            try:
                window = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            started = time.monotonic()
            try:
                estimate = analyzer.analyze(window.samples)
                with self._lock:
                    if not self._stop.is_set():
                        self.estimate = estimate
            except Exception:
                log.exception("A window could not be analysed; skipping it")
            finally:
                window.erase()
            self.status.last_window_seconds = time.monotonic() - started
