"""Sample-rate and channel conversion. Pure numpy, no temporary files."""

from __future__ import annotations

import wave
from functools import lru_cache
from math import gcd
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16_000  # what every model in this project expects
DISCORD_RATE = 48_000


def discord_pcm_to_mono(pcm: bytes) -> np.ndarray:
    """48 kHz 16-bit stereo bytes (Discord's decoded Opus) -> 48 kHz mono float32 in [-1, 1]."""
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    return samples.reshape(-1, 2).mean(axis=1)


@lru_cache(maxsize=8)
def _lowpass(up: int, down: int) -> np.ndarray:
    """Windowed-sinc anti-aliasing filter for a polyphase up/down resampler."""
    widest = max(up, down)
    half = 32 * widest
    n = np.arange(-half, half + 1)
    cutoff = 0.95 / widest
    taps = cutoff * np.sinc(cutoff * n) * np.kaiser(len(n), 8.0)
    return (taps / taps.sum() * up).astype(np.float32)


def resample(audio: np.ndarray, source_rate: int, target_rate: int = SAMPLE_RATE) -> np.ndarray:
    if source_rate == target_rate or len(audio) == 0:
        return audio.astype(np.float32, copy=False)
    divisor = gcd(source_rate, target_rate)
    up, down = target_rate // divisor, source_rate // divisor
    taps = _lowpass(up, down)
    stuffed = np.zeros(len(audio) * up, dtype=np.float32)
    stuffed[::up] = audio
    # FFT convolution: a direct one is slow for minutes of audio.
    size = len(stuffed) + len(taps) - 1
    n_fft = 1 << (size - 1).bit_length()
    filtered = np.fft.irfft(np.fft.rfft(stuffed, n_fft) * np.fft.rfft(taps, n_fft), n_fft)
    delay = (len(taps) - 1) // 2
    return filtered[delay : delay + len(stuffed)][::down].astype(np.float32)


def load_wav(path: str | Path) -> np.ndarray:
    """Read a 16-bit PCM WAV file as 16 kHz mono (used by `voice-origin file`)."""
    with wave.open(str(path), "rb") as handle:
        if handle.getsampwidth() != 2:
            raise ValueError("only 16-bit PCM WAV files are supported")
        rate, channels = handle.getframerate(), handle.getnchannels()
        raw = handle.readframes(handle.getnframes())
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    return resample(samples.reshape(-1, channels).mean(axis=1), rate)
