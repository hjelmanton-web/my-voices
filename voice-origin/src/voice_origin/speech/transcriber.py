"""Local speech-to-text with word timings, using faster-whisper."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger(__name__)

SURE = 0.9  # language probability above which a language other than the expected one is believed


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class Transcript:
    language: str
    language_probability: float
    words: list[Word] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


class Transcriber:
    def __init__(
        self, model: str, device: str, language: str | None = None, expected: str | None = None
    ) -> None:
        """`language` forces a language. `expected` is only assumed when the detection is in doubt."""
        from faster_whisper import WhisperModel

        log.info("Loading speech recognition model %r", model)
        compute_type = "float16" if device == "cuda" else "int8"
        self._model = WhisperModel(model, device=device, compute_type=compute_type)
        self._language = language
        self._expected = expected

    @staticmethod
    def trim_to_speech(audio: np.ndarray) -> np.ndarray:
        """Cut out non-speech (typing, breathing, music) with the Silero voice detector."""
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        options = VadOptions(min_silence_duration_ms=500, speech_pad_ms=150)
        spans = get_speech_timestamps(audio, options)
        if not spans:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate([audio[s["start"] : s["end"]] for s in spans])

    def transcribe(self, audio: np.ndarray) -> Transcript:
        segments, info = self._run(audio, self._language)
        # Whisper readily takes Scottish English for Welsh. Nothing has been decoded yet at this
        # point (segments is a generator), so starting again costs little.
        if self._expected and info.language != self._expected and info.language_probability < SURE:
            segments, info = self._run(audio, self._expected)
        words = [
            Word(w.word.strip(), w.start, w.end)
            for segment in segments
            # Whisper invents text for noise. These are its own signs that it is guessing.
            if segment.avg_logprob > -1.0 and segment.compression_ratio < 2.4
            for w in segment.words or []
            if w.word.strip()
        ]
        return Transcript(info.language, info.language_probability, words)

    def _run(self, audio: np.ndarray, language: str | None):
        return self._model.transcribe(
            audio,
            language=language,
            beam_size=5,
            word_timestamps=True,
            # Each window stands alone; carrying text over invites repetition loops.
            condition_on_previous_text=False,
        )
