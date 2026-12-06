"""Server-side state of one virtual emitter: buffering, resampling, tuning and gain."""
from __future__ import annotations

import threading
from collections import deque

import numpy as np
from scipy.signal import firwin, oaconvolve

from .resampler import Resampler

_EDGE_TAPS = 255


def db_to_amplitude(db: float) -> float:
    return float(10.0 ** (db / 20.0))


class SampleBuffer:
    """Thread-safe bounded FIFO of complex64 samples with a start-up prefill."""

    def __init__(self, capacity: int, prefill: int):
        self.capacity = capacity
        self.prefill = prefill
        self._chunks: deque[np.ndarray] = deque()
        self._size = 0
        self._primed = False
        self._closed = False
        self._lock = threading.Lock()
        self.dropped = 0
        self.underruns = 0

    def __len__(self) -> int:
        with self._lock:
            return self._size

    def write(self, samples: np.ndarray) -> None:
        with self._lock:
            if self._closed:
                return
            room = self.capacity - self._size
            if len(samples) > room:
                self.dropped += len(samples) - room
                samples = samples[:room]
            if len(samples):
                self._chunks.append(samples)
                self._size += len(samples)

    def close(self) -> None:
        """No more data will arrive; play out what is left."""
        with self._lock:
            self._closed = True

    @property
    def drained(self) -> bool:
        with self._lock:
            return self._closed and self._size == 0

    def read(self, n: int) -> np.ndarray:
        out = np.zeros(n, dtype=np.complex64)
        with self._lock:
            if not self._primed:
                if self._size < self.prefill and not self._closed:
                    return out
                self._primed = True
            filled = 0
            while filled < n and self._chunks:
                chunk = self._chunks[0]
                take = min(n - filled, len(chunk))
                out[filled:filled + take] = chunk[:take]
                if take == len(chunk):
                    self._chunks.popleft()
                else:
                    self._chunks[0] = chunk[take:]
                filled += take
                self._size -= take
            if filled < n and not self._closed:
                self.underruns += 1
                self._primed = False
        return out


class Tap:
    """What one listener needs to remember about one emitter (phase and edge filter)."""

    def __init__(self):
        self.rate = None
        self.reset(None)

    def reset(self, rate) -> None:
        self.rate = rate
        self.phase = 0.0
        self.edge_key = None
        self.edge_taps = None
        self.edge_history = np.zeros(_EDGE_TAPS - 1, dtype=np.complex64)


class VirtualChannel:
    """Places a channel-rate baseband stream at an absolute virtual frequency."""

    def __init__(self, source, channel_rate: float, output_rate: float, frequency: float,
                 bandwidth: float, power_dbfs: float, offset_hz: float = 0.0,
                 attenuation_db: float = 0.0):
        self.source = source  # anything with read(n) -> complex64[n]
        self.channel_rate = float(channel_rate)
        self.frequency = float(frequency)
        self.bandwidth = float(bandwidth)
        self.power_dbfs = float(power_dbfs)
        self.offset_hz = float(offset_hz)
        self.attenuation_db = float(attenuation_db)
        self._tap = Tap()  # used by render(); listeners bring their own
        self.set_output_rate(output_rate)

    def set_output_rate(self, output_rate: float) -> None:
        self.output_rate = float(output_rate)
        self.resampler = Resampler(self.channel_rate, self.output_rate)

    def skip(self, n_out: int) -> None:
        """Advance time without rendering (nobody listening or out of band)."""
        exact = n_out * self.channel_rate / self.output_rate + getattr(self, "_skip_frac", 0.0)
        count = int(exact)
        self._skip_frac = exact - count
        self.source.read(count)

    def _limit_to_passband(self, x: np.ndarray, offset: float, tap: Tap) -> np.ndarray:
        """Remove the part of a signal straddling the span edge so it cannot wrap around."""
        half = self.output_rate / 2.0
        occupied = min(self.bandwidth, self.channel_rate) / 2.0
        if abs(offset) + occupied <= half:
            tap.edge_history = x[-(_EDGE_TAPS - 1):] if len(x) >= _EDGE_TAPS - 1 else \
                np.concatenate((tap.edge_history, x))[-(_EDGE_TAPS - 1):]
            return x
        low = max(-half - offset, -half)
        high = min(half - offset, half)
        key = (round(low), round(high))
        if key != tap.edge_key:
            width = max((high - low) / 2.0, 50.0)
            width = min(width, half * 0.999)
            centre = (high + low) / 2.0
            taps = firwin(_EDGE_TAPS, width, fs=self.output_rate)
            n = np.arange(_EDGE_TAPS) - (_EDGE_TAPS - 1) / 2
            tap.edge_taps = (taps * np.exp(2j * np.pi * centre * n / self.output_rate)
                             ).astype(np.complex64)
            tap.edge_key = key
        joined = np.concatenate((tap.edge_history, x))
        tap.edge_history = joined[-(_EDGE_TAPS - 1):]
        return oaconvolve(joined, tap.edge_taps, mode="valid").astype(np.complex64)

    def _offset(self, center_hz: float) -> float:
        return self.frequency + self.offset_hz - center_hz

    def audible(self, center_hz: float) -> bool:
        """Does any part of this signal fall inside a span centred on center_hz?"""
        occupied = min(self.bandwidth, self.channel_rate) / 2.0
        return abs(self._offset(center_hz)) - occupied < self.output_rate / 2.0

    def produce(self, n_out: int) -> np.ndarray:
        """Consume source samples once; the result can be placed for any number of listeners."""
        return self.resampler.process(n_out, self.source.read)

    def place(self, x: np.ndarray, center_hz: float, tap: Tap) -> np.ndarray:
        if tap.rate != self.output_rate:
            tap.reset(self.output_rate)
        offset = self._offset(center_hz)
        x = self._limit_to_passband(x, offset, tap)
        n_out = len(x)
        step = 2.0 * np.pi * offset / self.output_rate
        angle = tap.phase + step * np.arange(n_out)
        tap.phase = float((tap.phase + step * n_out) % (2.0 * np.pi))
        rotator = np.empty(n_out, dtype=np.complex64)
        rotator.real = np.cos(angle)
        rotator.imag = np.sin(angle)
        gain = np.float32(db_to_amplitude(self.power_dbfs - self.attenuation_db))
        return x * rotator * gain

    def render(self, n_out: int, center_hz: float) -> np.ndarray | None:
        """Single-listener convenience: produce and place, or None when out of span."""
        if not self.audible(center_hz):
            self.skip(n_out)
            return None
        return self.place(self.produce(n_out), center_hz, self._tap)
