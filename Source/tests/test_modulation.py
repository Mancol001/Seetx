import numpy as np
import pytest

from core.iq_generator import ToneSource, morse_code, morse_envelope
from core.modulation import create_modulator
from helpers import peak_hz, power_at


def run(mod, audio, block=960):
    return np.concatenate([mod.process(audio[i:i + block]) for i in range(0, len(audio), block)])


def tone(hz=1000.0, seconds=1.0):
    return ToneSource([hz]).read(int(48_000 * seconds))


def test_am_envelope_carries_audio():
    y = run(create_modulator("AM", 10_000), tone())[4800:]
    assert np.max(np.abs(y)) <= 1.0001
    env = np.abs(y) - np.mean(np.abs(y))
    assert abs(peak_hz(env, 48_000)) == pytest.approx(1000, abs=3)


@pytest.mark.parametrize("mode,bw,deviation", [("NFM", 12_500, 2500), ("NFM", 25_000, 5000),
                                               ("WFM", 200_000, 75_000)])
def test_fm_discriminator_recovers_tone(mode, bw, deviation):
    mod = create_modulator(mode, bw, preemphasis_us=0)
    y = run(mod, tone())
    y = y[mod.channel_rate // 10:]
    freq = np.angle(y[1:] * np.conj(y[:-1])) * mod.channel_rate / (2 * np.pi)
    assert np.max(np.abs(freq)) == pytest.approx(0.8 * deviation, rel=0.03)
    assert abs(peak_hz(freq - freq.mean(), mod.channel_rate)) == pytest.approx(1000, abs=3)


@pytest.mark.parametrize("mode,sign", [("USB", 1), ("LSB", -1)])
def test_ssb_has_one_sideband(mode, sign):
    y = run(create_modulator(mode, 2700), tone(1000))[4800:]
    assert peak_hz(y, 48_000) == pytest.approx(sign * 1000, abs=3)
    rejection = 10 * np.log10(power_at(y, 48_000, sign * 1000, 100) /
                              power_at(y, 48_000, -sign * 1000, 100))
    assert rejection > 50


def test_block_boundaries_do_not_matter():
    audio = tone(700, 0.2)
    for mode, bw in (("AM", 6000), ("NFM", 12_500), ("USB", 2700), ("WFM", 200_000)):
        whole = create_modulator(mode, bw).process(audio)
        split = run(create_modulator(mode, bw), audio, 333)
        np.testing.assert_allclose(whole, split, atol=1e-5)


def test_morse():
    assert morse_code("SOS k") == "... --- ... / -.-"
    env = morse_envelope("E", wpm=12)
    assert len(env) == 8 * 4800  # one dot plus a 7-unit gap, 100 ms units
    assert env[2400] == pytest.approx(1.0) and env[-1000] == 0
    with pytest.raises(ValueError):
        morse_envelope("###")
