"""Client-side virtual transmitter: source -> modulator -> server, paced in real time."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, dataclass, fields

import numpy as np

from . import audio_input, iq_generator
from .constants import (AUDIO_RATE, BANDWIDTHS, COVERAGE_MAX_HZ, COVERAGE_MIN_HZ,
                        MAX_CHANNEL_RATE, MIN_CHANNEL_RATE, MODES)
from .modulation import create_modulator

log = logging.getLogger(__name__)

SOURCES = ("tone", "morse", "wav", "mic", "iqfile")
BLOCK_SECONDS = 0.02
LEAD_SECONDS = 0.35  # head start that rides out internet jitter


@dataclass
class TxSettings:
    frequency: float = 145_500_000.0
    mode: str = "NFM"
    bandwidth: float = 12_500.0
    power_dbfs: float = -20.0
    duration: float = 0.0  # seconds, 0 = until stopped
    source: str = "tone"
    tone_hz: float = 1000.0
    tone2_hz: float = 0.0  # second tone (two-tone test) when > 0
    morse_text: str = "CQ CQ DE SEETX"
    wpm: float = 18.0
    wav_path: str = ""
    iq_path: str = ""
    iq_rate: float = 48_000.0
    loop: bool = True
    mic_device: int | None = None
    mic_gain: float = 1.0
    preemphasis_us: float = 75.0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "TxSettings":
        """Build from a preset, ignoring unknown keys and rejecting wrong types."""
        settings = cls()
        for field in fields(cls):
            if field.name not in data:
                continue
            value, default = data[field.name], getattr(settings, field.name)
            if field.name == "mic_device":
                ok = value is None or isinstance(value, int)
            elif isinstance(default, bool):
                ok = isinstance(value, bool)
            elif isinstance(default, float):
                ok = isinstance(value, (int, float)) and not isinstance(value, bool)
                value = float(value) if ok else value
            else:
                ok = isinstance(value, str)
            if not ok:
                raise ValueError(f"Invalid value for {field.name!r}")
            setattr(settings, field.name, value)
        return settings

    def validate(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"Unknown mode {self.mode}")
        if not COVERAGE_MIN_HZ <= self.frequency <= COVERAGE_MAX_HZ:
            raise ValueError("Frequency must be between 100 kHz and 1.75 GHz")
        if self.mode != "RAW" and self.bandwidth not in BANDWIDTHS[self.mode]:
            raise ValueError(f"Unsupported bandwidth for {self.mode}")
        if self.source not in SOURCES:
            raise ValueError(f"Unknown source {self.source}")
        if (self.mode == "RAW") != (self.source == "iqfile"):
            raise ValueError("Raw IQ mode and the IQ file source go together")
        if self.mode == "CW" and self.source not in ("morse", "tone"):
            raise ValueError("CW needs the Morse source (or Tone for a steady carrier)")
        if self.mode == "RAW" and not MIN_CHANNEL_RATE <= self.iq_rate <= MAX_CHANNEL_RATE:
            raise ValueError("IQ sample rate must be 8 kHz to 2.4 MHz")


def build_chain(s: TxSettings):
    """Return (source, modulator). Source blocks are at 48 kHz, or the IQ rate for RAW."""
    s.validate()
    if s.mode == "RAW":
        rate, iq = audio_input.load_iq_file(s.iq_path, s.iq_rate)
        if not MIN_CHANNEL_RATE <= rate <= MAX_CHANNEL_RATE:
            raise ValueError("IQ sample rate must be 8 kHz to 2.4 MHz")
        return audio_input.ArraySource(iq, s.loop), create_modulator("RAW", s.bandwidth,
                                                                     raw_rate=rate)
    modulator = create_modulator(s.mode, s.bandwidth, preemphasis_us=s.preemphasis_us)
    if s.mode == "CW" and s.source == "tone":
        source = audio_input.ArraySource(np.ones(AUDIO_RATE, dtype=np.float32), True)
    elif s.source == "tone":
        tones = [s.tone_hz] + ([s.tone2_hz] if s.tone2_hz > 0 else [])
        source = iq_generator.ToneSource(tones)
    elif s.source == "morse":
        env = iq_generator.morse_envelope(s.morse_text, s.wpm)
        if s.mode != "CW":  # keyed audio tone
            t = np.arange(len(env)) / AUDIO_RATE
            env = (0.8 * env * np.sin(2 * np.pi * s.tone_hz * t)).astype(np.float32)
        source = audio_input.ArraySource(env, s.loop)
    elif s.source == "wav":
        source = audio_input.ArraySource(audio_input.load_wav_audio(s.wav_path), s.loop)
    else:
        source = audio_input.MicrophoneSource(s.mic_device, s.mic_gain)
    return source, modulator


class Transmitter(threading.Thread):
    """One virtual transmission. Callbacks are invoked from this thread."""

    def __init__(self, connection, settings: TxSettings, on_finished=None, on_block=None,
                 monitor=None):
        super().__init__(daemon=True, name="seetx-tx")
        self.connection = connection
        self.settings = TxSettings.from_dict(settings.to_dict())
        self.on_finished, self.on_block, self.monitor = on_finished, on_block, monitor
        self.tx_id: int | None = None
        self._halt = threading.Event()
        self.source, self.modulator = build_chain(self.settings)  # fail early, in the caller

    def stop(self) -> None:
        self._halt.set()

    def update(self, **changes) -> None:
        """Change frequency or power while transmitting."""
        for key, value in changes.items():
            setattr(self.settings, key, value)
        if self.tx_id is not None:
            self.connection.request("tx_update", tx_id=self.tx_id, **changes)

    def run(self) -> None:
        error = None
        try:
            self._run()
        except Exception as exc:
            log.error("Transmission failed: %s", exc)
            error = str(exc)
        finally:
            self.source.close()
            if self.tx_id is not None:
                try:
                    # A natural end lets the server play out what is still buffered.
                    self.connection.request("tx_stop", tx_id=self.tx_id,
                                            drain=not self._halt.is_set() and error is None)
                except Exception as exc:
                    log.debug("tx_stop failed: %s", exc)
            if self.on_finished:
                self.on_finished(self, error)

    def _run(self) -> None:
        s, mod = self.settings, self.modulator
        rate = mod.channel_rate
        source_rate = rate if s.mode == "RAW" else AUDIO_RATE
        block = max(1, int(round(source_rate * BLOCK_SECONDS)))
        reply = self.connection.request(
            "tx_start", frequency=s.frequency, mode=s.mode,
            # A WAV IQ file carries its own rate, which is then the occupied width.
            bandwidth=rate if s.mode == "RAW" else s.bandwidth,
            power_dbfs=s.power_dbfs, channel_rate=rate, duration=s.duration)
        self.tx_id = reply["tx_id"]
        live = s.source == "mic"
        start = time.monotonic()
        sent = 0.0
        while not self._halt.is_set():
            if s.duration and sent >= s.duration:
                break
            audio = self.source.read(block)
            if len(audio) == 0:
                break
            iq = mod.process(audio)
            self.connection.send_iq(self.tx_id, iq)
            sent += len(audio) / source_rate
            if self.monitor is not None and s.mode != "RAW":
                self.monitor.write(audio)
            if self.on_block:
                self.on_block(self, audio, iq, rate, sent)
            if not live:  # the microphone is already paced by the sound card
                delay = start + sent - LEAD_SECONDS - time.monotonic()
                if delay > 0:
                    self._halt.wait(delay)
