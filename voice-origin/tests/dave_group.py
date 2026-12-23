"""Build a real two-person DAVE (MLS) group, playing the part of Discord's voice server.

This lets the tests push genuinely end-to-end encrypted audio through the receiver.
Wire formats: RFC 9420 (MLS) and https://daveprotocol.com.
"""

from __future__ import annotations

import struct

import davey
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


def vector(data: bytes) -> bytes:
    """MLS variable-length vector: a QUIC-style length prefix, then the data."""
    if len(data) < 64:
        return bytes([len(data)]) + data
    return struct.pack(">H", 0x4000 | len(data)) + data


def make_group(channel_id: int, first_user: int, second_user: int) -> tuple[davey.DaveSession, davey.DaveSession]:
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    external_sender = vector(public) + struct.pack(">H", 1) + vector(b"voice-server")

    version = davey.DAVE_PROTOCOL_VERSION
    first = davey.DaveSession(version, first_user, channel_id)
    second = davey.DaveSession(version, second_user, channel_id)
    first.set_external_sender(external_sender)
    second.set_external_sender(external_sender)
    first.get_serialized_key_package()

    add_proposal = struct.pack(">H", 1) + second.get_serialized_key_package()
    content = (
        vector(struct.pack(">Q", channel_id))  # group id
        + struct.pack(">Q", 0)  # epoch
        + bytes([2]) + struct.pack(">I", 0)  # sender: external, index 0
        + vector(b"")  # authenticated data
        + bytes([2]) + add_proposal  # content type: proposal
    )  # fmt: skip
    wire = struct.pack(">HH", 1, 1)  # MLS 1.0, public message
    signed = vector(b"MLS 1.0 FramedContentTBS") + vector(wire + content)
    message = wire + content + vector(key.sign(signed, ec.ECDSA(hashes.SHA256())))

    result = first.process_proposals(davey.ProposalsOperationType.append, vector(message))
    first.process_commit(result.commit)
    second.process_welcome(result.welcome)
    return first, second
