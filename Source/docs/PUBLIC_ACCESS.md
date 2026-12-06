# Public access without giving out your IP

A **tunnel** program on your computer makes an outgoing connection to a relay. Other people
connect to the relay's address, and the relay passes the data to you. You open **no router
port**, and visitors see the relay's address instead of yours.

This guide uses [bore](https://github.com/ekzhang/bore) with its public relay `bore.pub`:
free, open source, no account.

## Steps

1. Download bore from <https://github.com/ekzhang/bore/releases>.
   Windows: the `x86_64-pc-windows-msvc` zip. Linux: the `x86_64-unknown-linux-musl` archive.
   Unpack it into any folder.
2. Terminal 1, the server:

   ```
   python server.py --public
   ```

   Note the password it prints (or choose one with `--password`).
3. Terminal 2, make the **listening** port public:

   ```
   bore local 5259 --to bore.pub
   ```

   (PowerShell: `.\bore.exe local 5259 --to bore.pub`; Linux: `./bore ...`)
   It prints something like `listening at bore.pub:41234`.
4. Listeners: SDR++ > Source > **SDR++ Server** > host `bore.pub`, port `41234`.
5. On your own computer, run `python client.py` and connect to `127.0.0.1`, port `5260`,
   with the password. You do not go through the tunnel.

**Only if other people should transmit too**, open a third terminal:

```
bore local 5260 --to bore.pub
```

They enter `bore.pub`, the printed port and your password in client.py.

The port changes every time bore restarts. `--port 25259` asks for a fixed one; bore fails
if someone else is using it.

## What this protects, and what it does not

- Visitors connect to `bore.pub`, so they do not get your home IP from the connection.
- **The relay operator does see your IP.** No tunnel can avoid that.
- Do not give out other things that identify your connection, and do not also forward ports
  on your router.
- Traffic is **not encrypted**.
- **Anyone who finds the port can listen**, not only people you told. Strangers scan public
  ports. Do not say anything private into the microphone.
- Share the password only with people you trust, and stop bore when you are finished.
- `bore.pub` is a free shared service with no uptime promise.

## Bandwidth

`--public` uses 250 kS/s and 8-bit IQ. Each listener then needs about **4 Mbit/s of your
upload**: 4 listeners (the default limit) need about 16 Mbit/s. A higher sample rate
multiplies this (1 MS/s: 16 Mbit/s per listener). If audio stutters, lower
`--max-listeners` or check your upload speed.

The visible span is 250 kHz, so listeners must tune close to your frequency.

## Other options

| Option | Notes |
|---|---|
| [Tailscale](https://tailscale.com) | Private encrypted network, nothing public. Free plan up to 6 users. Everyone must install it. Direct connections can reveal your public IP to the people you invite |
| [Pinggy](https://pinggy.io/docs/tcp_tunnels/) | `ssh -p 443 -R0:localhost:5259 tcp@free.pinggy.io`. Free tunnels end after 60 minutes. Not tested with Seetx |
| ngrok | Raw TCP needs a payment card on the account, and the free plan has 1 GB a month: about half an hour for one listener at 4 Mbit/s |
| A rented server (VPS) | Run `server.py --public --host 0.0.0.0` there. Your home address is never involved in serving listeners |

Service limits change; check each provider's current terms.
