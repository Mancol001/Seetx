# Seetx

**Software-Defined Emulated Transmitter**: a completely virtual radio environment, written in
Python. Create transmissions in the Seetx client and receive them in
[SDR++](https://github.com/AlexandreRouma/SDRPlusPlus), as if it were connected to a real SDR.

> **Seetx never transmits RF.** It uses only network sockets, files and your sound card.
> It does not access any radio hardware.

## How it works

Seetx has three parts:

| Part | Role |
|---|---|
| `client.py` | The transmitter: turns audio into a radio signal |
| `server.py` | The airwaves: combines every signal into one virtual band |
| SDR++ | The receiver: tunes, shows the waterfall and plays the audio |

```
 CLIENT                         SERVER                              SDR++
 audio source                   buffer for each transmitter
   -> modulator                   -> convert to the band's sample rate
   -> IQ samples  --port 5260-->  -> shift to its frequency
                                  -> apply power and attenuation
                                  -> add noise and interference
                                  -> mix          --port 5259-->    spectrum, demodulation, audio
                                <------------- tune / play / stop --
```

### What is IQ?

IQ data describes a radio signal as a stream of complex numbers, capturing both its
strength and its phase. It is what an SDR receiver normally hands to its software. Seetx
calculates these numbers instead of picking them up from an antenna.

### 1. The client creates a signal

The client takes audio from the chosen source and **modulates** it:

- **AM** changes the strength of the carrier.
- **FM** changes its frequency.
- **USB / LSB** keep only the upper or lower sideband, with no carrier.
- **CW** switches the carrier on and off in Morse code.
- **Raw IQ** sends the samples from a file without modulating them.

The result is centred on 0 Hz (*baseband*). It is sent to the server in small blocks at
real-time speed, along with the frequency, mode, bandwidth and power.

### 2. The server builds the virtual band

Every 20 ms the server produces the next slice of the band:

1. It takes the next samples from each transmitter's buffer.
2. It resamples them to the band's sample rate.
3. It shifts each signal by the difference between its frequency and the receiver's tuned
   frequency.
4. It scales each one by its power and the attenuation.
5. It adds them together with background noise and any interference.

For example, with SDR++ tuned to 145.500 MHz, a transmitter on 145.525 MHz is placed
25 kHz above the centre. Signals outside the visible span are left out.

Short buffers smooth out network delays, so audio arrives a fraction of a second late.

### 3. SDR++ receives it

The server speaks the **SDR++ Server protocol**, so SDR++ treats it like a remote radio.
When you tune, SDR++ tells the server the new centre frequency, and the server renders
that part of the band. All demodulation happens in SDR++.

Each connected SDR++ has its own tuning, so several people can listen to different
frequencies at once. The sample rate, noise and interference are shared by everyone.

## Features

- **Modes:** AM, narrow FM, wide FM (mono), USB, LSB, CW and raw IQ
- **Sources:** microphone, WAV file, one or two test tones, Morse code, IQ file
- **Virtual band:** 100 kHz to 1.75 GHz, with up to 16 simultaneous transmitters
- **Conditions:** noise floor, attenuation, frequency offset and interference
- **Many listeners:** each SDR++ tunes independently
- **No plugin needed:** works with SDR++'s built-in **SDR++ Server** source
- **Presets:** built-in profiles, plus your own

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

## SDR++ modes

| Client signal type | SDR++ mode | Note |
|---|---|---|
| FM (narrow) | NFM | |
| FM (wide, broadcast) | WFM | Match de-emphasis to the client's pre-emphasis |
| AM | AM | |
| USB / LSB | USB / LSB | Tune exactly to the frequency |
| CW (Morse) | CW | |
| Raw IQ | Depends on the file | |

## Security

- **Anyone who can reach the SDR++ port can listen**, including to your microphone. The
  SDR++ Server protocol has no password.
- The password protects transmitting and server settings. Anyone who has it can change both.
- Seetx does not encrypt its traffic.

## Installation

_To be added._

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
