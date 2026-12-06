# Seetx architecture

```
 client.py (PyQt6)                          server.py (headless)                 SDR++
 ----------------                           --------------------                 -----
 source (tone/Morse/WAV/mic/IQ)
   -> core/modulation.py
   -> complex64 baseband  == TCP 5260 ==>  jitter buffer per transmitter
 commands (JSON)                             -> resample to span rate
                                             -> shift to (tx freq - SDR++ centre)
                                             -> gain, sum, interference, noise
                                             -> network/iq_stream.py == TCP 5259 ==> "SDR++ Server" source
                                           <-- tune / start / stop / sample type --
```

## Why the SDR++ Server protocol

SDR++ cannot use an arbitrary IQ socket as a tunable receiver. The options were checked
against SDR++'s source (commit `bad387c`):

| Option | Result |
|---|---|
| **SDR++ Server protocol** (chosen) | Built into SDR++; sends tuning to the server; supports float32; server sets the sample rate |
| RTL-TCP | Tunable, but 8-bit samples only |
| Network source | Raw stream; does not tell the sender where SDR++ is tuned |
| Custom C++ module | Would need building and maintaining against each SDR++ version |

The protocol has no formal specification. It was implemented from
`core/src/server_protocol.h`, `core/src/server.cpp` and
`source_modules/sdrpp_server_source/`. A future SDR++ release could change it.

Packet: `u32 type, u32 size (including header), payload`, little endian.

| From SDR++ | Seetx reaction |
|---|---|
| GET_UI / UI_ACTION | ACK with two text lines shown in SDR++'s source menu |
| START / STOP | start or stop rendering for that receiver |
| SET_FREQUENCY (f64) | move the span centre, ACK |
| SET_SAMPLE_TYPE | Int8, Int16 or Float32 output |
| SET_COMPRESSION | accepted; uncompressed packets are sent |

Seetx sends SET_SAMPLERATE (f64) on connect, start and change, and BASEBAND packets:
`u16 0, u16 sample type, f32 scaler, interleaved I/Q`.

SDR++ sends SET_FREQUENCY *before* it starts waiting for the ACK, so an instant ACK can be
lost and freeze its UI for 10 seconds. Seetx delays that ACK by 20 ms.

## Control protocol (client <-> server)

Frame: `"STX1", u8 type, u32 length, payload`.
Type 1 is a JSON object; type 2 is `u32 tx_id` followed by complex64 samples (no reply).

Commands: `hello`, `tx_start`, `tx_update`, `tx_stop`, `set_environment`, `set_samplerate`,
`add_interferer`, `clear_interferers`, `status`. Replies are `{"ok": true, ...}` or
`{"ok": false, "error": "..."}`.

Login: `hello` (version 2). If a password is set the server replies with a random
`challenge`, and the client answers `auth` with HMAC-SHA256(password, challenge). Before
login the server reads at most 1 KiB per frame, accepts no IQ and times out after 10 s.

## Several receivers

Each SDR++ session has its own tuning, sample type, send queue and filter state. Every 20 ms
each audible signal is generated once, then shifted into each receiver's span. Sample rate,
noise, interference and attenuation are shared. A receiver that stays stalled is dropped.
`--int8` / `--public` override the sample type chosen in SDR++ (SDR++ reads the type from
each packet).

A client can change only its own transmitters, and they are removed when it disconnects.

## Modules

| File | Role |
|---|---|
| `core/modulation.py` | Stateful AM, NFM, WFM, SSB, CW and raw modulators |
| `core/transmitter.py` | Settings, validation and the real-time TX thread |
| `core/iq_generator.py` | Tones, Morse keying, interference |
| `core/audio_input.py` | WAV, IQ files, microphone, local playback |
| `core/resampler.py` | Streaming polyphase arbitrary-ratio resampler |
| `core/virtual_channel.py` | Per-emitter buffer, tuning and span-edge filtering |
| `core/signal_mixer.py` | The environment and its limits |
| `core/presets.py` | Preset files |
| `network/protocol.py`, `client_connection.py` | Control link |
| `network/control_server.py` | Server side of the control link |
| `network/iq_stream.py` | SDR++ Server protocol |
| `ui/` | Theme, frequency display, transmit monitor |

## Threads

- **Server:** one engine thread (20 ms blocks on a monotonic clock), accept threads, one
  thread per control client, and reader and writer threads for SDR++. The mixer is guarded
  by a lock; each jitter buffer has its own.
- **Client:** the GUI thread, one worker for blocking server requests, one thread per active
  transmission. Results return to the GUI through Qt signals.

## Timing and buffering

The client runs about 350 ms ahead of real time. Each server buffer waits for 150 ms before
playing and holds at most 2 s. If SDR++ falls behind, the oldest of about 0.5 s of queued
IQ is dropped. Transmitters keep advancing when SDR++ is stopped, as on a real band.

The microphone is clocked by the sound card and the server by the system clock, so very
long microphone sessions can eventually drift into a short gap or dropped samples.
