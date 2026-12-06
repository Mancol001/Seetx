"""Synthetic generators: audio tones, Morse keying and interference sources."""
from __future__ import annotations

import numpy as np

from .constants import AUDIO_RATE

MORSE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.",
    "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.",
    "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-",
    "V": "...-", "W": ".--", "X": "-..-", "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-", "5": ".....",
    "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "/": "-..-.", "=": "-...-", "-": "-....-",
    "+": ".-.-.", "@": ".--.-.", ":": "---...", "'": ".----.", "!": "-.-.--",
    "(": "-.--.", ")": "-.--.-",
}


def morse_code(text: str) -> str:
    """Human-readable dots/dashes; words separated by ' / '."""
    words = (" ".join(MORSE[c] for c in word if c in MORSE) for word in text.upper().split())
    return " / ".join(w for w in words if w)


def morse_envelope(text: str, wpm: float = 18.0, rate: int = AUDIO_RATE,
                   rise_ms: float = 5.0) -> np.ndarray:
    """Keying envelope (0..1) using PARIS timing, with shaped edges and a trailing word gap."""
    if not 3 <= wpm <= 60:
        raise ValueError("WPM must be between 3 and 60")
    code = morse_code(text)
    if not code:
        raise ValueError("Morse text contains no sendable characters")
    units: list[tuple[int, int]] = []  # (key state, length in dot units)
    for wi, word in enumerate(code.split(" / ")):
        if wi:
            units.append((0, 7))
        for li, letter in enumerate(word.split()):
            if li:
                units.append((0, 3))
            for si, symbol in enumerate(letter):
                if si:
                    units.append((0, 1))
                units.append((1, 1 if symbol == "." else 3))
    units.append((0, 7))
    dot = int(round(rate * 1.2 / wpm))
    key = np.concatenate([np.full(n * dot, state, dtype=np.float32) for state, n in units])
    ramp = max(1, int(rate * rise_ms / 1000.0))
    kernel = np.hanning(ramp + 2)[1:-1]
    kernel /= kernel.sum()
    return np.clip(np.convolve(key, kernel)[:len(key)], 0.0, 1.0).astype(np.float32)


class ToneSource:
    """One or more sine tones, normalised so the sum never exceeds the amplitude."""

    def __init__(self, frequencies=(1000.0,), amplitude: float = 0.8, rate: int = AUDIO_RATE):
        self.frequencies = [float(f) for f in frequencies]
        if not self.frequencies or any(not 0 < f < rate / 2 for f in self.frequencies):
            raise ValueError("Tone frequencies must be between 0 and 24 kHz")
        self.amplitude = amplitude
        self.rate = rate
        self._n = 0

    def read(self, n: int) -> np.ndarray:
        t = (self._n + np.arange(n)) / self.rate
        self._n += n
        y = sum(np.sin(2 * np.pi * f * t) for f in self.frequencies)
        return (self.amplitude / len(self.frequencies) * y).astype(np.float32)

    def close(self) -> None:
        pass


INTERFERENCE_KINDS = ("carrier", "noise", "pulse", "sweep")


class InterferenceSource:
    """Complex-baseband interference with unit peak/RMS scale."""

    def __init__(self, kind: str, rate: float, bandwidth: float, seed: int | None = None):
        if kind not in INTERFERENCE_KINDS:
            raise ValueError(f"Unknown interference kind: {kind}")
        self.kind, self.rate, self.bandwidth = kind, float(rate), float(bandwidth)
        self._rng = np.random.default_rng(seed)
        self._n = 0
        self._phase = 0.0

    def read(self, n: int) -> np.ndarray:
        if n <= 0:
            return np.zeros(0, dtype=np.complex64)
        start = self._n
        self._n += n
        if self.kind == "carrier":
            return np.ones(n, dtype=np.complex64)
        if self.kind == "sweep":  # one pass across the bandwidth per second
            t = ((start + np.arange(n)) / self.rate) % 1.0
            phase = self._phase + np.cumsum(2 * np.pi * (t - 0.5) * self.bandwidth / self.rate)
            self._phase = float(phase[-1] % (2 * np.pi))
            return np.exp(1j * phase).astype(np.complex64)
        noise = self._rng.standard_normal(2 * n, dtype=np.float32).view(np.complex64)
        noise *= np.float32(np.sqrt(0.5))
        if self.kind == "noise":  # channel rate is chosen equal to the bandwidth
            return noise.copy()
        gate = ((start + np.arange(n)) / self.rate) % 0.1 < 0.002  # 2 ms burst at 10 Hz
        return (noise * gate).astype(np.complex64)
