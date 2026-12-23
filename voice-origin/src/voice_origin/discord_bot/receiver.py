"""Receive the voice of exactly one consenting person from a Discord voice channel.

Why this is hand-written: discord.py can only *send* voice, and since March 2026 Discord
end-to-end encrypts calls (the DAVE protocol). discord.py already joins the encryption group
(via `davey`); this module adds the receiving half on top of that connection.

Privacy property: the sender of each packet is checked first. Packets from anyone except the
consenting participant are dropped *before decryption*, so nobody else's speech ever exists in
this process in readable form.

It relies on discord.py internals (`_connection`, the voice websocket hook), which is why
pyproject.toml pins an exact discord.py version. If you upgrade discord.py, run the tests.
"""

from __future__ import annotations

import logging
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import davey
import discord
import nacl.secret
import numpy as np
from discord.voice_state import VoiceConnectionState

from ..audio import discord_pcm_to_mono

log = logging.getLogger(__name__)

TRANSPORT_MODE = "aead_xchacha20_poly1305_rtpsize"  # the only mode Discord still requires
OPUS_PAYLOAD_TYPE = 120
OPUS_SILENCE = b"\xf8\xff\xfe"
MAX_CONCEALED_FRAMES = 5  # hide at most 100 ms of packet loss

# Voice websocket opcodes that say which RTP stream (SSRC) belongs to which user.
OP_SPEAKING, OP_VIDEO, OP_CLIENT_DISCONNECT = 5, 12, 13


@dataclass
class ReceiveStats:
    frames: int = 0
    transport_errors: int = 0
    e2ee_errors: int = 0
    decode_errors: int = 0


class ListeningVoiceClient(discord.VoiceClient):
    """A VoiceClient that also knows which audio stream belongs to whom."""

    def __init__(self, client: discord.Client, channel: discord.abc.Connectable) -> None:
        self.ssrc_to_user: dict[int, int] = {}
        super().__init__(client, channel)

    def create_connection_state(self) -> VoiceConnectionState:
        return VoiceConnectionState(self, hook=self._on_voice_event)

    async def _on_voice_event(self, _websocket: Any, message: dict[str, Any]) -> None:
        opcode, data = message.get("op"), message.get("d")
        if not isinstance(data, dict) or "user_id" not in data:
            return
        user_id = int(data["user_id"])
        if opcode in (OP_SPEAKING, OP_VIDEO):
            ssrc = data.get("ssrc") if opcode == OP_SPEAKING else data.get("audio_ssrc")
            if ssrc:
                self.ssrc_to_user[int(ssrc)] = user_id
        elif opcode == OP_CLIENT_DISCONNECT:
            self.ssrc_to_user = {s: u for s, u in self.ssrc_to_user.items() if u != user_id}


class ParticipantReceiver:
    """Decrypts and decodes one participant's packets and passes on 48 kHz mono frames."""

    def __init__(
        self,
        voice: ListeningVoiceClient,
        user_id: int,
        on_frame: Callable[[np.ndarray, float], None],
    ) -> None:
        self._voice = voice
        self._user_id = user_id
        self._on_frame = on_frame
        self._decoder: discord.opus.Decoder | None = None
        self._last_sequence: int | None = None
        self._ssrc: int | None = None
        self.stats = ReceiveStats()

    def start(self) -> None:
        if self._voice.mode != TRANSPORT_MODE:
            raise RuntimeError(f"unsupported voice encryption mode: {self._voice.mode}")
        self._decoder = discord.opus.Decoder()  # raises OpusNotLoaded if libopus is missing
        self._voice._connection.add_socket_listener(self._on_packet)

    def stop(self) -> None:
        self._voice._connection.remove_socket_listener(self._on_packet)

    # Runs on discord.py's socket-reader thread, so it must stay quick.
    def _on_packet(self, packet: bytes) -> None:
        if len(packet) < 16 or packet[0] >> 6 != 2 or packet[1] & 0x7F != OPUS_PAYLOAD_TYPE:
            return  # not an RTP audio packet
        sequence, _timestamp, ssrc = struct.unpack_from(">HII", packet, 2)
        if self._voice.ssrc_to_user.get(ssrc) != self._user_id:
            return  # someone else, or not identified yet: never decrypt it

        try:
            payload = decrypt_transport(packet, bytes(self._voice.secret_key))
        except Exception:
            self.stats.transport_errors += 1
            return
        if payload == OPUS_SILENCE:
            return
        try:
            opus = self._decrypt_end_to_end(payload)
        except Exception as error:  # davey raises plain exceptions, e.g. during a key change
            self.stats.e2ee_errors += 1
            log.debug("Could not decrypt a frame end to end: %s", error)
            return
        if opus is None or opus == OPUS_SILENCE:
            return

        if ssrc != self._ssrc:  # new stream after a reconnect: its numbering starts afresh
            self._ssrc, self._last_sequence = ssrc, None
        now = time.monotonic()
        try:
            for frame in self._decode(opus, sequence):
                self.stats.frames += 1
                self._on_frame(discord_pcm_to_mono(frame), now)
        except discord.opus.OpusError:
            self.stats.decode_errors += 1

    def _decrypt_end_to_end(self, payload: bytes) -> bytes | None:
        connection = self._voice._connection
        session = connection.dave_session
        if session is not None and session.ready:
            return session.decrypt(self._user_id, davey.MediaType.audio, payload)
        # Version 0 means the call is not end-to-end encrypted (stage channels, for example).
        return payload if connection.dave_protocol_version == 0 else None

    def _decode(self, opus: bytes, sequence: int) -> list[bytes]:
        assert self._decoder is not None
        lost = 0
        if self._last_sequence is not None:
            step = (sequence - self._last_sequence) & 0xFFFF
            if step == 0 or step > 0x8000:
                return []  # duplicate, or arrived too late to be useful
            lost = step - 1
        self._last_sequence = sequence
        frames = []
        if 0 < lost <= MAX_CONCEALED_FRAMES:
            frames = [self._decoder.decode(None) for _ in range(lost)]
        frames.append(self._decoder.decode(opus))
        return frames


def decrypt_transport(packet: bytes, key: bytes) -> bytes:
    """Undo Discord's transport encryption and return the bare RTP payload.

    Layout: 12-byte RTP header, 4 bytes per CSRC, 4-byte extension header | ciphertext | 4-byte
    nonce. The part before the bar is authenticated but not encrypted; the *contents* of the
    header extension are inside the ciphertext.
    """
    has_padding, has_extension = packet[0] & 0x20, packet[0] & 0x10
    header_size = 12 + 4 * (packet[0] & 0x0F)
    extension_size = 0
    if has_extension:
        extension_size = 4 * struct.unpack_from(">H", packet, header_size + 2)[0]
        header_size += 4
    nonce = packet[-4:] + bytes(20)
    plain = nacl.secret.Aead(key).decrypt(packet[header_size:-4], packet[:header_size], nonce)
    plain = plain[extension_size:]
    if has_padding and plain:
        plain = plain[: -plain[-1]]
    return plain
