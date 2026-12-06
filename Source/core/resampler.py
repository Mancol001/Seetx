"""Streaming arbitrary-ratio polyphase resampler for complex64 samples."""
from __future__ import annotations

from typing import Callable

import numpy as np
from scipy.signal import firwin

_PHASES = 256
_TAPS = 16


class Resampler:
    def __init__(self, in_rate: float, out_rate: float):
        self.step = float(in_rate) / float(out_rate)
        self.passthrough = abs(self.step - 1.0) < 1e-12
        # When decimating, the prototype filter widens by the same factor.
        decim = max(1.0, self.step)
        self.taps_per_phase = int(np.ceil(_TAPS * decim))
        proto = firwin(self.taps_per_phase * _PHASES, 0.92 / decim, window=("kaiser", 7.0),
                       fs=2.0 * _PHASES)
        proto *= _PHASES
        bank = proto.reshape(self.taps_per_phase, _PHASES).T  # [phase, tap]
        self.bank = np.ascontiguousarray(bank[:, ::-1], dtype=np.float32)  # oldest first
        self.history = np.zeros(self.taps_per_phase - 1, dtype=np.complex64)
        self.t = 0.0  # position of the next output, in new-input-sample units

    def process(self, n_out: int, pull: Callable[[int], np.ndarray]) -> np.ndarray:
        """Return exactly n_out samples; pull(n) must return exactly n input samples."""
        if self.passthrough:
            return pull(n_out)
        positions = self.t + np.arange(n_out) * self.step
        index = np.floor(positions).astype(np.int64)
        phase = ((positions - index) * _PHASES).astype(np.int64)
        end = self.t + n_out * self.step
        consumed = int(np.floor(end))
        needed = max(int(index[-1]) + 1, consumed)
        carried = len(self.history) - (self.taps_per_phase - 1)  # already-pulled lookahead
        fresh = max(0, needed - carried)
        buf = np.concatenate((self.history, pull(fresh))) if fresh else self.history
        out = np.empty(n_out, dtype=np.complex64)
        windows = np.lib.stride_tricks.sliding_window_view(buf, self.taps_per_phase)
        for start in range(0, n_out, 8192):  # bounded temporary memory
            sl = slice(start, start + 8192)
            segment = windows.take(index[sl], axis=0)
            taps = self.bank.take(phase[sl], axis=0)
            # Separate real products are over twice as fast as a mixed complex/real einsum.
            out.real[sl] = np.einsum("ij,ij->i", segment.real, taps)
            out.imag[sl] = np.einsum("ij,ij->i", segment.imag, taps)
        self.history = buf[consumed:].copy()
        self.t = end - consumed
        return out
