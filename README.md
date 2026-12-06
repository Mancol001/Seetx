# Seetx

**Software-Defined Emulated Transmitter**: a completely virtual radio environment, written in
Python. Create transmissions in the Seetx client and receive them in
[SDR++](https://github.com/AlexandreRouma/SDRPlusPlus), as if it were connected to a real SDR.

> **Seetx never transmits RF.** It uses only network sockets, files and your sound card.
> It does not access any radio hardware.

```
client.py  ──audio / IQ──▶  server.py  ──SDR++ Server protocol──▶  SDR++
(transmit)                  (virtual RF)                           (receive)
```

## Features

- **Modes:** AM, narrow FM, wide FM (mono), USB, LSB, CW and raw IQ
- **Sources:** microphone, WAV file, one or two test tones, Morse code, IQ file
- **Virtual band:** 100 kHz to 1.75 GHz, with up to 16 simultaneous transmitters
- **Conditions:** noise floor, attenuation, frequency offset and interference
- **Many listeners:** each SDR++ tunes independently
- **No plugin needed:** works with SDR++'s built-in **SDR++ Server** source
- **Presets:** built-in profiles, plus your own

## Requirements

- Python 3.11 or newer
- SDR++

## Installation

### Windows 10/11

Install Python from [python.org](https://www.python.org/downloads/) and tick
**Add python.exe to PATH**. Then, in PowerShell inside the `Seetx` folder:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Use `.venv\Scripts\python` wherever this README says `python`.

### Linux (Debian/Ubuntu)

```bash
sudo apt install python3-venv libportaudio2 libxcb-cursor0
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Quick start

1. Start the server: `python server.py`
2. In a second terminal, start the client: `python client.py`
3. In SDR++, choose Source → **SDR++ Server**, host `localhost`, port `5259`.
   Click **Connect**, then **Play**.
4. Tune SDR++ to the frequency shown in the client.
5. Click **Start Transmission**.

## SDR++ modes

| Client signal type | SDR++ mode | Note |
|---|---|---|
| FM (narrow) | NFM | |
| FM (wide, broadcast) | WFM | Match de-emphasis to the client's pre-emphasis |
| AM | AM | |
| USB / LSB | USB / LSB | Tune exactly to the frequency |
| CW (Morse) | CW | |
| Raw IQ | Depends on the file | |

## Using the client

1. **Server:** enter the address, port and password if needed, then **Connect**.
2. **Transmission setup:** frequency, signal type, power and presets.
3. **Audio source:** choose what to send.
4. **Start Transmission.** To run a second signal, first click
   **Keep this on air and set up another**.
5. **On air now:** stop individual transmissions.

Bandwidth, duration, noise, interference and sample rate are in the collapsed sections at
the bottom. Frequency and power change live; signal type and source apply at the next start.
Power is a digital level (dBFS), not watts. Your presets are saved in `~/.seetx/presets/`.

## Sharing on your home network

```
python server.py --lan
```

The server prints its address and a password. Other devices use that address on port `5259`
(SDR++) or `5260` (client, with the password). Allow Python on private networks if your
firewall asks.

## Public access with NetBird

This lets people listen from anywhere without NetBird, without opening router ports and
without connecting to your home IP. NetBird's Reverse Proxy is in beta.

1. Install [NetBird](https://netbird.io) on the server computer and connect.
2. Find its NetBird IP with `netbird status`. Leave out the `/16` at the end.
3. Start the server on that address:

   ```
   python server.py --public --host 100.x.y.z --max-listeners 8
   ```

4. At [app.netbird.io](https://app.netbird.io), open **Networking → Reverse Proxy →
   Services → Add Service**.
5. Choose **TCP**, enter a subdomain, and add your computer as a **Peer** target on port
   `5259`. Leave **PROXY Protocol** off.
6. Give listeners the service's address and listen port. In SDR++ they use
   Source → **SDR++ Server**.
7. On the server computer, connect your client to the NetBird IP:
   `python client.py --host 100.x.y.z`

**To let others transmit:** add a second TCP service, with a different subdomain, targeting
port `5260`. They run the Seetx client, enter that service's address and port, and need the
server's password. Choose your own with `--password`.

`--public` uses 250 kS/s and 8-bit IQ: about **4 Mbit/s of upload per listener**.
Other ways to share are described in [docs/PUBLIC_ACCESS.md](docs/PUBLIC_ACCESS.md).

## Server options

| Option | Meaning |
|---|---|
| `--lan` | Accept other devices on your network |
| `--public` | Password, 250 kS/s, 8-bit IQ, 4 listeners |
| `--host ADDRESS` | Listen on a specific address |
| `--password TEXT` | Client password, at least 8 characters when shared (or `SEETX_PASSWORD`) |
| `--max-listeners N` | SDR++ receivers allowed, 1 to 32 |
| `--samplerate N` | 250000, 500000, 1000000, 1200000, 2000000 or 2400000 |
| `--int8` | Always send 8-bit IQ |
| `--noise DB` | Noise floor in dBFS (default -70) |
| `--sdrpp-port`, `--control-port` | Change ports 5259 and 5260 |
| `-v` | Detailed logging |

## Security

- **Anyone who can reach the SDR++ port can listen**, including to your microphone. The
  SDR++ Server protocol has no password.
- The password protects transmitting and server settings. Anyone who has it can change both.
- Seetx does not encrypt its traffic.

## Project layout

```
client.py     Desktop interface
server.py     Virtual RF server
core/         Modulation, resampling, mixing, audio input, presets
network/      Client protocol and SDR++ Server protocol
ui/           Interface widgets and theme
assets/       Built-in presets
tests/        Automated tests
docs/         Architecture, public access and testing notes
```

## Testing

```
pip install -r requirements-dev.txt
python -m pytest tests
```

Reception has been checked with real SDR++ on Linux. See [docs/TESTING.md](docs/TESTING.md)
for what was and was not tested, and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the
design.

## Limitations

- Wide FM is mono, without RDS.
- No propagation simulation (fading, multipath, distance).
- WAV and IQ files are limited to 512 MB.
- The SDR++ Server protocol has no formal specification, so a future SDR++ release could
  break compatibility.

## License

No license has been chosen yet.
