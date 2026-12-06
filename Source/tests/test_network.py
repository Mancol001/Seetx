"""Control protocol and the SDR++ Server protocol, exercised over real sockets."""
import socket
import struct
import time

import numpy as np
import pytest

import server as seetx_server
from core.transmitter import Transmitter, TxSettings
from network import iq_stream as q
from network import protocol
from network.client_connection import ClientConnection, ServerError
from network.protocol import recv_exact
from helpers import peak_hz


class FakeSDRPP:
    """Speaks the same byte sequence as SDR++'s sdrpp_server_source module."""

    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=3)

    def command(self, cmd, args=b""):
        self.s.sendall(q.command_packet(cmd, args))

    def read(self):
        kind, size = struct.unpack("<II", recv_exact(self.s, 8))
        return kind, recv_exact(self.s, size - 8)

    def wait_for(self, kind):
        while True:
            k, p = self.read()
            if k == kind:
                return p

    def samples(self, count):
        parts = []
        while sum(map(len, parts)) < count:
            p = self.wait_for(q.BASEBAND)
            _, kind, scaler = struct.unpack_from("<HHf", p)
            if kind == q.PCM_F32:
                v = np.frombuffer(p, "<f4", offset=8)
            elif kind == q.PCM_I16:
                v = np.frombuffer(p, "<i2", offset=8) * (scaler / 32768)
            else:
                v = np.frombuffer(p, np.int8, offset=8) * (scaler / 128)
            parts.append(np.ascontiguousarray(v, np.float32).view(np.complex64))
        return np.concatenate(parts)


@pytest.fixture
def srv():
    s = seetx_server.SeetxServer(control_port=0, sdrpp_port=0, samplerate=250_000, seed=3)
    s.start()
    yield s
    s.stop()


@pytest.fixture
def client(srv):
    c = ClientConnection()
    c.connect("127.0.0.1", srv.control.port)
    yield c
    c.close()


@pytest.mark.parametrize("sample_type", [q.PCM_I8, q.PCM_I16, q.PCM_F32])
def test_end_to_end_iq(srv, client, sample_type):
    sdr = FakeSDRPP(srv.stream.port)
    kind, payload = sdr.read()
    assert kind == q.COMMAND and struct.unpack("<Id", payload) == (q.SET_SAMPLERATE, 250_000)
    sdr.command(q.GET_UI)
    assert struct.unpack_from("<I", sdr.wait_for(q.COMMAND_ACK))[0] == q.GET_UI
    sdr.command(q.SET_SAMPLE_TYPE, bytes([sample_type]))
    sdr.command(q.SET_COMPRESSION, b"\x00")
    sdr.command(q.SET_FREQUENCY, struct.pack("<d", 145_000_000.0))
    assert struct.unpack("<I", sdr.wait_for(q.COMMAND_ACK))[0] == q.SET_FREQUENCY
    tx = Transmitter(client, TxSettings(frequency=145_040_000, mode="CW", bandwidth=200,
                                        source="tone", power_dbfs=-6, duration=1.5))
    sdr.command(q.START)
    tx.start()
    sdr.samples(100_000)
    x = sdr.samples(100_000)
    assert peak_hz(x, 250_000) == pytest.approx(40_000, abs=10)
    assert np.mean(np.abs(x)) == pytest.approx(0.5, rel=0.05)
    sdr.command(q.STOP)
    tx.join(5)
    assert not tx.is_alive()
    deadline = time.time() + 3
    while srv.mixer.transmitters and time.time() < deadline:
        time.sleep(0.05)
    assert not srv.mixer.transmitters


def test_receivers_over_the_limit_are_told_to_disconnect(srv):
    srv.stream.max_listeners = 1
    first = FakeSDRPP(srv.stream.port)
    first.read()
    kind, payload = FakeSDRPP(srv.stream.port).read()
    assert kind == q.COMMAND and struct.unpack("<I", payload)[0] == q.DISCONNECT


def test_each_receiver_tunes_independently(srv, client):
    tx = Transmitter(client, TxSettings(frequency=145_000_000, mode="CW", bandwidth=200,
                                        source="tone", power_dbfs=-6))
    receivers = []
    for centre in (144_970_000.0, 145_050_000.0):
        sdr = FakeSDRPP(srv.stream.port)
        sdr.command(q.SET_SAMPLE_TYPE, bytes([q.PCM_F32]))
        sdr.command(q.SET_FREQUENCY, struct.pack("<d", centre))
        sdr.wait_for(q.COMMAND_ACK)
        sdr.command(q.START)
        receivers.append(sdr)
    tx.start()
    try:
        for sdr, expected in zip(receivers, (30_000, -50_000)):
            sdr.samples(60_000)
            assert peak_hz(sdr.samples(60_000), 250_000) == pytest.approx(expected, abs=10)
        status = client.request("status")
        assert (status["receivers"], status["receivers_playing"]) == (2, 2)
    finally:
        tx.stop()
        tx.join(5)


def test_server_can_force_8_bit(srv):
    srv.stream.force_sample_type = q.PCM_I8
    sdr = FakeSDRPP(srv.stream.port)
    sdr.command(q.SET_SAMPLE_TYPE, bytes([q.PCM_F32]))
    sdr.command(q.START)
    assert struct.unpack_from("<HH", sdr.wait_for(q.BASEBAND))[1] == q.PCM_I8


def test_password():
    s = seetx_server.SeetxServer(control_port=0, sdrpp_port=0, password="correct horse")
    s.start()
    try:
        c = ClientConnection()
        for bad in ("", "wrong password"):
            with pytest.raises(ServerError):
                c.connect("127.0.0.1", s.control.port, bad)
            assert not c.connected
        # skipping the login does not work either
        raw = socket.create_connection(("127.0.0.1", s.control.port), timeout=3)
        raw.sendall(protocol.pack_json({"cmd": "hello", "version": protocol.VERSION}))
        protocol.read_frame(raw)
        raw.sendall(protocol.pack_json({"cmd": "tx_start", "frequency": 1e6, "mode": "AM",
                                        "bandwidth": 6000, "power_dbfs": -1,
                                        "channel_rate": 48000}))
        with pytest.raises(ConnectionError):
            protocol.read_frame(raw)
        assert not s.mixer.transmitters
        c.connect("127.0.0.1", s.control.port, "correct horse")
        assert c.request("status")["ok"]
        c.close()
    finally:
        s.stop()


def test_exposed_server_always_has_a_password():
    assert seetx_server.parse_args([]).password == ""
    for argv in (["--lan"], ["--public"], ["--host", "0.0.0.0"]):
        assert len(seetx_server.parse_args(argv).password) >= 12
    public = seetx_server.parse_args(["--public"])
    assert (public.host, public.samplerate, public.int8, public.max_listeners) == \
        ("127.0.0.1", 250_000, True, 4)
    with pytest.raises(SystemExit):
        seetx_server.parse_args(["--lan", "--password", "short"])


def test_control_commands_and_errors(srv, client):
    client.request("set_environment", noise_dbfs=-55, attenuation_db=3, offset_hz=100)
    client.request("add_interferer", kind="carrier", frequency=1e6, power_dbfs=-30)
    client.request("set_samplerate", samplerate=500_000)
    status = client.request("status")
    assert (status["noise_dbfs"], status["samplerate"], len(status["interferers"])) == \
        (-55, 500_000, 1)
    for cmd, args in (("set_samplerate", {"samplerate": 123}), ("nope", {}),
                      ("tx_start", {"frequency": 1}),
                      ("set_environment", {"noise_dbfs": "loud"})):
        with pytest.raises(ServerError):
            client.request(cmd, **args)
    assert client.request("status")["ok"]


def test_disconnect_stops_transmitters(srv, client):
    client.request("tx_start", frequency=1e6, mode="AM", bandwidth=6000, power_dbfs=-20,
                   channel_rate=48_000)
    other = ClientConnection()
    other.connect("127.0.0.1", srv.control.port)
    with pytest.raises(ServerError):  # cannot control someone else's transmitter
        other.request("tx_update", tx_id=1, power_dbfs=-1)
    other.close()
    client.close()
    deadline = time.time() + 3
    while srv.mixer.transmitters and time.time() < deadline:
        time.sleep(0.05)
    assert not srv.mixer.transmitters


def test_garbage_does_not_kill_server(srv, client):
    for port in (srv.control.port, srv.stream.port):
        s = socket.create_connection(("127.0.0.1", port))
        s.sendall(b"GET / HTTP/1.1\r\n\r\n" * 4)
        s.close()
    assert client.request("status")["ok"]


@pytest.mark.parametrize("source", ["tone", "morse"])
def test_transmitter_finishes_without_error(srv, client, source):
    results = []
    tx = Transmitter(client, TxSettings(source=source, duration=0.2),
                     on_finished=lambda _t, error: results.append(error))
    tx.start()
    tx.join(5)
    assert results == [None]


def test_raw_iq_wav_reports_its_real_width(srv, client, tmp_path):
    from scipy.io import wavfile
    path = tmp_path / "wide.wav"
    wavfile.write(path, 192_000, np.zeros((192_000, 2), np.float32))
    tx = Transmitter(client, TxSettings(mode="RAW", source="iqfile", iq_path=str(path),
                                        bandwidth=48_000.0))
    tx.start()
    deadline = time.time() + 3
    while not srv.mixer.transmitters and time.time() < deadline:
        time.sleep(0.02)
    assert srv.mixer.status()["transmitters"][0]["bandwidth"] == 192_000
    tx.stop()
    tx.join(5)
