"""Block-based modulators. Input is 48 kHz audio; output is complex baseband (peak <= 1)."""
from __future__ import annotations

import numpy as np
from scipy.signal import bilinear, firwin, lfilter

from .constants import AUDIO_RATE, WFM_CHANNEL_RATE


class _Fir:
    def __init__(self, taps: np.ndarray):
        self.taps = taps
        self.state = np.zeros(len(taps) - 1, dtype=np.result_type(taps.dtype, np.float64))

    def __call__(self, x: np.ndarray) -> np.ndarray:
        y, self.state = lfilter(self.taps, [1.0], x, zi=self.state)
        return y


class Modulator:
    channel_rate = AUDIO_RATE

    def process(self, x: np.ndarray) -> np.ndarray:
        raise NotImplementedError


class AMModulator(Modulator):
    def __init__(self, bandwidth: float, depth: float = 0.8):
        self.depth = depth
        self.lp = _Fir(firwin(255, min(bandwidth / 2, 20_000), fs=AUDIO_RATE))

    def process(self, x):
        audio = np.clip(self.lp(x), -1, 1)
        return ((1.0 + self.depth * audio) / (1.0 + self.depth)).astype(np.complex64)


class FMModulator(Modulator):
    def __init__(self, bandwidth: float, wide: bool = False, preemphasis_us: float = 75.0):
        self.wide = wide
        if wide:
            self.channel_rate = WFM_CHANNEL_RATE
            self.factor = WFM_CHANNEL_RATE // AUDIO_RATE
            self.deviation = min(75_000.0, bandwidth * 0.375)
            self.lp = _Fir(firwin(255, 15_000, fs=AUDIO_RATE))
            self.interp = _Fir(firwin(121, 20_000, fs=WFM_CHANNEL_RATE) * self.factor)
            self.pre = None
            if preemphasis_us:
                tau = preemphasis_us * 1e-6
                # Shelf with a pole well above the audio band so gain stays bounded.
                b, a = bilinear([tau, 1.0], [tau / 12.0, 1.0], fs=AUDIO_RATE)
                self.pre = (b, a, np.zeros(max(len(a), len(b)) - 1))
        else:
            self.deviation = bandwidth * 0.2  # 12.5 kHz -> 2.5 kHz, 25 kHz -> 5 kHz
            cutoff = max(1500.0, min(3000.0, bandwidth / 2 - self.deviation))
            self.lp = _Fir(firwin(255, cutoff, fs=AUDIO_RATE))
        self.phase = 0.0

    def process(self, x):
        audio = self.lp(x)
        if self.wide:
            if self.pre:
                b, a, zi = self.pre
                audio, zi = lfilter(b, a, audio, zi=zi)
                self.pre = (b, a, zi)
            audio = np.clip(audio, -1, 1)
            stuffed = np.zeros(len(audio) * self.factor)
            stuffed[::self.factor] = audio
            audio = self.interp(stuffed)
        audio = np.clip(audio, -1, 1)
        phase = self.phase + np.cumsum(2 * np.pi * self.deviation * audio / self.channel_rate)
        if len(phase):
            self.phase = float(phase[-1] % (2 * np.pi))
        return np.exp(1j * phase).astype(np.complex64)


class SSBModulator(Modulator):
    """Filter method: a one-sided complex band-pass applied to the real audio."""

    def __init__(self, bandwidth: float, upper: bool = True):
        low, high = 200.0, max(float(bandwidth), 600.0)
        ntaps = 1025
        n = np.arange(ntaps) - (ntaps - 1) / 2
        taps = firwin(ntaps, (high - low) / 2, fs=AUDIO_RATE, window=("kaiser", 8.0))
        centre = (high + low) / 2 * (1 if upper else -1)
        self.filter = _Fir(taps * np.exp(2j * np.pi * centre * n / AUDIO_RATE))

    def process(self, x):
        y = 2.0 * self.filter(x.astype(np.complex128))
        magnitude = np.abs(y)
        return (y / np.maximum(magnitude, 1.0)).astype(np.complex64)


class CWModulator(Modulator):
    """Input is the keying envelope; the carrier sits exactly on the tuned frequency."""

    def process(self, x):
        return np.clip(x, 0, 1).astype(np.complex64)


class RawModulator(Modulator):
    def __init__(self, rate: float):
        self.channel_rate = rate

    def process(self, x):
        y = np.asarray(x, dtype=np.complex64)
        return y / np.maximum(np.abs(y), 1.0).astype(np.float32)


def create_modulator(mode: str, bandwidth: float, *, preemphasis_us: float = 75.0,
                     raw_rate: float | None = None) -> Modulator:
    if mode == "AM":
        return AMModulator(bandwidth)
    if mode == "NFM":
        return FMModulator(bandwidth)
    if mode == "WFM":
        return FMModulator(bandwidth, wide=True, preemphasis_us=preemphasis_us)
    if mode in ("USB", "LSB"):
        return SSBModulator(bandwidth, upper=mode == "USB")
    if mode == "CW":
        return CWModulator()
    if mode == "RAW":
        if not raw_rate:
            raise ValueError("Raw IQ mode needs a sample rate")
        return RawModulator(raw_rate)
    raise ValueError(f"Unknown mode: {mode}")
