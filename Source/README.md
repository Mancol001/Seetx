# Seetx - Software-Defined Emulated Transmitter

A completely virtual radio environment. `client.py` creates transmissions, `server.py`
mixes them into one IQ stream, and **SDR++** receives them with its built-in
**SDR++ Server** source.

**Seetx never transmits RF.** It opens only TCP sockets, files and (optionally) your sound
card. It imports no SDR or radio-hardware library.

## Requirements

- Python 3.11 or newer
- [SDR++](https://github.com/AlexandreRouma/SDRPlusPlus) (any build that includes the
  `sdrpp_server_source` module, which standard builds do). No plugin or custom module is needed.

## Windows 10/11 setup

1. Install Python 3.11+ from python.org and tick **Add python.exe to PATH**.
2. In PowerShell, inside the `Seetx` folder:

   ```powershell
   py -3 -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```
3. Terminal 1: `.venv\Scripts\python server.py`
4. Terminal 2: `.venv\Scripts\python client.py`
5. Download SDR++ from its GitHub releases page, extract it and run `sdrpp.exe`.

If Windows Firewall asks, you do not need to allow public-network access: Seetx listens on
`127.0.0.1` only. The `sounddevice` wheel for Windows includes PortAudio.

## Linux setup

Debian/Ubuntu (adapt for other distributions):

```bash
sudo apt install python3-venv libportaudio2 libxcb-cursor0
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python server.py        # terminal 1
.venv/bin/python client.py        # terminal 2
```

Install SDR++ from its GitHub releases page, your distribution, or build it from source.

## Connect SDR++

1. Start `server.py`.
2. In SDR++, open **Source** and choose **SDR++ Server** (not "Network" or "RTL-TCP").
3. Host `localhost`, port `5259`, press **Connect**.
4. Optional: set **Sample type** to **Float32** (SDR++ defaults to Int16).
5. Press **Play**, then tune near the frequency you set in the client.

| client.py mode | SDR++ radio mode | Notes |
|---|---|---|
| NFM | NFM | 12.5 kHz bandwidth: 2.5 kHz deviation; 25 kHz: 5 kHz |
| WFM | WFM | Mono. Match De-emphasis to the client's pre-emphasis (75 or 50 us) |
| AM | AM | 80 % modulation depth |
| USB / LSB | USB / LSB | Tune exactly to the frequency (suppressed carrier) |
| CW | CW | The carrier is on the tuned frequency; SDR++ adds its own pitch |
| Raw IQ | whatever fits the file | |

Notes:

- **Compression** in SDR++ may be on or off. Seetx always sends uncompressed IQ.
- Up to 8 SDR++ receivers can connect (4 with `--public`); each tunes independently.
- After changing the sample rate while SDR++ is playing, SDR++ may move its VFO. Retune.

## Using the client

The window is one column, used from top to bottom:

1. **Server:** address, port, password if needed, Connect.
2. **Transmission setup:** frequency (type it or use the arrows), signal type, power, presets.
3. **Audio source:** microphone, WAV file, test tone, Morse or IQ file.
4. **Start Transmission.** *Keep this on air and set up another* leaves it running and frees
   the controls for a second signal.
5. **On air now:** stop any of your transmissions.

Bandwidth, duration, noise, interference, sample rate and the transmit graphs are in the
closed sections at the bottom. Frequency and power change live; signal type and source apply
at the next start. Built-in presets are in `assets/presets/`; yours are saved in
`~/.seetx/presets/`.

Levels are digital (dBFS), not watts. TX power is the signal's peak amplitude. Noise floor is
the total noise power over the whole span, so SDR++'s spectrum shows it much lower per bin.

## Server options

```
python server.py [--lan] [--public] [--password TEXT] [--max-listeners 8]
                 [--samplerate 1000000] [--int8] [--noise -70]
                 [--sdrpp-port 5259] [--control-port 5260] [--host ADDRESS] [-v]
```

Sample rates: 250k, 500k, 1M (default), 1.2M, 2M, 2.4M.

## Other devices

Several SDR++ receivers can connect at once, and each tunes on its own. SDR++ runs on
Windows, Linux, macOS and Android. `client.py` is a desktop program (PyQt6), not a phone app.

### Same home network

```
python server.py --lan
```

The server prints its address (for example `192.168.1.20`) and a password. On the other
device use that host in SDR++ (port 5259), or in client.py (port 5260) with the password.
On Windows allow Python on **Private** networks when the firewall asks. On Linux with ufw:
`sudo ufw allow 5259,5260/tcp`. You can set your own password with `--password` or the
`SEETX_PASSWORD` environment variable (at least 8 characters).

### Over the internet without giving out your IP

See [docs/PUBLIC_ACCESS.md](docs/PUBLIC_ACCESS.md).

## Security

- **client.py (transmitting, settings)** needs the password whenever you use `--lan`,
  `--public` or `--password`. The password is never sent as text.
- **SDR++ (listening) has no password.** The SDR++ Server protocol has none, so anyone who
  can reach port 5259 can hear everything, including your microphone.
- Traffic is not encrypted.
- Anyone with the password can also change the noise, interference and sample rate.

## Performance

CPU seconds needed to produce one second of IQ (one core of a 2.1 GHz Xeon, NFM signals;
above 1.0 cannot run in real time):

| Sample rate | 1 signal | 5 signals |
|---|---|---|
| 250 kS/s | 0.02 | 0.10 |
| 1 MS/s | 0.09 | 0.31 |
| 2.4 MS/s | 0.20 | 0.85 |

Each extra receiver adds load (see docs/TESTING.md). If the server logs "CPU cannot keep up", lower the sample rate or stop some signals.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests
```

See [docs/TESTING.md](docs/TESTING.md) for what was verified and what was not, and
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design.

## Limitations

- WFM is mono (no stereo pilot, no RDS).
- Coverage is 100 kHz to 1.75 GHz. Near 100 kHz the span extends below 0 Hz, which is
  meaningless for a real receiver but harmless here.
- At most 16 transmitters and 16 interferers.
- WAV and IQ files are loaded into memory (512 MB maximum).
- No propagation model (fading, multipath, distance).
