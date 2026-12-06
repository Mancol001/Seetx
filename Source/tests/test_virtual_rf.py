import numpy as np
import pytest

from core.resampler import Resampler
from core.signal_mixer import SignalMixer
from core.virtual_channel import SampleBuffer
from helpers import peak_hz, power_at

CENTER = 145_000_000.0


def mixer(rate=1_000_000, noise=-120):
    m = SignalMixer(rate, seed=1)
    m.set_center(CENTER)
    m.set_environment(noise_dbfs=noise)
    return m


def carrier(m, offset, power=-20, rate=48_000, seconds=1.0, **kw):
    i = m.add_transmitter(frequency=CENTER + offset, mode="CW", bandwidth=200,
                          power_dbfs=power, channel_rate=rate, **kw)
    m.feed(i, np.ones(int(rate * seconds), np.complex64))
    return i


def capture(m, blocks=10):
    n = int(m.output_rate // 50)
    return np.concatenate([m.generate(n) for _ in range(blocks)])


@pytest.mark.parametrize("src,dst", [(48_000, 1_000_000), (48_000, 2_400_000),
                                     (240_000, 250_000), (1_000_000, 250_000)])
def test_resampler_is_clean_and_continuous(src, dst):
    n = np.arange(int(src * 0.3))
    x = np.exp(2j * np.pi * 3000 * n / src).astype(np.complex64)
    pos = [0]

    def pull(k):
        out = x[pos[0]:pos[0] + k]
        pos[0] += k
        assert len(out) == k
        return out

    r = Resampler(src, dst)
    y = np.concatenate([r.process(1999, pull) for _ in range(20)])[4000:]
    assert peak_hz(y, dst) == pytest.approx(3000, abs=dst / len(y) * 2)
    assert np.mean(np.abs(y)) == pytest.approx(1.0, rel=0.02)
    # a single frequency: consecutive samples rotate by a constant angle
    step = np.angle(y[1:] * np.conj(y[:-1]))
    assert np.max(np.abs(step - 2 * np.pi * 3000 / dst)) < 0.01
    assert pos[0] == pytest.approx(20 * 1999 * src / dst, abs=2 * r.taps_per_phase)


def test_signals_appear_at_correct_offsets_and_levels():
    m = mixer()
    carrier(m, 100_000, -20)
    carrier(m, -250_000, -40)
    x = capture(m, 20)[100_000:]
    assert peak_hz(x, 1e6) == pytest.approx(100_000, abs=5)
    assert 10 * np.log10(power_at(x, 1e6, 100_000) / power_at(x, 1e6, -250_000)) == \
        pytest.approx(20, abs=0.3)


def test_retune_offset_and_attenuation():
    m = mixer()
    carrier(m, 100_000, -20, offset_hz=500)
    m.set_center(CENTER + 150_000)
    x = capture(m, 20)[100_000:]
    assert peak_hz(x, 1e6) == pytest.approx(-49_500, abs=5)
    before = np.mean(np.abs(x) ** 2)
    m.set_environment(attenuation_db=10)
    after = np.mean(np.abs(capture(m, 5)) ** 2)
    assert 10 * np.log10(before / after) == pytest.approx(10, abs=0.2)


def test_noise_floor_level():
    m = mixer(noise=-50)
    assert 10 * np.log10(np.mean(np.abs(capture(m)) ** 2)) == pytest.approx(-50, abs=0.1)


def test_out_of_span_signal_does_not_alias():
    m = mixer()
    carrier(m, 700_000)
    assert np.max(np.abs(capture(m))) < 1e-4


def test_wideband_signal_straddling_edge_does_not_wrap():
    m = mixer(250_000)
    rate = 240_000
    i = m.add_transmitter(frequency=CENTER + 150_000, mode="RAW", bandwidth=200_000,
                          power_dbfs=-10, channel_rate=rate)
    noise = np.random.default_rng(2).standard_normal(2 * rate).view(np.complex128) * 0.2
    m.feed(i, noise.astype(np.complex64))
    x = capture(m, 30)[25_000:]
    inside = power_at(x, 250_000, 90_000, 20_000)
    wrapped = power_at(x, 250_000, -90_000, 20_000)
    assert 10 * np.log10(inside / wrapped) > 40


def test_interference_and_coverage_limits():
    m = mixer()
    m.add_interferer(kind="carrier", frequency=CENTER + 20_000, power_dbfs=-30)
    for kind in ("noise", "pulse", "sweep"):
        m.add_interferer(kind=kind, frequency=CENTER - 200_000, power_dbfs=-60)
    assert peak_hz(capture(m), 1e6) == pytest.approx(20_000, abs=10)
    for bad in (50_000, 2e9):
        with pytest.raises(ValueError):
            m.add_transmitter(frequency=bad, mode="AM", bandwidth=6000, power_dbfs=-10,
                              channel_rate=48_000)


def test_buffer_prefill_underrun_and_drain():
    b = SampleBuffer(100, 10)
    b.write(np.ones(5, np.complex64))
    assert not b.read(5).any()  # still filling
    b.write(np.ones(200, np.complex64))
    assert len(b) == 100 and b.dropped == 105
    assert b.read(100).all()
    b.read(1)
    assert b.underruns == 1
    b.close()
    assert b.drained


def test_duration_and_drain_remove_transmitters():
    m = mixer()
    carrier(m, 0, duration=0.1)
    a = carrier(m, 0, seconds=0.1)
    m.remove_transmitter(a, drain=True)
    for _ in range(40):
        m.generate(20_000, render=False)
    assert not m.transmitters
