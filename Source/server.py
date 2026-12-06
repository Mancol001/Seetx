#!/usr/bin/env python3
"""Seetx server: the virtual RF environment. Never touches radio hardware."""
from __future__ import annotations

import argparse
import logging
import os
import secrets
import signal
import socket
import threading
import time

from core.constants import CONTROL_PORT, DEFAULT_OUTPUT_RATE, OUTPUT_RATES, SDRPP_PORT
from core.signal_mixer import SignalMixer
from network.control_server import ControlServer
from network.iq_stream import DEFAULT_MAX_LISTENERS, PCM_I8, SDRPPStream

log = logging.getLogger("seetx.server")
BLOCK_SECONDS = 0.02


class SeetxServer:
    def __init__(self, host="127.0.0.1", control_port=CONTROL_PORT, sdrpp_port=SDRPP_PORT,
                 samplerate=DEFAULT_OUTPUT_RATE, seed=None, password="",
                 max_listeners=DEFAULT_MAX_LISTENERS, force_sample_type=None):
        self.mixer = SignalMixer(samplerate, seed=seed)
        self.stream = SDRPPStream(self.mixer, host, sdrpp_port, max_listeners, force_sample_type)
        self.control = ControlServer(self.mixer, self.stream, host, control_port, password)
        self._halt = threading.Event()
        self._engine = threading.Thread(target=self._run, daemon=True, name="engine")

    def start(self) -> None:
        self.stream.start()
        try:
            self.control.start()
        except OSError:
            self.stream.close()
            raise
        self._engine.start()

    def stop(self) -> None:
        self._halt.set()
        self.control.close()
        self.stream.close()
        if self._engine.is_alive():
            self._engine.join(timeout=2)

    def _run(self) -> None:
        """Real-time clock of the virtual environment."""
        deadline = time.monotonic()
        last_warning = 0.0
        while not self._halt.is_set():
            rate = self.mixer.output_rate
            n = int(rate * BLOCK_SECONDS)
            try:
                playing = [s for s in self.stream.sessions if s.streaming]
                blocks = self.mixer.generate_many(n, [s.listener for s in playing])
                for session, block in zip(playing, blocks):
                    session.push(block)
            except Exception:
                log.exception("IQ generation failed")
                self._halt.wait(0.5)
            deadline += BLOCK_SECONDS
            delay = deadline - time.monotonic()
            if delay > 0:
                self._halt.wait(delay)
            elif delay < -0.25:
                if time.monotonic() - last_warning > 5:
                    log.warning("CPU cannot keep up; lower the sample rate or reduce signals/receivers")
                    last_warning = time.monotonic()
                deadline = time.monotonic()


def lan_addresses() -> list[str]:
    """This computer's private network addresses, for other devices at home."""
    found = set()
    try:
        found.update(i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None,
                                                         socket.AF_INET))
    except OSError:
        pass
    try:  # a UDP "connect" sends nothing; it only selects the outgoing interface
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            found.add(probe.getsockname()[0])
    except OSError:
        pass
    return sorted(a for a in found if not a.startswith("127."))


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seetx virtual RF server (no real RF)")
    parser.add_argument("--lan", action="store_true",
                        help="let other devices on your network connect")
    parser.add_argument("--public", action="store_true",
                        help="settings for use behind a tunnel: password, 250 kS/s, 8-bit IQ")
    parser.add_argument("--password", default=os.environ.get("SEETX_PASSWORD", ""),
                        help="password for client.py (or set SEETX_PASSWORD)")
    parser.add_argument("--max-listeners", type=int, default=None,
                        help="SDR++ receivers at once (default 8, or 4 with --public)")
    parser.add_argument("--host", default=None, help="listen address (overrides --lan)")
    parser.add_argument("--control-port", type=int, default=CONTROL_PORT)
    parser.add_argument("--sdrpp-port", type=int, default=SDRPP_PORT)
    parser.add_argument("--samplerate", type=int, choices=OUTPUT_RATES, default=None)
    parser.add_argument("--int8", action="store_true",
                        help="always send 8-bit IQ (least network traffic)")
    parser.add_argument("--noise", type=float, default=-70.0, help="noise floor, dBFS")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    args.host = args.host or ("0.0.0.0" if args.lan else "127.0.0.1")
    args.samplerate = args.samplerate or (250_000 if args.public else DEFAULT_OUTPUT_RATE)
    args.int8 = args.int8 or args.public
    if args.max_listeners is None:
        args.max_listeners = 4 if args.public else DEFAULT_MAX_LISTENERS
    exposed = args.public or args.host not in ("127.0.0.1", "localhost")
    args.generated_password = False
    if exposed and not args.password:
        args.password = secrets.token_urlsafe(12)
        args.generated_password = True
    if exposed and len(args.password) < 8:
        parser.error("use a password of at least 8 characters when others can connect")
    if not 1 <= args.max_listeners <= 32:
        parser.error("--max-listeners must be 1 to 32")
    return args


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    try:
        server = SeetxServer(args.host, args.control_port, args.sdrpp_port, args.samplerate,
                             password=args.password, max_listeners=args.max_listeners,
                             force_sample_type=PCM_I8 if args.int8 else None)
        server.mixer.set_environment(noise_dbfs=args.noise)
        server.start()
    except (OSError, ValueError) as exc:
        log.error("Cannot start: %s", exc)
        return 1
    if args.host == "0.0.0.0":
        for address in lan_addresses():
            log.info("Other devices on your network use host %s", address)
    else:
        log.info("Listening on %s", args.host)
    log.info("SDR++ source 'SDR++ Server': port %d (up to %d receivers, no password)",
             server.stream.port, args.max_listeners)
    log.info("client.py: port %d%s", server.control.port,
             " (password required)" if args.password else "")
    if args.generated_password:
        print(f"\n  Password for client.py: {args.password}\n", flush=True)
    log.info("Virtual environment only - nothing is transmitted over the air")
    done = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: done.set())
    signal.signal(signal.SIGTERM, lambda *_: done.set())
    while not done.wait(0.5):  # timed wait keeps Ctrl+C responsive on Windows
        pass
    log.info("Shutting down")
    server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
