# ant-dircon-bridge

**Use your ANT+ smart trainer in apps that can't talk ANT+.**

`ant-dircon-bridge` reads an ANT+ FE-C smart trainer (and an ANT+ heart-rate strap) through a
USB ANT+ stick. It then puts them on your local network as a **Wahoo Direct Connect ("DirCon")**
device. Training apps pair with it under *LAN* / *Direct Connect* as if it were a wired-up
Bluetooth trainer: they see power, cadence, speed and heart rate, and ERG and slope commands go
back to the trainer over ANT+.

[![CI](https://github.com/WouterStemgee/ant-dircon-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/WouterStemgee/ant-dircon-bridge/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

```mermaid
flowchart LR
    subgraph bike["🚲 Pain cave"]
        T["Smart trainer<br/>(ANT+ FE-C)"]
        H["Heart-rate strap<br/>(ANT+)"]
    end
    S["USB ANT+ stick"]
    subgraph computer["💻 Computer"]
        B["<b>ant-dircon-bridge</b><br/>ANT+ ⇄ FTMS translation"]
    end
    subgraph apps["Training apps (same computer or any device on the LAN)"]
        A1["MyWhoosh"]
        A2["Zwift / other apps with<br/>Wahoo Direct Connect"]
    end
    T -- "power, cadence, speed" --> S
    H -- "heart rate" --> S
    S -- "commands: ERG, slope" --> T
    S <--> B
    B <-- "DirCon over TCP<br/>found via mDNS/Bonjour" --> A1
    B <--> A2
```

## Contents

- [Why](#why)
- [What it does](#what-it-does)
- [Requirements](#requirements)
- [Install](#install)
- [Quick start](#quick-start)
- [What you'll see](#what-youll-see)
- [Options](#options)
- [How it works](#how-it-works)
- [Riding in ERG: get the gear right](#riding-in-erg-get-the-gear-right)
- [Troubleshooting](#troubleshooting)
- [Compatibility](#compatibility)
- [Development](#development)
- [Disclaimer](#disclaimer)

## Why

Plenty of smart trainers speak both Bluetooth and ANT+, but some setups can only use one of them well:

- **The app can't open the ANT+ stick.** The Mac App Store build of MyWhoosh, for example, is
  sandboxed with Bluetooth access only, so a USB ANT+ stick is invisible to it, whatever you do.
- **Bluetooth or a phone relay is flaky.** Relaying the trainer through a phone app over Wi-Fi
  adds latency spikes of hundreds of milliseconds. ERG then "jumps all over the place".
- **One Bluetooth connection is already taken.** Many trainers accept one Bluetooth controller
  at a time. ANT+ is a broadcast protocol, so the trainer doesn't care who listens.
- **Everything else in the house is ANT+.** The heart-rate strap, a second computer, a head unit.

The bridge keeps the radio part on ANT+, which is robust and close to the bike. Apps get a plain
network device, the same kind Wahoo's KICKR Direct Connect provides.

## What it does

| | |
|---|---|
| 📡 **Reads ANT+** | Trainer power, cadence and speed (FE-C pages 16 and 25), and heart rate (HRM). |
| 🌐 **Serves DirCon** | Bluetooth GATT services over TCP: Fitness Machine (FTMS), Cycling Power and Heart Rate. Data is pushed once a second, like a real trainer. |
| 🔎 **Shows up in apps by itself** | It advertises `_wahoo-fitness-tnp._tcp` over mDNS/Bonjour, so it appears in the app's LAN / Direct Connect list. |
| 🎯 **ERG, slope and resistance** | It translates FTMS *target power*, *indoor bike simulation* (grade, rolling resistance) and *target resistance* into FE-C pages 49, 51 and 48. |
| ✅ **Confirms every command** | It doesn't send and hope: it asks the trainer for its command-status page (71) and retries until the trainer echoes the exact command back. |
| 🔁 **Recovers** | It holds commands while the trainer is asleep and re-applies the target when the trainer comes back. With `--wait` it survives the stick being unplugged and plugged back in; the network side keeps running meanwhile. |
| 🩺 **Diagnostics** | A status line with live values, an optional radio counter line (messages, misses, collisions, re-searches) and a device scanner. |

### How an ERG command travels

```mermaid
sequenceDiagram
    autonumber
    participant App as Training app
    participant Br as ant-dircon-bridge
    participant Tr as Trainer (ANT+ FE-C)

    App->>Br: DirCon write: FTMS control point "target power 200 W"
    Br-->>App: write OK + indication "success"
    Note over Br: newest request wins (apps ramp targets every second)
    loop until confirmed (max 4 attempts)
        Br->>Tr: page 49 "target power 200 W" (broadcast ×3)
        Br->>Tr: page 70 "send me page 71"
        Tr-->>Br: page 71 "last command: 49, status OK, 200 W"
    end
    Note over Br: log "trainer accepted ERG 200 W"
    loop every 250 ms
        Tr-->>Br: pages 16 / 25 (speed, power, cadence)
    end
    loop every second
        Br-->>App: Indoor Bike Data, Cycling Power, Heart Rate notifications
    end
```

## Requirements

- **A USB ANT+ stick**: Garmin/Dynastream ANT USB-m or ANTUSB2 (USB ids `0fcf:1009` / `0fcf:1008`).
- **An ANT+ FE-C trainer**: most smart trainers from the last ten years (Tacx, Wahoo, Elite,
  Saris, JetBlack, ...). Check that the trainer advertises "ANT+ FE-C", not only "ANT+ power".
- **Python 3.10+** and **libusb**.
- **An app that supports Wahoo Direct Connect / LAN trainers.**
- macOS or Linux. Windows should work with a WinUSB driver for the stick, but nobody has tested it yet.

## Install

1. Install libusb:

   ```bash
   brew install libusb          # macOS (Homebrew)
   sudo apt install libusb-1.0-0  # Debian / Ubuntu / Raspberry Pi OS
   ```

2. Install the bridge. [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/) keep it
   in its own environment:

   ```bash
   uv tool install git+https://github.com/WouterStemgee/ant-dircon-bridge
   # or: pipx install git+https://github.com/WouterStemgee/ant-dircon-bridge
   ```

3. **Linux only:** let your user open the stick without root:

   ```bash
   sudo tee /etc/udev/rules.d/51-ant-stick.rules <<'EOF'
   SUBSYSTEM=="usb", ATTRS{idVendor}=="0fcf", ATTRS{idProduct}=="1008", MODE="0666"
   SUBSYSTEM=="usb", ATTRS{idVendor}=="0fcf", ATTRS{idProduct}=="1009", MODE="0666"
   EOF
   sudo udevadm control --reload-rules && sudo udevadm trigger
   ```

## Quick start

1. **Free the stick.** Quit any program that uses it: Garmin Express, Zwift, TrainerRoad and
   **Logitech G HUB** (its `lghub_agent` takes over ANT+ sticks on macOS).
2. **Find your devices' ids.** Pedal the trainer, wear the strap and run:

   ```bash
   ant-dircon-bridge --scan
   ```

   ```text
   Listening for ANT+ devices for 20 s (pedal the trainer, wear the strap)...
     FE-C trainer   id 12345  (device type 17)
     heart rate     id 54321  (device type 120)
   Found 2 device(s).
   ```

3. **Start the bridge** with your trainer's id, so it never pairs with the neighbour's trainer:

   ```bash
   ant-dircon-bridge --fec-id 12345 --hr-id 54321 --wait
   ```

4. **Pair in the app.** Open the app's pairing screen and pick **"ANT+ Bridge"** under LAN /
   Direct Connect / Wahoo Direct Connect. It is one device that provides all three roles:
   *controllable trainer*, *power source* and *heart rate*.

   ![MyWhoosh's Device Connection screen with power, heart rate, cadence and the controllable
   trainer all connected over LAN to the bridge](docs/images/mywhoosh-device-connection.jpg)

   *MyWhoosh on macOS with every role served by the bridge over LAN (the LAN icon on each tile).
   Here the bridge was started with `--name "Flux ANT Bridge"`.*

> **macOS:** the first time, macOS may ask whether your terminal (or Python) may "find devices on
> your local network". The bridge needs that to announce itself. MyWhoosh may also ask for the same
> permission to find it.

## What you'll see

An example session (ids and addresses changed):

```text
17:16:21 INFO    'ANT+ Bridge' is on the network at 192.168.1.20:36866: pair it in your app under LAN / Direct Connect
17:16:21 INFO    ANT+ stick open; looking for the trainer and heart-rate strap
17:16:22 INFO    ANT+ heart-rate strap found (id 54321)
17:16:23 INFO    ANT+ trainer found (FE-C id 12345)
17:16:41 INFO    app connected from ('192.168.1.20', 60430)
17:16:42 INFO    app: request control
17:17:19 INFO    app: target power 92 W
17:17:21 INFO    trainer accepted ERG 92 W
17:21:23 INFO    trainer ok       127 W   83 rpm   17.6 km/h  HR 132  target ERG 127 W  apps 1
17:21:23 INFO    radio   trainer rx 21 fail 0  |  HR rx 19 fail 1
```

The status line comes every 5 s. `trainer SILENT` means no data has arrived from the trainer for
5 s: it is off, asleep or out of range. Commands are held until it is back.

## Options

| Option | Default | What it does |
|---|---|---|
| `--fec-id ID` | first found | The trainer's ANT+ device id (see `--scan`). |
| `--hr-id ID` | first found | The heart-rate strap's ANT+ id. |
| `--no-hr` | | Don't look for a heart-rate strap. |
| `--name NAME` | `ANT+ Bridge` | The name shown in the app's device list. |
| `--port PORT` | `36866` | TCP port for DirCon. |
| `--ip ADDRESS` | auto | The address to advertise, for machines with several networks. |
| `--wait` | off | Wait for the stick, and start the ANT+ side again if it is unplugged. The network side keeps running. |
| `--status-every S` | `5` | Status line interval in seconds; `0` turns it off. |
| `--radio-stats` | off | Add per-channel radio counters to the status. |
| `--scan [S]` | 20 s | List the ANT+ devices in range, then exit. |
| `-v`, `--verbose` | off | Log every app request. |
| `--ant-debug FILE` | | Write openant's full debug log to `FILE`. |

You can also run it as `python -m ant_dircon_bridge`.

Exit codes: `0` normal stop, `1` no usable stick, `2` the stick was unplugged (without `--wait`).

## How it works

```mermaid
flowchart TB
    subgraph ant["ANT+ side (main thread)"]
        N["openant Node<br/>+ fixes (sync channels, low-priority HR search)"]
        FE["FE-C channel"]
        HR["HR channel"]
        W["Command worker<br/>newest wins · hold while silent · confirm via page 71"]
    end
    subgraph shared["Shared state"]
        ST["Latest readings<br/>power · cadence · speed · HR"]
        C["Controls<br/>last requested target"]
    end
    subgraph net["Network side (asyncio thread)"]
        D["DirCon server<br/>FTMS · Cycling Power · Heart Rate"]
        M["mDNS advertisement"]
        R["Status reporter"]
    end
    FE --> ST
    HR --> ST
    ST --> D
    ST --> R
    D -- "control point writes" --> C
    C --> W
    W -- "pages 48 / 49 / 51" --> FE
    N --- FE
    N --- HR
```

The network side starts once and stays up. The ANT+ side can come and go (with `--wait`) without
apps noticing more than a short gap in data. The last requested target lives in *Controls*, so it
is sent again as soon as the trainer is reachable.

### Fixes for openant on USB sticks

The bridge uses [openant](https://github.com/Tigge/openant) for the ANT+ radio, with four
workarounds. Each was measured on an ANTUSB2 stick with a Tacx Flux S:

| Problem | Effect | Fix |
|---|---|---|
| openant opens channels in *background scanning* mode | ~0.4 messages/s per device instead of ~4/s | open normal synchronous slave channels |
| Infinite **high-priority** search for a strap that isn't worn yet | the trainer channel loses its slots: 1 of 6 commands confirmed | the HR channel searches at **low priority**: 13 of 13 confirmed |
| *Acknowledged* sends collide with the other channel | the stick reports "transfer in progress" forever; no more commands | send commands as broadcasts and confirm them via page 71 |
| Stick unplugged | openant's reader logs a USB error in a tight loop: gigabytes of log in minutes | catch "no such device" once, stop cleanly, optionally wait and restart |

The details, with the DirCon message format, the GATT table and the FE-C mapping, are in
[docs/how-it-works.md](docs/how-it-works.md).

## Riding in ERG: get the gear right

An eddy-current trainer can't make resistance lower than its minimum at a given flywheel speed.
In a big gear, the flywheel spins fast, and the minimum can be above your target. ERG then feels
far too heavy and power sits well above target. In one test with a Tacx Flux S:

| Gear | Speed shown | Target | Power |
|---|---|---|---|
| big | ~22 km/h | 100 W | ~150 W (can't go lower) |
| small | ~18 km/h | 118 W | 118 W ✔ |
| small | ~18 km/h | 150 W | 148 W ✔ |

**For easy ERG work, use a small chainring and a middle cog**, keeping the speed the app shows
around 17–20 km/h. This is a property of the trainer, not of the bridge: the trainer confirms
every target, it just can't go below its floor.

## Troubleshooting

<details>
<summary><b>"No usable ANT+ stick found"</b></summary>

- Is it plugged in? On macOS: `ioreg -p IOUSB | grep -i ant`. On Linux: `lsusb | grep 0fcf`.
- Another program holds it. On macOS the usual suspect is Logitech G HUB, which starts at login:
  quit it from its menu-bar icon, or run `pkill -f lghub_agent`. Also check Garmin Express and Zwift.
- On Linux, check the udev rule above, or try once with `sudo` to confirm it is a permissions problem.
- Is libusb installed? `brew install libusb` / `apt install libusb-1.0-0`.
</details>

<details>
<summary><b>The app doesn't list the bridge</b></summary>

- Both must be on the same network (or the same machine), and multicast must be allowed. Guest
  Wi-Fi networks and some mesh systems block mDNS.
- macOS: allow "Local Network" access for your terminal under System Settings › Privacy &
  Security › Local Network.
- Check that the advertisement is out: `dns-sd -B _wahoo-fitness-tnp._tcp` (macOS) or
  `avahi-browse -r _wahoo-fitness-tnp._tcp` (Linux).
- Try the bridge directly: `python tools/dircon_client.py --host <bridge ip>`.
</details>

<details>
<summary><b>"trainer SILENT" or "did not confirm"</b></summary>

- The trainer is off, asleep (pedal to wake it) or out of range: keep the stick within a couple
  of metres, with a USB extension cable if needed.
- `--fec-id` doesn't match the trainer's id: run `--scan`.
- Another app is controlling the trainer at the same time, over Bluetooth for example. Close it.
</details>

<details>
<summary><b>Heart rate keeps dropping out</b></summary>

Run with `--radio-stats`. A high `zero` count means the strap reports no skin contact: wet the
electrodes. A high `fail` / `search` count means radio trouble: move the stick closer, away from
the computer's USB 3 ports and Wi-Fi router, ideally on an extension cable.
</details>

<details>
<summary><b>ERG is too heavy / power is above target</b></summary>

Shift to an easier gear: see [Riding in ERG](#riding-in-erg-get-the-gear-right).
</details>

## Compatibility

| | Tested | Expected to work |
|---|---|---|
| **Trainer** | Tacx Flux S | any ANT+ FE-C trainer |
| **HR strap** | Garmin HRM-Pro | any ANT+ heart-rate strap |
| **Stick** | Garmin/Dynastream ANTUSB2 | ANT USB-m |
| **App** | MyWhoosh (macOS, App Store build) | apps that pair with Wahoo Direct Connect trainers |
| **OS** | macOS (Apple Silicon) | Linux, including Raspberry Pi |

Tried it with something else? Please [open an issue](https://github.com/WouterStemgee/ant-dircon-bridge/issues)
and say whether it worked, so this table can grow.

**Limitations:** one trainer and one strap per bridge; no spin-down calibration; no ANT+ power
meter or cadence sensor pass-through yet; DirCon only, no Bluetooth advertising.

## Development

```bash
git clone https://github.com/WouterStemgee/ant-dircon-bridge
cd ant-dircon-bridge
uv venv && uv pip install -e ".[dev]"
.venv/bin/pytest          # hardware-free tests
.venv/bin/ruff check .
```

The protocol code (`fec.py`, `dircon.py`, `commands.py`, `state.py`) has no radio dependencies
and is covered by tests. `tools/dircon_client.py` is a small DirCon client for checking a
running bridge without a training app.

Project layout:

```text
src/ant_dircon_bridge/
├── cli.py            command line, the bridge's lifecycle and status reporting
├── ant.py            ANT+ link: trainer + HR channels, confirmed command sending
├── openant_fixes.py  workarounds for openant on USB sticks, radio counters
├── commands.py       when to send what: newest wins, keepalive, hold while silent
├── fec.py            FE-C command pages and confirmation (pure)
├── dircon.py         DirCon framing, the GATT table, FTMS control point (pure + asyncio server)
├── state.py          shared readings and the app's requested target
├── mdns.py           the mDNS/Bonjour advertisement
└── scan.py           --scan
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for how to propose changes.

## Disclaimer

This is an independent project. It is not affiliated with or endorsed by Wahoo Fitness, Garmin,
Dynastream, Tacx, MyWhoosh, Zwift or Logitech; their names appear only to describe compatibility.
ANT+ is a trademark of Garmin Canada Inc. The ANT+ network key comes from openant; using ANT+ is
subject to the ANT+ adopter terms.

Indoor training puts real load on your body and your equipment. The software is provided as is,
without warranty ([MIT License](LICENSE)).
