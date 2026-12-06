"""Thread-safe connection from the client application to server.py."""
from __future__ import annotations

import logging
import socket
import threading

import numpy as np

from . import protocol

log = logging.getLogger(__name__)


class ServerError(Exception):
    """The server rejected a request (the connection is still usable)."""


class ClientConnection:
    def __init__(self):
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._request_lock = threading.Lock()
        self.info: dict = {}

    @property
    def connected(self) -> bool:
        return self._sock is not None

    def connect(self, host: str, port: int, password: str = "", timeout: float = 8.0) -> dict:
        self.close()
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(5.0)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._sock = sock
        try:
            self.info = self.request("hello", version=protocol.VERSION)
            if "challenge" in self.info:
                if not password:
                    raise ServerError("This server needs a password")
                self.info = self.request("auth", response=protocol.auth_response(
                    password, self.info["challenge"]))
        except Exception:
            self.close()
            raise
        return self.info

    def close(self) -> None:
        sock, self._sock = self._sock, None
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def _send(self, data: bytes) -> None:
        sock = self._sock
        if sock is None:
            raise ConnectionError("Not connected to the Seetx server")
        try:
            with self._send_lock:
                sock.sendall(data)
        except OSError as exc:
            self.close()
            raise ConnectionError(f"Server connection lost: {exc}") from exc

    def request(self, command: str, **arguments) -> dict:
        with self._request_lock:
            self._send(protocol.pack_json({"cmd": command, **arguments}))
            sock = self._sock
            try:
                if sock is None:
                    raise ConnectionError("Not connected")
                kind, reply = protocol.read_frame(sock)
                if kind != protocol.TYPE_JSON:
                    raise protocol.ProtocolError("Unexpected reply")
            except (OSError, protocol.ProtocolError) as exc:
                self.close()
                raise ConnectionError(f"Server connection lost: {exc}") from exc
        if not reply.get("ok"):
            raise ServerError(reply.get("error", "Request failed"))
        return reply

    def send_iq(self, tx_id: int, samples: np.ndarray) -> None:
        for start in range(0, len(samples), 200_000):
            self._send(protocol.pack_iq(tx_id, samples[start:start + 200_000]))
