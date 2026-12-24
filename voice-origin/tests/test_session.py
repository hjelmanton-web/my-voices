import asyncio
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from aiohttp.test_utils import TestClient, TestServer

from voice_origin import pipeline as pipeline_module
from voice_origin.config import ConfigError, load_settings
from voice_origin.dashboard.server import create_app
from voice_origin.pipeline import AnalysisPipeline
from voice_origin.session import SessionError, SessionManager


class FakePipeline:
    def __init__(self):
        self.frames, self.log, self.estimate = 0, [], None
        self.status = SimpleNamespace(phase="listening", error="", windows_dropped=0)

    def start(self): self.log.append("start")
    def stop(self): self.log.append("stop")
    def discard_buffered(self): self.log.append("discard")
    def push_frame(self, frame, now): self.frames += 1
    def poll(self, now): pass


@pytest.fixture
def clock():
    return SimpleNamespace(now=0.0)


@pytest.fixture
def manager(clock):
    return SessionManager(FakePipeline, 10, clock=lambda: clock.now)


def begin(manager, by=1, participant=1):
    return manager.begin(consenting_user_id=by, participant_id=participant, name="Alice")


def test_nobody_can_consent_for_someone_else(manager):
    with pytest.raises(SessionError, match="Only the participant"):
        begin(manager, by=2, participant=1)
    assert manager.current is None


def test_one_session_at_a_time(manager):
    begin(manager)
    with pytest.raises(SessionError, match="already running"):
        begin(manager, 2, 2)


def test_audio_is_only_accepted_while_consented_and_not_paused(manager):
    session = begin(manager)
    session.on_frame(np.zeros(1), 0)
    manager.pause(1)
    session.on_frame(np.zeros(1), 0)
    manager.resume(1)
    session.on_frame(np.zeros(1), 0)
    manager.end()
    session.on_frame(np.zeros(1), 0)
    assert session.pipeline.frames == 2
    assert session.pipeline.log == ["start", "discard", "stop"]
    assert manager.snapshot() == {"phase": "idle"}


def test_only_the_participant_can_pause_or_resume(manager):
    begin(manager)
    for action in (manager.pause, manager.resume):
        with pytest.raises(SessionError, match="Only the participant"):
            action(2)


def test_session_expires(manager, clock):
    begin(manager)
    clock.now = 599
    assert manager.tick() is False
    clock.now = 600
    assert manager.tick() is True and manager.current is None


class StubAnalyzer:
    """Stands in for the models; can be held in the middle of a window."""

    seen: list = []
    hold = threading.Event()
    busy = threading.Event()

    def __init__(self, _models):
        pass

    def analyze(self, audio):
        StubAnalyzer.seen.append(audio)
        StubAnalyzer.busy.set()
        StubAnalyzer.hold.wait(5)
        return "estimate"


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(pipeline_module, "Analyzer", StubAnalyzer)
    StubAnalyzer.seen = []
    StubAnalyzer.hold.clear()
    StubAnalyzer.busy.clear()
    p = AnalysisPipeline(lambda: None)
    p.start()
    yield p
    StubAnalyzer.hold.set()
    p.stop()
    p._worker.join(5)


def speak(pipeline, seconds):
    frame = np.full(960, 0.2, dtype=np.float32)
    for i in range(int(seconds * 50)):
        pipeline.push_frame(frame, i / 50)


def wait_for(condition):
    for _ in range(200):
        if condition():
            return
        time.sleep(0.02)
    pytest.fail("timed out")


def test_audio_is_erased_after_analysis(live):
    StubAnalyzer.hold.set()
    speak(live, 12.5)
    wait_for(lambda: live.estimate == "estimate" and live.status.last_window_seconds)
    assert not StubAnalyzer.seen[0].any()


def test_stop_during_analysis_leaves_no_result(live):
    speak(live, 12.5)
    assert StubAnalyzer.busy.wait(5)
    live.stop()
    StubAnalyzer.hold.set()
    live._worker.join(5)
    assert live.estimate is None and not StubAnalyzer.seen[0].any()


def test_slow_machine_skips_instead_of_hoarding(live):
    speak(live, 12.5)
    assert StubAnalyzer.busy.wait(5)
    speak(live, 12.1 * 7)
    assert live._queue.qsize() == live.QUEUE_SIZE and live.status.windows_dropped >= 2


def test_model_failure_is_reported():
    def broken():
        raise RuntimeError("no disk space")

    p = AnalysisPipeline(broken)
    p.start()
    p._worker.join(5)
    assert p.status.phase == "failed" and "no disk space" in p.status.error


def test_dashboard_serves_state_and_blocks_dns_rebinding():
    async def scenario():
        app = create_app(lambda: {"phase": "idle"}, "127.0.0.1")
        async with TestClient(TestServer(app)) as client:
            assert await (await client.get("/api/state")).json() == {"phase": "idle"}
            page = await client.get("/")
            assert "Voice Origin" in await page.text() and "script-src 'self'" in page.headers["Content-Security-Policy"]
            evil = await client.get("/api/state", headers={"Host": "evil.example:8765"})
            assert evil.status == 403

    asyncio.run(scenario())


def test_settings(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# comment\nDISCORD_TOKEN='abc'\nSPEECH_LANGUAGE=SV\nDASHBOARD_PORT=9000\n")
    s = load_settings(env, {"DASHBOARD_PORT": "9001", "LANGUAGE": "en_GB:en"})
    assert (s.discord_token, s.language, s.dashboard_port, s.guild_id) == ("abc", "sv", 9001, None)
    assert s.focus_country == "GB" and load_settings(env, {"FOCUS_COUNTRY": "none"}).focus_country is None
    for bad in (
        {"DASHBOARD_PORT": "x"},
        {"FOCUS_COUNTRY": "FR"},
        {"DEVICE": "tpu"},
        {"SPEECH_LANGUAGE": "english please"},
        {"ENABLE_PHONEMES": "maybe"},
        {"MAX_SESSION_MINUTES": "0"},
    ):
        with pytest.raises(ConfigError):
            load_settings(tmp_path / "none", bad)
