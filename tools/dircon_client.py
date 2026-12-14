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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=36866)
    ap.add_argument("--seconds", type=float, default=10)
    ap.add_argument("--power", type=int, help="take control and set this ERG target (W)")
    args = ap.parse_args()

    c = Client(args.host, args.port)
    c.send(0x01)  # discover services
    c.send(0x05, u16(0x2AD2) + b"\x01")  # indoor bike data notifications
    c.send(0x05, u16(0x2A37) + b"\x01")  # heart rate notifications
    if args.power is not None:
        c.send(0x05, u16(0x2AD9) + b"\x01")  # control point indications
        c.send(0x04, u16(0x2AD9) + b"\x00")  # request control
        c.send(0x04, u16(0x2AD9) + b"\x05" + struct.pack("<h", args.power))  # target power

    for msg, resp, p in c.frames(time.time() + args.seconds):
        if msg == 0x01:
            print("services:", ", ".join(f"0x{short_of(p[i : i + 16]):04X}" for i in range(0, len(p), 16)))
        elif msg == 0x06:
            char, value = short_of(p[:16]), p[16:]
            if char == 0x2AD2:
                flags, speed, cadence, power = struct.unpack("<HHHh", value[:8])
                hr = value[8] if flags & 0x200 and len(value) > 8 else None
                print(f"bike: {speed / 100:5.1f} km/h  {cadence / 2:3.0f} rpm  {power:4d} W  HR {hr or '--'}")
            elif char == 0x2A37:
                print(f"heart rate: {value[1]} bpm")
            elif char == 0x2AD9:
                print(f"control point reply: op 0x{value[1]:02X} result {value[2]} (1 = success)")
            else:
                print(f"notification 0x{char:04X}: {value.hex()}")
        elif resp != 0:
            print(f"message 0x{msg:02X} answered with error {resp}")
    c.sock.close()


if __name__ == "__main__":
    main()
