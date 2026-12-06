import numpy as np


def peak_hz(x, rate):
    spectrum = np.abs(np.fft.fft(x * np.hanning(len(x))))
    return float(np.fft.fftfreq(len(x), 1 / rate)[int(np.argmax(spectrum))])


def power_at(x, rate, hz, width=2000.0):
    spectrum = np.abs(np.fft.fft(x * np.blackman(len(x)))) ** 2
    freqs = np.fft.fftfreq(len(x), 1 / rate)
    return float(spectrum[np.abs(freqs - hz) <= width].sum() / len(x) ** 2)
