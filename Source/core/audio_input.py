"""Audio and IQ input sources. Only sound-card audio and files are ever opened."""
from __future__ import annotations

import logging
import queue
import warnings
from fractions import Fraction
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly

from .constants import AUDIO_RATE

log = logging.getLogger(__name__)
MAX_FILE_BYTES = 512 * 1024 * 1024


def _to_float(data: np.ndarray) -> np.ndarray:
    if data.dtype == np.uint8:
        return (data.astype(np.float32) - 128.0) / 128.0
    if np.issubdtype(data.dtype, np.integer):
        return data.astype(np.float32) / float(np.iinfo(data.dtype).max + 1)
    return data.astype(np.float32)


def _read_wav(path: str) -> tuple[int, np.ndarray]:
    if Path(path).stat().st_size > MAX_FILE_BYTES:
        raise ValueError("File is larger than 512 MB")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", wavfile.WavFileWarning)
        rate, data = wavfile.read(path)
    if len(data) == 0:
        raise ValueError("File contains no samples")
    return rate, _to_float(data)


def load_wav_audio(path: str, rate: int = AUDIO_RATE) -> np.ndarray:
    """Load a WAV file as mono float32 at the requested rate."""
    src_rate, data = _read_wav(path)
    if data.ndim == 2:
        data = data.mean(axis=1)
    if src_rate != rate:
        ratio = Fraction(rate, src_rate).limit_denominator(1000)
        data = resample_poly(data, ratio.numerator, ratio.denominator)
    return np.clip(data, -1.0, 1.0).astype(np.float32)


def load_iq_file(path: str, raw_rate: float) -> tuple[float, np.ndarray]:
    """2-channel WAV (I, Q) uses its own rate; .cf32/.iq/.raw/.bin is float32 IQIQ at raw_rate."""
    if Path(path).suffix.lower() == ".wav":
        rate, data = _read_wav(path)
        if data.ndim != 2 or data.shape[1] != 2:
            raise ValueError("An IQ WAV file must have exactly two channels")
        iq = (data[:, 0] + 1j * data[:, 1]).astype(np.complex64)
    else:
        if Path(path).stat().st_size > MAX_FILE_BYTES:
            raise ValueError("File is larger than 512 MB")
        rate, iq = raw_rate, np.fromfile(path, dtype=np.complex64)
        if len(iq) == 0:
            raise ValueError("File contains no samples")
    if not np.all(np.isfinite(iq.view(np.float32))):
        raise ValueError("IQ file contains NaN or infinite values")
    return float(rate), iq


class ArraySource:
    """Serve an in-memory array in blocks; returns a short/empty block when finished."""

    def __init__(self, data: np.ndarray, loop: bool = True):
        self.data, self.loop, self.pos = data, loop, 0

    def read(self, n: int) -> np.ndarray:
        if not self.loop:
            out = self.data[self.pos:self.pos + n]
            self.pos += len(out)
            return out
        index = (self.pos + np.arange(n)) % len(self.data)
        self.pos = (self.pos + n) % len(self.data)
        return self.data[index]

    def close(self) -> None:
        pass


def _sounddevice():
    try:
        import sounddevice
    except (ImportError, OSError) as exc:  # OSError: PortAudio library missing
        raise RuntimeError(f"Audio support unavailable: {exc}") from exc
    return sounddevice


def list_audio_devices(kind: str = "input") -> list[tuple[int, str]]:
    try:
        devices = _sounddevice().query_devices()
    except Exception as exc:  # no audio subsystem
        log.warning("Cannot list audio devices: %s", exc)
        return []
    key = f"max_{kind}_channels"
    return [(i, d["name"]) for i, d in enumerate(devices) if d[key] > 0]


class MicrophoneSource:
    def __init__(self, device: int | None = None, gain: float = 1.0):
        sd = _sounddevice()
        self.gain = gain
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=50)
        self._pending = np.zeros(0, dtype=np.float32)
        self._stream = sd.InputStream(samplerate=AUDIO_RATE, channels=1, dtype="float32",
                                      blocksize=960, device=device, callback=self._callback)
        self._stream.start()

    def _callback(self, indata, frames, time_info, status):
        if status:
            log.debug("Microphone status: %s", status)
        try:
            self._queue.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def read(self, n: int) -> np.ndarray:
        while len(self._pending) < n:
            try:
                self._pending = np.concatenate((self._pending, self._queue.get(timeout=0.5)))
            except queue.Empty:
                raise RuntimeError("Microphone stopped delivering audio") from None
        out, self._pending = self._pending[:n], self._pending[n:]
        # Drop backlog so latency cannot grow without bound.
        if len(self._pending) > AUDIO_RATE // 4:
            self._pending = self._pending[-AUDIO_RATE // 10:]
        return np.clip(out * self.gain, -1.0, 1.0)

    def close(self) -> None:
        self._stream.stop()
        self._stream.close()


class AudioMonitor:
    """Plays the source audio locally. It does not receive or demodulate anything."""

    def __init__(self, device: int | None = None):
        sd = _sounddevice()
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=10)
        self._stream = sd.OutputStream(samplerate=AUDIO_RATE, channels=1, dtype="float32",
                                       blocksize=960, device=device, callback=self._callback)
        self._pending = np.zeros(0, dtype=np.float32)
        self._stream.start()

    def _callback(self, outdata, frames, time_info, status):
        while len(self._pending) < frames:
            try:
                self._pending = np.concatenate((self._pending, self._queue.get_nowait()))
            except queue.Empty:
                break
        n = min(frames, len(self._pending))
        outdata[:n, 0] = self._pending[:n]
        outdata[n:] = 0
        self._pending = self._pending[n:]

    def write(self, audio: np.ndarray) -> None:
        try:
            self._queue.put_nowait(audio.astype(np.float32))
        except queue.Full:
            pass

    def close(self) -> None:
        self._stream.stop()
        self._stream.close()
