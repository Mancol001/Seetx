"""Accepts client.py connections and applies their commands to the mixer."""
from __future__ import annotations

import hmac
import logging
import secrets
import socket
import threading
import time

from . import protocol

log = logging.getLogger(__name__)
MAX_CLIENTS = 8
LOGIN_TIMEOUT = 10.0


class ControlServer:
    def __init__(self, mixer, stream, host: str = "127.0.0.1", port: int = 5260,
                 password: str = ""):
        self.mixer, self.stream = mixer, stream
        self.password = password
        self.host, self.port = host, port
        self._listener = None
        self._clients: set[socket.socket] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        self._listener = socket.create_server((self.host, self.port))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True, name="control-accept").start()

    def close(self) -> None:
        if self._listener:
            try:
                self._listener.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._listener.close()
        with self._lock:
            for c in self._clients:
                try:
                    c.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def _accept(self) -> None:
        while True:
            try:
                conn, address = self._listener.accept()
            except OSError:
                return
            with self._lock:
                if len(self._clients) >= MAX_CLIENTS:
                    conn.close()
                    continue
                self._clients.add(conn)
            log.info("Client connected from %s", address)
            threading.Thread(target=self._serve, args=(conn,), daemon=True,
                             name="control-client").start()

    def _login(self, conn) -> None:
        """Version check and, if a password is set, challenge-response. Raises to reject."""
        def expect(command):
            kind, body = protocol.read_frame(conn, protocol.PRE_AUTH_PAYLOAD)
            if kind != protocol.TYPE_JSON or body.get("cmd") != command:
                raise protocol.ProtocolError(f"Expected {command}")
            return body

        def refuse(reason):
            conn.sendall(protocol.pack_json({"ok": False, "error": reason}))
            raise protocol.ProtocolError(reason)

        welcome = {"ok": True, "server": "Seetx", "sdrpp_port": self.stream.port}
        conn.settimeout(LOGIN_TIMEOUT)
        if expect("hello").get("version") != protocol.VERSION:
            refuse("Protocol version mismatch: update client and server together")
        if self.password:
            nonce = secrets.token_hex(32)
            conn.sendall(protocol.pack_json({"ok": True, "challenge": nonce}))
            given = str(expect("auth").get("response", ""))
            wanted = protocol.auth_response(self.password, nonce)
            if not hmac.compare_digest(given.encode(), wanted.encode()):
                time.sleep(1.0)  # slow down guessing
                refuse("Wrong password")
        conn.sendall(protocol.pack_json(welcome))
        conn.settimeout(None)

    def _serve(self, conn) -> None:
        owner = object()  # identifies this client's transmitters
        try:
            self._login(conn)
            while True:
                kind, body = protocol.read_frame(conn)
                if kind == protocol.TYPE_IQ:
                    self.mixer.feed(body[0], body[1], owner)
                    continue
                try:
                    reply = {"ok": True, **self._handle(body, owner)}
                except (ValueError, TypeError, KeyError) as exc:
                    log.warning("Rejected request: %s", exc)
                    reply = {"ok": False, "error": str(exc)}
                conn.sendall(protocol.pack_json(reply))
        except (OSError, ConnectionError):
            pass
        except protocol.ProtocolError as exc:
            log.warning("Closed client: %s", exc)
        finally:
            self.mixer.remove_owner(owner)  # a vanished client stops transmitting
            with self._lock:
                self._clients.discard(conn)
            conn.close()
            log.info("Client disconnected")

    def _handle(self, message: dict, owner) -> dict:
        args = dict(message)
        cmd = args.pop("cmd")
        mixer = self.mixer
        if cmd == "tx_start":
            args.pop("owner", None)
            tx_id = mixer.add_transmitter(**args, owner=owner)
            log.info("TX %d ON: %s %.0f Hz", tx_id, args["mode"], args["frequency"])
            return {"tx_id": tx_id}
        if cmd == "tx_update":
            mixer.update_transmitter(args.pop("tx_id"), args, owner)
            return {}
        if cmd == "tx_stop":
            mixer.remove_transmitter(args["tx_id"], owner, bool(args.get("drain")))
            log.info("TX %s OFF", args["tx_id"])
            return {}
        if cmd == "set_environment":
            mixer.set_environment(**args)
            return {}
        if cmd == "set_samplerate":
            mixer.set_output_rate(args["samplerate"])
            self.stream.send_samplerate()
            return {}
        if cmd == "add_interferer":
            return {"id": mixer.add_interferer(**args)}
        if cmd == "clear_interferers":
            mixer.clear_interferers()
            return {}
        if cmd == "status":
            sessions = self.stream.sessions
            playing = [s for s in sessions if s.streaming]
            status = mixer.status()
            if playing:
                status["center_hz"] = playing[0].listener.center_hz
            return {**status, "receivers": len(sessions), "receivers_playing": len(playing)}
        raise ValueError(f"Unknown command {cmd!r}")
