"""The virtual RF environment: emitters, noise floor, attenuation and the mix."""
from __future__ import annotations

import itertools
import threading

import numpy as np

from .constants import (COVERAGE_MAX_HZ, COVERAGE_MIN_HZ, DEFAULT_OUTPUT_RATE,
                        MAX_CHANNEL_RATE, MIN_CHANNEL_RATE, MODES, OUTPUT_RATES)
from .iq_generator import InterferenceSource
from .virtual_channel import SampleBuffer, Tap, VirtualChannel, db_to_amplitude

MAX_TRANSMITTERS = 16
MAX_INTERFERERS = 16
BUFFER_SECONDS = 2.0
PREFILL_SECONDS = 0.15  # absorbs network jitter from remote clients


def number(value, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    if not np.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}")
    return float(value)


class Emitter:
    def __init__(self, emitter_id: int, channel: VirtualChannel, label: str,
                 owner=None, duration: float = 0.0):
        self.id, self.channel, self.label, self.owner = emitter_id, channel, label, owner
        self.remaining = duration if duration > 0 else None

    def describe(self) -> dict:
        c = self.channel
        return {"id": self.id, "label": self.label, "frequency": c.frequency,
                "bandwidth": c.bandwidth, "power_dbfs": c.power_dbfs,
                "offset_hz": c.offset_hz, "attenuation_db": c.attenuation_db}


class Listener:
    """One receiver's view of the shared environment: its own tuning."""

    def __init__(self, center_hz: float = 100_000_000.0):
        self.center_hz = center_hz
        self.taps: dict[int, Tap] = {}

    def tune(self, hz: float) -> None:
        if np.isfinite(hz):
            self.center_hz = float(hz)


class SignalMixer:
    def __init__(self, output_rate: float = DEFAULT_OUTPUT_RATE, seed: int | None = None):
        self._lock = threading.RLock()
        self._rng = np.random.default_rng(seed)
        self._ids = itertools.count(1)
        self.transmitters: dict[int, Emitter] = {}
        self.interferers: dict[int, Emitter] = {}
        self.output_rate = float(output_rate)
        self.default_listener = Listener()
        self.noise_dbfs = -70.0  # total noise power across the whole output span
        self.attenuation_db = 0.0
        self.offset_hz = 0.0

    # -- configuration -------------------------------------------------
    def set_environment(self, noise_dbfs=None, attenuation_db=None, offset_hz=None) -> None:
        with self._lock:
            if noise_dbfs is not None:
                self.noise_dbfs = number(noise_dbfs, "noise_dbfs", -160, 0)
            if attenuation_db is not None:
                self.attenuation_db = number(attenuation_db, "attenuation_db", 0, 160)
            if offset_hz is not None:
                self.offset_hz = number(offset_hz, "offset_hz", -1e6, 1e6)

    def set_output_rate(self, rate) -> None:
        if rate not in OUTPUT_RATES:
            raise ValueError(f"Sample rate must be one of {OUTPUT_RATES}")
        with self._lock:
            self.output_rate = float(rate)
            for e in [*self.transmitters.values(), *self.interferers.values()]:
                e.channel.set_output_rate(rate)

    @property
    def center_hz(self) -> float:
        return self.default_listener.center_hz

    def set_center(self, hz: float) -> None:
        self.default_listener.tune(hz)

    # -- transmitters --------------------------------------------------
    def add_transmitter(self, *, frequency, mode, bandwidth, power_dbfs, channel_rate,
                        duration=0.0, offset_hz=0.0, attenuation_db=0.0, owner=None) -> int:
        if mode not in MODES:
            raise ValueError("Unknown mode")
        rate = number(channel_rate, "channel_rate", MIN_CHANNEL_RATE, MAX_CHANNEL_RATE)
        buffer = SampleBuffer(int(rate * BUFFER_SECONDS), int(rate * PREFILL_SECONDS))
        with self._lock:
            if len(self.transmitters) >= MAX_TRANSMITTERS:
                raise ValueError("Too many transmitters")
            channel = VirtualChannel(
                buffer, rate, self.output_rate,
                number(frequency, "frequency", COVERAGE_MIN_HZ, COVERAGE_MAX_HZ),
                number(bandwidth, "bandwidth", 1, MAX_CHANNEL_RATE),
                number(power_dbfs, "power_dbfs", -160, 0),
                number(offset_hz, "offset_hz", -1e6, 1e6),
                number(attenuation_db, "attenuation_db", 0, 160))
            tx_id = next(self._ids)
            self.transmitters[tx_id] = Emitter(tx_id, channel, mode, owner,
                                               number(duration, "duration", 0, 86_400))
        return tx_id

    def _owned(self, tx_id, owner) -> Emitter | None:
        emitter = self.transmitters.get(tx_id)
        if emitter is None or (owner is not None and emitter.owner is not owner):
            return None
        return emitter

    def feed(self, tx_id: int, samples: np.ndarray, owner=None) -> bool:
        with self._lock:
            emitter = self._owned(tx_id, owner)
        if emitter is None:
            return False
        samples = np.nan_to_num(samples, nan=0.0, posinf=0.0, neginf=0.0)
        peak = np.maximum(np.abs(samples), 1.0).astype(np.float32)
        emitter.channel.source.write(samples / peak)
        return True

    def update_transmitter(self, tx_id: int, changes: dict, owner=None) -> None:
        limits = {"frequency": (COVERAGE_MIN_HZ, COVERAGE_MAX_HZ), "power_dbfs": (-160, 0),
                  "offset_hz": (-1e6, 1e6), "attenuation_db": (0, 160)}
        with self._lock:
            emitter = self._owned(tx_id, owner)
            if emitter is None:
                raise ValueError("No such transmitter")
            checked = {k: number(v, k, *limits[k]) for k, v in changes.items() if k in limits}
            for key, value in checked.items():
                setattr(emitter.channel, key, value)

    def remove_transmitter(self, tx_id: int, owner=None, drain: bool = False) -> None:
        with self._lock:
            emitter = self._owned(tx_id, owner)
            if emitter is None:
                return
            if drain:
                emitter.channel.source.close()
            else:
                del self.transmitters[tx_id]

    def remove_owner(self, owner) -> None:
        with self._lock:
            for tx_id in [i for i, e in self.transmitters.items() if e.owner is owner]:
                del self.transmitters[tx_id]

    # -- interference --------------------------------------------------
    def add_interferer(self, *, kind, frequency, power_dbfs, bandwidth=10_000.0) -> int:
        bandwidth = number(bandwidth, "bandwidth", 100, 1_000_000)
        if kind == "noise":  # narrowest supported noise is 8 kHz
            rate = bandwidth = max(bandwidth, MIN_CHANNEL_RATE)
        elif kind == "sweep":
            rate = max(bandwidth * 1.25, 48_000)
        else:
            rate, bandwidth = 48_000, min(bandwidth, 48_000)
        source = InterferenceSource(kind, rate, bandwidth)
        with self._lock:
            if len(self.interferers) >= MAX_INTERFERERS:
                raise ValueError("Too many interferers")
            channel = VirtualChannel(
                source, rate, self.output_rate,
                number(frequency, "frequency", COVERAGE_MIN_HZ, COVERAGE_MAX_HZ), bandwidth,
                number(power_dbfs, "power_dbfs", -160, 0))
            i = next(self._ids)
            self.interferers[i] = Emitter(i, channel, kind)
        return i

    def clear_interferers(self) -> None:
        with self._lock:
            self.interferers.clear()

    # -- output --------------------------------------------------------
    def generate(self, n: int, render: bool = True) -> np.ndarray | None:
        """Single-listener form of generate_many()."""
        out = self.generate_many(n, [self.default_listener] if render else [])
        return out[0] if out else None

    def generate_many(self, n: int, listeners: list[Listener]) -> list[np.ndarray]:
        """Advance the environment once by n samples and return one mix per listener."""
        with self._lock:
            outputs = []
            if listeners:
                sigma = np.float32(db_to_amplitude(self.noise_dbfs) / np.sqrt(2.0))
                noise = self._rng.standard_normal(2 * n, dtype=np.float32).view(np.complex64)
                noise *= sigma
                outputs = [noise] + [noise.copy() for _ in listeners[1:]]
            gain = np.float32(db_to_amplitude(-self.attenuation_db))
            emitters = [*self.transmitters.items(), *self.interferers.items()]
            for emitter_id, emitter in emitters:
                channel = emitter.channel
                centres = [l.center_hz - self.offset_hz for l in listeners]
                heard = [i for i, c in enumerate(centres) if channel.audible(c)]
                if not heard:
                    channel.skip(n)
                    continue
                baseband = channel.produce(n)
                for i in heard:
                    tap = listeners[i].taps.setdefault(emitter_id, Tap())
                    outputs[i] += channel.place(baseband, centres[i], tap) * gain
            alive = {emitter_id for emitter_id, _ in emitters}
            for listener in listeners:
                for stale in listener.taps.keys() - alive:
                    del listener.taps[stale]
            elapsed = n / self.output_rate
            for tx_id, emitter in list(self.transmitters.items()):
                if emitter.remaining is not None:
                    emitter.remaining -= elapsed
                    # Small grace so the client's own stop normally comes first.
                    if emitter.remaining <= -0.5:
                        del self.transmitters[tx_id]
                        continue
                if emitter.channel.source.drained:
                    del self.transmitters[tx_id]
            return outputs

    def status(self) -> dict:
        with self._lock:
            return {"samplerate": self.output_rate, "center_hz": self.center_hz,
                    "noise_dbfs": self.noise_dbfs, "attenuation_db": self.attenuation_db,
                    "offset_hz": self.offset_hz,
                    "transmitters": [e.describe() for e in self.transmitters.values()],
                    "interferers": [e.describe() for e in self.interferers.values()]}
