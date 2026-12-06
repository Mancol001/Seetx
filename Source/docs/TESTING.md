# What has been tested

## Automated (`python -m pytest tests`, 41 tests)

Passed on Linux with Python 3.13 (the earlier 36-test version also passed on 3.11).

- Modulation: AM envelope, FM deviation, SSB sideband rejection over 50 dB, Morse timing,
  independence from block size.
- Virtual RF: resampler accuracy, signal offsets and levels, noise level, attenuation,
  retuning, no aliasing at the span edge, interference, duration limits.
- Networking: control commands and errors, ownership, disconnect cleanup, garbage input,
  the SDR++ protocol in Int8/Int16/Float32 (with an imitation client).
- GUI (offscreen): TX on/off, hold, live tuning, duration, presets, file sources,
  server loss.

## Manual, with real SDR++

SDR++ built from commit `bad387c032d7299b6927a0c462cf98eaedaba835` on Ubuntu 24.04, run on a
virtual display with its audio output recorded. Each result is the strongest frequency in
SDR++'s demodulated audio.

| Sent | SDR++ mode | Heard |
|---|---|---|
| WFM, 1000 Hz tone, 100.000 MHz | WFM | 1000 Hz |
| NFM, 700 Hz, 100.200 MHz | NFM | 700 Hz |
| AM, 1500 Hz, 99.750 MHz | AM | 1500 Hz |
| USB, 900 Hz, 99.650 MHz | USB | 900 Hz |
| LSB, 1200 Hz, 7.100 MHz | LSB | 1200 Hz |
| CW Morse, 100.350 MHz | CW | 800 Hz (SDR++'s CW pitch) |
| NFM, 1750 Hz, 433.5 MHz | NFM | 1750 Hz |
| Microphone (virtual device playing 1300 Hz) | NFM | 1300 Hz |
| WAV file, 600 Hz | AM | 600 Hz |
| Raw IQ file, +1100 Hz | USB | 1100 Hz |
| Morse as 800 Hz tone, 12 WPM | NFM | dots 110 ms, dashes 310 ms (nominal 100 / 300) |

Also checked in real SDR++: connect, play, tuning, five simultaneous signals on spectrum and
waterfall, Int16 and Float32, compression ticked, live changes to 2.4 MS/s, 250 kS/s and
1 MS/s (retuning afterwards), and noise and sweep interference on the waterfall.

## Network update

- Real SDR++ (same build): two instances at once, each through a local `bore` 0.6.0 relay,
  tuned to 145.5 and 433.5 MHz. Both demodulated tones (700 and 1200 Hz) were present in the
  recorded audio in equal share. The password-protected control connection also went through
  the relay.
- Automated: independent tuning, receiver limit, forced 8-bit, password accept/reject,
  client window password box.

Load, as CPU seconds per second of IQ (5 signals, 8-bit, one 2.1 GHz Xeon core):

| Sample rate | 4 receivers | 8 receivers |
|---|---|---|
| 250 kS/s | 0.15 | 0.24 |
| 1 MS/s | 0.56 | 0.85 |

The other real-SDR++ results above were recorded before the network and window changes.

## Not tested

- The public `bore.pub` relay, any real internet or Wi-Fi link, and a second physical device.
- Android SDR++.

- **Windows 10/11** (SDR++, client or server).
- A physical microphone, speakers or headphones; virtual PulseAudio devices were used.
- Int8 in real SDR++ (only with the imitation client).
- Official SDR++ release binaries and other SDR++ versions.
- Sessions longer than a few minutes.
- Audio quality by ear, including real speech and music.
