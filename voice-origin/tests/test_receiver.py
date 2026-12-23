"""Drives the receiver with packets built exactly as Discord builds them."""

import asyncio
import struct
from types import SimpleNamespace

import discord
import nacl.secret
import numpy as np
import pytest
from dave_group import make_group

from voice_origin.discord_bot import receiver as module
from voice_origin.discord_bot.receiver import ListeningVoiceClient, ParticipantReceiver, decrypt_transport

BOT, ALICE, BOB = 10, 20, 30
KEY = bytes(range(32))


def rtp(payload: bytes, ssrc: int, sequence: int, *, extension: bytes = b"", padding: int = 0) -> bytes:
    first = 0x80 | (0x10 if extension else 0) | (0x20 if padding else 0)
    header = struct.pack(">BBHII", first, 0x78, sequence & 0xFFFF, sequence * 960, ssrc)
    if extension:
        header += struct.pack(">HH", 0xBEDE, len(extension) // 4)
    body = extension + payload
    if padding:
        body += bytes(padding - 1) + bytes([padding])
    nonce = struct.pack(">I", sequence)
    return header + nacl.secret.Aead(KEY).encrypt(body, header, nonce + bytes(20)).ciphertext + nonce


class FakeVoice:
    """The part of ListeningVoiceClient that the receiver uses."""

    mode = module.TRANSPORT_MODE
    secret_key = list(KEY)

    def __init__(self, session, version):
        self.ssrc_to_user = {1: ALICE, 2: BOB}
        self.listeners = []
        self._connection = SimpleNamespace(
            dave_session=session,
            dave_protocol_version=version,
            add_socket_listener=self.listeners.append,
            remove_socket_listener=self.listeners.remove,
        )


@pytest.fixture
def opus_tone():
    if not discord.opus.is_loaded() and not discord.opus._load_default():
        pytest.skip("libopus is not installed")
    encoder = discord.opus.Encoder()
    t = np.arange(960 * 50) / 48000
    mono = (np.sin(2 * np.pi * 300 * t) * 8000).astype("<i2")
    pcm = np.repeat(mono, 2).tobytes()
    size = 960 * 2 * 2
    return [encoder.encode(pcm[i : i + size], 960) for i in range(0, len(pcm), size)]


def listen(voice):
    frames = []
    receiver = ParticipantReceiver(voice, ALICE, lambda frame, now: frames.append(frame))
    receiver.start()
    return receiver, frames


@pytest.mark.parametrize("extension", [b"", b"\x10\xaa\xbb\xcc" * 2])
@pytest.mark.parametrize("padding", [0, 4])
def test_transport_layouts(extension, padding):
    assert decrypt_transport(rtp(b"payload", 1, 5, extension=extension, padding=padding), KEY) == b"payload"


def test_decodes_end_to_end_encrypted_speech(opus_tone):
    bot, alice = make_group(999, BOT, ALICE)
    receiver, frames = listen(voice := FakeVoice(bot, 1))
    for number, opus in enumerate(opus_tone):
        voice.listeners[0](rtp(alice.encrypt_opus(opus), 1, number, extension=b"\x10\xaa\xbb\xcc"))
    audio = np.concatenate(frames)
    assert receiver.stats.frames == 50 and receiver.stats.e2ee_errors == 0
    spectrum = np.abs(np.fft.rfft(audio[9600:]))
    assert np.argmax(spectrum) * 48000 / len(audio[9600:]) == pytest.approx(300, abs=5)


def test_other_speakers_are_never_decrypted(opus_tone, monkeypatch):
    bot, alice = make_group(999, BOT, ALICE)
    _, frames = listen(voice := FakeVoice(bot, 1))
    monkeypatch.setattr(module, "decrypt_transport", lambda *_: pytest.fail("decrypted someone else's audio"))
    voice.listeners[0](rtp(alice.encrypt_opus(opus_tone[0]), 2, 0))  # Bob
    voice.listeners[0](rtp(alice.encrypt_opus(opus_tone[0]), 77, 0))  # a stream nobody has claimed
    assert frames == []


def test_unencrypted_payload_is_refused_until_the_group_is_ready(opus_tone):
    _, frames = listen(voice := FakeVoice(None, 1))
    voice.listeners[0](rtp(opus_tone[0], 1, 0))
    assert frames == []


def test_stage_channel_without_end_to_end_encryption(opus_tone):
    _, frames = listen(voice := FakeVoice(None, 0))
    voice.listeners[0](rtp(opus_tone[0], 1, 0))
    assert len(frames) == 1


def test_loss_reordering_and_reconnect(opus_tone):
    _, frames = listen(voice := FakeVoice(None, 0))
    send = voice.listeners[0]
    send(rtp(opus_tone[0], 1, 65534))
    send(rtp(opus_tone[1], 1, 1))  # wrapped around, two packets lost and concealed
    assert len(frames) == 4
    send(rtp(opus_tone[2], 1, 0))  # too late
    assert len(frames) == 4
    voice.ssrc_to_user[9] = ALICE  # reconnected: new stream with unrelated numbering
    send(rtp(opus_tone[3], 9, 40000))
    assert len(frames) == 5


def test_garbage_and_wrong_key_are_counted_not_raised():
    receiver, frames = listen(voice := FakeVoice(None, 0))
    voice.listeners[0](b"\x80\xc9short")
    voice.listeners[0](bytes(74))
    packet = bytearray(rtp(b"x" * 20, 1, 0))
    packet[20] ^= 1
    voice.listeners[0](bytes(packet))
    assert frames == [] and receiver.stats.transport_errors == 1


def test_stop_detaches():
    receiver, _ = listen(voice := FakeVoice(None, 0))
    receiver.stop()
    assert voice.listeners == []


def test_discord_py_still_has_the_internals_we_rely_on():
    """Fails loudly if an upgrade of discord.py or davey breaks reception."""
    client = discord.Client(intents=discord.Intents.none())
    client._connection.user = SimpleNamespace(id=BOT)
    voice = ListeningVoiceClient(client, SimpleNamespace(guild=SimpleNamespace(id=1), id=2))
    connection = voice._connection
    assert connection.hook == voice._on_voice_event
    assert connection.dave_session is None and connection.dave_protocol_version == 0
    assert callable(connection.add_socket_listener) and callable(connection.remove_socket_listener)

    async def events():
        await voice._on_voice_event(None, {"op": 5, "d": {"user_id": "20", "ssrc": 1, "speaking": 1}})
        await voice._on_voice_event(None, {"op": 12, "d": {"user_id": "30", "audio_ssrc": 2, "video_ssrc": 3}})
        await voice._on_voice_event(None, {"op": 6, "d": 123})
        assert voice.ssrc_to_user == {1: 20, 2: 30}
        await voice._on_voice_event(None, {"op": 13, "d": {"user_id": "20"}})
        assert voice.ssrc_to_user == {2: 30}

    asyncio.run(events())


def test_installed_davey_works_with_discord_py():
    """davey 0.2 needs a call discord.py 2.7.1 does not make; the session would never be ready."""
    bot, _ = make_group(999, BOT, ALICE)
    assert bot.ready
