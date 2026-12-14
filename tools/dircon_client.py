"""A tiny DirCon client to check a running bridge without a training app.

It discovers the services, subscribes to Indoor Bike Data and Heart Rate, and prints what
arrives. With --power it also takes control and sets an ERG target.

    python tools/dircon_client.py [--host 127.0.0.1] [--port 36866] [--seconds 10] [--power 120]
"""

from __future__ import annotations

import argparse
import socket
import struct
import time
import uuid


def u16(short: int) -> bytes:
    return uuid.UUID(f"0000{short:04x}-0000-1000-8000-00805f9b34fb").bytes


def short_of(b: bytes) -> int:
    return int(uuid.UUID(bytes=b).hex[4:8], 16)


class Client:
    def __init__(self, host: str, port: int):
        self.sock = socket.create_connection((host, port), timeout=3)
        self.sock.settimeout(0.5)
        self.seq = 0
        self.buf = b""

    def send(self, msg: int, payload: bytes = b"") -> None:
        self.seq = (self.seq + 1) & 0xFF
        self.sock.sendall(struct.pack(">BBBBH", 1, msg, self.seq, 0, len(payload)) + payload)

    def frames(self, until: float):
        while time.time() < until:
            try:
                chunk = self.sock.recv(4096)
                if not chunk:
                    return
                self.buf += chunk
            except TimeoutError:
                continue
            while len(self.buf) >= 6:
                _v, msg, _seq, resp, length = struct.unpack(">BBBBH", self.buf[:6])
                if len(self.buf) < 6 + length:
                    break
                yield msg, resp, self.buf[6 : 6 + length]
                self.buf = self.buf[6 + length :]


def _bike_data(value: bytes) -> str:
    flags, speed, cadence, power = struct.unpack("<HHHh", value[:8])
    hr = value[8] if flags & 0x200 and len(value) > 8 else None
    return f"bike: {speed / 100:5.1f} km/h  {cadence / 2:3.0f} rpm  {power:4d} W  HR {hr or '--'}"


NOTIFICATIONS = {
    0x2AD2: _bike_data,
    0x2A37: lambda v: f"heart rate: {v[1]} bpm",
    0x2AD9: lambda v: f"control point reply: op 0x{v[1]:02X} result {v[2]} (1 = success)",
}


def describe_notification(char: int, value: bytes) -> str:
    fmt = NOTIFICATIONS.get(char)
    return fmt(value) if fmt else f"notification 0x{char:04X}: {value.hex()}"


def describe(msg: int, resp: int, payload: bytes) -> str | None:
    if msg == 0x01:
        return "services: " + ", ".join(f"0x{short_of(payload[i : i + 16]):04X}" for i in range(0, len(payload), 16))
    if msg == 0x06:
        return describe_notification(short_of(payload[:16]), payload[16:])
    if resp != 0:
        return f"message 0x{msg:02X} answered with error {resp}"
    return None


def subscribe(c: Client, power: int | None) -> None:
    c.send(0x01)  # discover services
    c.send(0x05, u16(0x2AD2) + b"\x01")  # indoor bike data notifications
    c.send(0x05, u16(0x2A37) + b"\x01")  # heart rate notifications
    if power is not None:
        c.send(0x05, u16(0x2AD9) + b"\x01")  # control point indications
        c.send(0x04, u16(0x2AD9) + b"\x00")  # request control
        c.send(0x04, u16(0x2AD9) + b"\x05" + struct.pack("<h", power))  # target power


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=36866)
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--power", type=int, help="take control and set this ERG target (W)")
    args = ap.parse_args()

    c = Client(args.host, args.port)
    subscribe(c, args.power)
    for msg, resp, payload in c.frames(time.time() + args.seconds):
        if (line := describe(msg, resp, payload)) is not None:
            print(line)
    c.sock.close()


if __name__ == "__main__":
    main()
