"""Seetx control protocol (client.py <-> server.py).

Frame: 4s magic 'STX1' | u8 type | u32 length (little endian) | payload.
JSON payloads carry commands/replies; IQ payloads are u32 tx_id + complex64 samples.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import socket
import struct

import numpy as np

MAGIC = b"STX1"
HEADER = struct.Struct("<4sBI")
TYPE_JSON = 1
TYPE_IQ = 2
MAX_PAYLOAD = 4 * 1024 * 1024
VERSION = 2
PRE_AUTH_PAYLOAD = 1024  # nothing larger is read from an unauthenticated peer


class ProtocolError(Exception):
    pass


def recv_exact(sock: socket.socket, n: int) -> bytes:
    data = bytearray(n)
    view = memoryview(data)
    while view:
        got = sock.recv_into(view)
        if not got:
            raise ConnectionError("Connection closed")
        view = view[got:]
    return bytes(data)


def auth_response(password: str, nonce: str) -> str:
    """Challenge-response proof, so the password itself never crosses the network."""
    return hmac.new(password.encode(), nonce.encode(), hashlib.sha256).hexdigest()


def pack(frame_type: int, payload: bytes) -> bytes:
    if len(payload) > MAX_PAYLOAD:
        raise ProtocolError("Payload too large")
    return HEADER.pack(MAGIC, frame_type, len(payload)) + payload


def pack_json(message: dict) -> bytes:
    return pack(TYPE_JSON, json.dumps(message, allow_nan=False).encode())


def pack_iq(tx_id: int, samples: np.ndarray) -> bytes:
    return pack(TYPE_IQ, struct.pack("<I", tx_id) + samples.astype("<c8").tobytes())


def read_frame(sock: socket.socket, max_payload: int = MAX_PAYLOAD):
    """Return (TYPE_JSON, dict) or (TYPE_IQ, (tx_id, samples))."""
    magic, frame_type, length = HEADER.unpack(recv_exact(sock, HEADER.size))
    if magic != MAGIC or length > max_payload:
        raise ProtocolError("Bad frame header")
    payload = recv_exact(sock, length)
    if frame_type == TYPE_JSON:
        try:
            message = json.loads(payload)
        except (ValueError, RecursionError) as exc:
            raise ProtocolError("Invalid JSON") from exc
        if not isinstance(message, dict):
            raise ProtocolError("JSON frame must be an object")
        return frame_type, message
    if frame_type == TYPE_IQ:
        if length < 4 or (length - 4) % 8:
            raise ProtocolError("Bad IQ frame length")
        tx_id = struct.unpack_from("<I", payload)[0]
        return frame_type, (tx_id, np.frombuffer(payload, dtype="<c8", offset=4))
    raise ProtocolError("Unknown frame type")
