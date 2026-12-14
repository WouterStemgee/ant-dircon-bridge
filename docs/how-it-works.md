# How it works

This page is for contributors and the curious. It covers the two protocols the bridge
translates between, and why the ANT+ side is built the way it is.

## The two sides

```mermaid
flowchart LR
    subgraph ANT["ANT+ (2.4 GHz broadcast radio)"]
        direction TB
        P16["FE-C page 16<br/>speed, FE state"]
        P25["FE-C page 25<br/>power, cadence"]
        P71["FE-C page 71<br/>command status"]
        HRM["HRM pages 0-7<br/>heart rate"]
        P49["FE-C page 49<br/>target power"]
        P51["FE-C page 51<br/>grade + Crr"]
        P48["FE-C page 48<br/>basic resistance"]
    end
    subgraph DC["DirCon (TCP, GATT semantics)"]
        direction TB
        IBD["0x2AD2 Indoor Bike Data"]
        CPM["0x2A63 Cycling Power Measurement"]
        HRMC["0x2A37 Heart Rate Measurement"]
        CP["0x2AD9 FTMS Control Point"]
    end
    P16 --> IBD
    P25 --> IBD
    P25 --> CPM
    HRM --> HRMC
    HRM --> IBD
    CP -- "0x05 target power" --> P49
    CP -- "0x11 indoor bike simulation" --> P51
    CP -- "0x04 target resistance" --> P48
```

## DirCon

Wahoo Direct Connect carries Bluetooth GATT operations over TCP. A device announces itself over
mDNS as `_wahoo-fitness-tnp._tcp` with TXT records:

| Key | Value |
|---|---|
| `ble-service-uuids` | `0x1826,0x1818,0x180D` |
| `mac-address` | the host's MAC address |
| `serial-number` | the trainer's ANT+ id |

The service name is longer than the 15 bytes RFC 6763 allows, so python-zeroconf has to register
it with `strict=False`.

Every message has a 6-byte big-endian header:

| Byte | Field |
|---|---|
| 0 | version, always 1 |
| 1 | message id |
| 2 | sequence number (the reply echoes it) |
| 3 | response code (0 = OK) |
| 4–5 | payload length |

| Id | Message | Payload |
|---|---|---|
| `0x01` | discover services | reply: 16-byte UUIDs |
| `0x02` | discover characteristics | service UUID; reply: service UUID + (UUID, properties) × n |
| `0x03` | read | characteristic UUID; reply: UUID + value |
| `0x04` | write | UUID + value; the bridge replies, then sends the control point indication as a `0x06` |
| `0x05` | enable notifications | UUID + 1/0 |
| `0x06` | notification (unsolicited) | UUID + value |

UUIDs are full 128-bit Bluetooth SIG UUIDs (`0000xxxx-0000-1000-8000-00805f9b34fb`).

### GATT table

| Service | Characteristic | Properties | Served from |
|---|---|---|---|
| FTMS `0x1826` | Feature `0x2ACC` | read | static: cadence, HR, power; targets: resistance, power, simulation |
| | Indoor Bike Data `0x2AD2` | notify | speed, cadence, power, HR (when present), 1 Hz |
| | Training Status `0x2AD3` | read, notify | static "idle" |
| | Supported Resistance Range `0x2AD6` | read | 0–100 in steps of 1 |
| | Supported Power Range `0x2AD8` | read | 0–1500 W |
| | Control Point `0x2AD9` | write, indicate | → FE-C commands |
| | Machine Status `0x2ADA` | notify | target power / simulation changes |
| Cycling Power `0x1818` | Measurement `0x2A63` | notify | power, 1 Hz |
| | Feature `0x2A65`, Sensor Location `0x2A5D` | read | static |
| Heart Rate `0x180D` | Measurement `0x2A37` | notify | bpm, 1 Hz, while the strap is heard |

## FE-C commands

| FTMS control point op | FE-C page | Encoding |
|---|---|---|
| `0x05` target power (W, sint16) | 49 | bytes 6–7: power in 0.25 W units |
| `0x11` simulation: wind, grade (0.01 %), Crr (0.0001), Cw | 51 | bytes 5–6: (grade + 200 %) in 0.01 %; byte 7: Crr in 5×10⁻⁵ |
| `0x04` resistance level (0.1) | 48 | byte 7: percent in 0.5 % units |

### Sending and confirming

FE-C commands are usually sent as *acknowledged* messages. On ANTUSB2 sticks with two channels
open, an acknowledged send that coincides with the other channel's slot can end in an endless
"transfer in progress" (response `0x1F`), after which the stick sends nothing more on that channel,
even after closing and reopening it.

The bridge therefore sends each command as a plain broadcast, and checks that it arrived:

1. broadcast the command page 3 times, one per trainer message period (250 ms);
2. broadcast page 70, asking for page 71 (command status) to be sent twice;
3. wait up to 1.5 s for a page 71 that arrived after the request, names the same command page,
   has status *pass* (0) or *pending* (4), and echoes the same data bytes;
4. repeat up to 4 times; if it still isn't confirmed, try again in 5 s.

### Which command, when

Apps send a lot: MyWhoosh ramps the ERG target every second and repeats the simulation
parameters even when they haven't changed. The command worker:

- keeps only the newest request of a burst;
- sends a request once, and re-sends an unchanged one every 30 s as a keepalive;
- holds commands while the trainer has sent nothing for 5 s, instead of retrying into silence
  (an early version retried all night), and re-applies the current target when data returns.

## The openant fixes

openant is the Python ANT+ library the bridge builds on. Four of its defaults hurt a trainer
bridge. The bridge patches them at start-up (`openant_fixes.apply()`):

1. **Background scanning channels.** openant assigns channels with extended assignment `0x01`
   (background scanning). Measured on an ANTUSB2: about 0.4 messages per second per device,
   instead of the 4 Hz the devices send. The bridge opens ordinary synchronous slave channels:
   3.9 messages/s from the trainer and 3.8/s from the strap.
2. **High-priority search forever.** Every channel gets an infinite high-priority search. While
   the strap isn't worn, the HR channel's search occupies the radio and the trainer channel
   misses slots: 1 of 6 test commands was confirmed with HR open, 5 of 6 with the trainer alone.
   The HR channel now has no high-priority search, and an infinite *low-priority* search, which
   only uses radio time the tracking trainer channel doesn't need. Result: 13 of 13 commands
   confirmed (one needed a retry).
3. **Unconsumed events.** openant queues every channel event (each received message's RX
   events, TX events, collisions) in a queue nothing reads. The bridge counts and drops them,
   which also feeds `--radio-stats`.
4. **Unplugged stick.** openant's USB reader catches the `USBError` and retries immediately,
   logging a warning each time: one run wrote 5.4 GB of log in ten minutes. A logging filter on
   `openant.base.ant` spots `ENODEV` (19), drops the flood, and stops the node once.

## Timing and the radio

ANT+ devices send on a fixed period: FE-C at 8192/32768 s (4.00 Hz) and HRM at 8070/32768 s
(4.06 Hz). Because the periods differ, the two channels' slots drift past each other about every
16 seconds, and the stick can miss messages from one of them while they overlap. With
`--radio-stats` the status shows, per channel and per interval:

| Counter | Meaning |
|---|---|
| `rx` | messages received |
| `fail` | expected messages not received |
| `coll` | slots lost to the other channel |
| `search` | the channel lost the device and went back to searching |
| `timeout` | a search ended without finding the device |
| `zero` (HR) | heart-rate pages reporting 0 bpm (no skin contact) |
