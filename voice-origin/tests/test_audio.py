import wave

import numpy as np
import pytest

from voice_origin.audio import SpeechSegmenter, discord_pcm_to_mono, load_wav, resample

RATE = 48_000
FRAME = 960


def tone(seconds, rate=RATE, hz=440, volume=0.2):
    return (volume * np.sin(2 * np.pi * hz * np.arange(int(seconds * rate)) / rate)).astype(np.float32)


def feed(segmenter, audio, start=0.0):
    now = start
    for i in range(0, len(audio), FRAME):
        segmenter.push(audio[i : i + FRAME], now)
        now += FRAME / RATE
    return now


@pytest.mark.parametrize("source", [48000, 44100, 32000, 8000])
def test_resample_keeps_pitch_level_and_length(source):
    out = resample(tone(1, source, 440), source)
    assert abs(len(out) - 16000) <= 1
    assert np.argmax(np.abs(np.fft.rfft(out))) == pytest.approx(440, abs=2)
    assert np.sqrt(np.mean(out[1000:-1000] ** 2)) == pytest.approx(0.2 / np.sqrt(2), rel=0.02)


def test_resample_removes_frequencies_that_would_alias():
    assert np.abs(resample(tone(1, 48000, 11000), 48000)[500:-500]).max() < 0.002


def test_stereo_is_averaged():
    pcm = np.array([16384, 0, -16384, 0], dtype="<i2").tobytes()
    assert discord_pcm_to_mono(pcm).tolist() == [0.25, -0.25]


def test_window_closes_at_a_pause_after_enough_speech():
    windows = []
    s = SpeechSegmenter(windows.append)
    now = feed(s, tone(7))
    assert windows == []
    feed(s, tone(0.5), start=now + 1)  # one second without packets
    assert len(windows) == 1 and windows[0].seconds == pytest.approx(7, abs=0.05)


def test_short_utterances_are_joined():
    windows, now = [], 0.0
    s = SpeechSegmenter(windows.append)
    for _ in range(4):
        now = feed(s, tone(2.1), now) + 1.5
    assert len(windows) == 1 and windows[0].seconds == pytest.approx(6.3, abs=0.05)


def test_long_monologue_is_cut():
    windows = []
    feed(SpeechSegmenter(windows.append), tone(30))
    assert [round(w.seconds) for w in windows] == [12, 12]


def test_silence_is_not_kept_and_idle_flushes():
    windows = []
    s = SpeechSegmenter(windows.append)
    now = feed(s, np.zeros(RATE * 20, dtype=np.float32))
    s.poll(now + 10)
    assert windows == []
    now = feed(s, tone(4), now)
    s.poll(now + 1)
    assert windows == []
    s.poll(now + 6)
    assert len(windows) == 1


def test_too_little_speech_is_never_emitted():
    windows = []
    s = SpeechSegmenter(windows.append)
    now = feed(s, tone(1))
    s.poll(now + 60)
    assert windows == []


def test_erase_overwrites_the_samples():
    windows = []
    feed(SpeechSegmenter(windows.append), tone(12.1))
    samples = windows[0].samples
    windows[0].erase()
    assert not samples.any() and windows[0].seconds == 0


def test_load_wav(tmp_path):
    path = tmp_path / "x.wav"
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2), f.setsampwidth(2), f.setframerate(44100)
        f.writeframes(np.repeat((tone(1, 44100) * 32767).astype("<i2"), 2).tobytes())
    assert len(load_wav(path)) == pytest.approx(16000, abs=1)


def test_doubtful_language_falls_back_to_the_expected_one():
    from types import SimpleNamespace

    from voice_origin.speech.transcriber import Transcriber

    def heard_as(language, probability):
        def transcribe(audio, language=None, **_):
            detected = SimpleNamespace(language=language or found[0], language_probability=1 if language else found[1])
            return iter(()), detected

        found = (language, probability)
        transcriber = Transcriber.__new__(Transcriber)
        transcriber._model = SimpleNamespace(transcribe=transcribe)
        transcriber._language, transcriber._expected = None, "en"
        return transcriber.transcribe(np.zeros(16000)).language

    assert heard_as("cy", 0.55) == "en"  # Scottish English, as Whisper really heard it
    assert heard_as("cy", 0.97) == "cy"
