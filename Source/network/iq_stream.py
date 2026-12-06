"""Server side of the SDR++ Server protocol, as used by SDR++'s built-in "SDR++ Server" source.

Implemented from SDR++'s core/src/server_protocol.h, core/src/server.cpp and
source_modules/sdrpp_server_source. All integers are little endian.

Packet: u32 type | u32 size (including this 8-byte header) | payload
Command payload: u32 cmd | arguments
Baseband payload: u16 compression(0) | u16 sample type | f32 scaler | interleaved I/Q
"""
from __future__ import annotations

import logging
import queue
import socket
import struct
import threading
import time

import numpy as np

from core.signal_mixer import Listener

from .protocol import recv_exact

log = logging.getLogger(__name__)

HEADER = struct.Struct("<II")
# Packet types
COMMAND, COMMAND_ACK, BASEBAND, BASEBAND_COMPRESSED, VFO, FFT, ERROR = range(7)
# Commands
GET_UI, UI_ACTION, START, STOP, SET_FREQUENCY, GET_SAMPLERATE, SET_SAMPLE_TYPE, SET_COMPRESSION = range(8)
SET_SAMPLERATE, DISCONNECT = 0x80, 0x81
# Sample types
PCM_I8, PCM_I16, PCM_F32 = range(3)
ERR_INVALID_PACKET, ERR_INVALID_COMMAND, ERR_INVALID_ARGUMENT = 1, 2, 3

MAX_CLIENT_PACKET = 64 * 1024
DEFAULT_MAX_LISTENERS = 8
STALL_BLOCKS = 500  # about 10 s of continuously dropped IQ: the receiver is gone
# SDR++ sends SET_FREQUENCY *before* registering the waiter for its ACK. An instant ACK
# can be missed and stalls its UI for 10 s, so the ACK is held back briefly.
TUNE_ACK_DELAY = 0.02


def packet(packet_type: int, payload: bytes) -> bytes:
    return HEADER.pack(packet_type, HEADER.size + len(payload)) + payload


def command_packet(cmd: int, args: bytes = b"", ack: bool = False) -> bytes:
    return packet(COMMAND_ACK if ack else COMMAND, struct.pack("<I", cmd) + args)


def ui_text(lines) -> bytes:
    """SmGui draw list containing plain text lines, shown in SDR++'s source menu."""
    out = bytearray()
    for line in lines:
        data = line.encode("ascii", "replace")
        out += bytes((0, 0x8E, 0))  # draw step: DRAW_STEP_TEXT, no forced sync
        out += bytes((4,)) + struct.pack("<H", len(data)) + data  # string element
    return bytes(out)


def encode_baseband(samples: np.ndarray, sample_type: int) -> bytes:
    floats = np.ascontiguousarray(samples, dtype=np.complex64).view(np.float32)
    if sample_type == PCM_F32:
        scaler, body = 0.0, floats.astype("<f4").tobytes()
    else:
        peak = float(np.max(np.abs(floats))) if len(floats) else 0.0
        scaler = peak if peak > 0 else 1.0
        full, dtype = (127.0, np.int8) if sample_type == PCM_I8 else (32767.0, "<i2")
        # SDR++ decodes as value * scaler / 128 (or / 32768).
        body = np.round(floats * (full / scaler)).astype(dtype).tobytes()
        scaler *= (128.0 / 127.0) if sample_type == PCM_I8 else (32768.0 / 32767.0)
    return packet(BASEBAND, struct.pack("<HHf", 0, sample_type, scaler) + body)


class SDRPPSession:
    """One connected SDR++ with its own tuning, sample type and send queue."""

    def __init__(self, server: "SDRPPStream", conn: socket.socket, address):
        self.server, self.conn, self.address = server, conn, address
        self.listener = Listener()
        self.sample_type = PCM_I16  # SDR++'s default until it sends SET_SAMPLE_TYPE
        self.streaming = False
        self.closed = False
        self._stalled = 0
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=25)  # about 0.5 s of IQ
        self._send_lock = threading.Lock()

    def start(self) -> None:
        self.conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.send_samplerate()
        threading.Thread(target=self._reader, daemon=True, name="sdrpp-rx").start()
        threading.Thread(target=self._writer, daemon=True, name="sdrpp-tx").start()

    def close(self) -> None:
        if not self.server.forget(self):
            return
        self.closed, self.streaming = True, False
        try:
            self.conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.conn.close()
        log.info("SDR++ %s disconnected", self.address)

    def _send(self, data: bytes) -> None:
        try:
            with self._send_lock:
                self.conn.sendall(data)
        except OSError:
            self.close()

    def send_samplerate(self) -> None:
        rate = struct.pack("<d", self.server.mixer.output_rate)
        self._send(command_packet(SET_SAMPLERATE, rate))

    def push(self, samples: np.ndarray) -> None:
        """Queue one block of IQ; drops the oldest if this receiver cannot keep up."""
        if not self.streaming:
            return
        forced = self.server.force_sample_type
        data = encode_baseband(samples, self.sample_type if forced is None else forced)
        if not self._queue.full():
            self._stalled = 0
        while True:
            try:
                self._queue.put_nowait(data)
                return
            except queue.Full:
                self.server.dropped_blocks += 1
                self._stalled += 1
                if self._stalled > STALL_BLOCKS:
                    log.warning("SDR++ %s is too slow; disconnecting", self.address)
                    self.close()
                    return
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    pass

    def _writer(self) -> None:
        while not self.closed:
            try:
                data = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            self._send(data)

    def _reader(self) -> None:
        try:
            while True:
                packet_type, size = HEADER.unpack(recv_exact(self.conn, HEADER.size))
                if not HEADER.size <= size <= MAX_CLIENT_PACKET:
                    log.warning("Invalid packet size from SDR++: %d", size)
                    break
                payload = recv_exact(self.conn, size - HEADER.size)
                if packet_type != COMMAND or len(payload) < 4:
                    self._send(packet(ERROR, bytes((ERR_INVALID_PACKET,))))
                    continue
                self._command(struct.unpack_from("<I", payload)[0], payload[4:])
        except (OSError, ConnectionError):
            pass
        finally:
            self.close()

    def _command(self, cmd: int, args: bytes) -> None:
        if cmd in (GET_UI, UI_ACTION):
            ui = ui_text(["Seetx virtual RF environment", "Simulation only - no real RF"])
            self._send(command_packet(cmd, ui, ack=True))
        elif cmd == START:
            self.send_samplerate()
            self.streaming = True
            log.info("SDR++ %s started the stream", self.address)
        elif cmd == STOP:
            self.streaming = False
            log.info("SDR++ %s stopped the stream", self.address)
        elif cmd == SET_FREQUENCY and len(args) == 8:
            self.listener.tune(struct.unpack("<d", args)[0])
            log.debug("SDR++ %s tuned to %.0f Hz", self.address, self.listener.center_hz)
            time.sleep(TUNE_ACK_DELAY)
            self._send(command_packet(SET_FREQUENCY, ack=True))
        elif cmd == SET_SAMPLE_TYPE and len(args) == 1 and args[0] <= PCM_F32:
            self.sample_type = args[0]
        elif cmd == SET_COMPRESSION and len(args) == 1:
            pass  # uncompressed baseband packets remain valid for SDR++
        else:
            self._send(packet(ERROR, bytes((ERR_INVALID_COMMAND,))))


class SDRPPStream:
    """Accepts SDR++ receivers; each one tunes independently."""

    def __init__(self, mixer, host: str = "127.0.0.1", port: int = 5259,
                 max_listeners: int = DEFAULT_MAX_LISTENERS,
                 force_sample_type: int | None = None):
        self.mixer = mixer
        self.host, self.port = host, port
        self.max_listeners = max_listeners
        self.force_sample_type = force_sample_type  # SDR++ reads the type from each packet
        self.dropped_blocks = 0
        self._sessions: list[SDRPPSession] = []
        self._lock = threading.Lock()
        self._listener: socket.socket | None = None
        self._closing = False

    @property
    def sessions(self) -> list[SDRPPSession]:
        with self._lock:
            return list(self._sessions)

    def start(self) -> None:
        self._listener = socket.create_server((self.host, self.port))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True, name="sdrpp-accept").start()

    def close(self) -> None:
        self._closing = True
        if self._listener:
            try:
                self._listener.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._listener.close()
        for session in self.sessions:
            session.close()

    def forget(self, session: SDRPPSession) -> bool:
        with self._lock:
            if session not in self._sessions:
                return False
            self._sessions.remove(session)
            return True

    def send_samplerate(self) -> None:
        for session in self.sessions:
            session.send_samplerate()

    def _accept(self) -> None:
        while not self._closing:
            try:
                conn, address = self._listener.accept()
            except OSError:
                return
            session = SDRPPSession(self, conn, f"{address[0]}:{address[1]}")
            with self._lock:
                full = len(self._sessions) >= self.max_listeners
                if not full:
                    self._sessions.append(session)
            if full:
                log.warning("Receiver limit reached; rejected %s", session.address)
                try:
                    conn.sendall(command_packet(DISCONNECT))
                    time.sleep(0.1)
                except OSError:
                    pass
                conn.close()
                continue
            log.info("SDR++ connected from %s", session.address)
            session.start()
