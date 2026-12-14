"""Wahoo Direct Connect ("DirCon") server.

DirCon carries Bluetooth GATT operations (discover, read, write, notify) over TCP, so an
app can use a trainer's Bluetooth services over the network. This server exposes three
standard services backed by the ANT+ readings:

- Fitness Machine (FTMS, 0x1826): indoor bike data + the control point for ERG/simulation
- Cycling Power (0x1818)
- Heart Rate (0x180D)

Message header (big-endian): version(1) | message id | sequence | response code | length(2)
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import struct
import uuid

from .state import Controls, State

log = logging.getLogger("ant_dircon_bridge")


def u16(short: int) -> bytes:
    """16-bit Bluetooth SIG UUID as the 16-byte big-endian UUID DirCon sends."""
    return uuid.UUID(f"0000{short:04x}-0000-1000-8000-00805f9b34fb").bytes


# Services and characteristics
FTMS, CPS, HRS = 0x1826, 0x1818, 0x180D
FTMS_FEATURE, INDOOR_BIKE_DATA, TRAINING_STATUS = 0x2ACC, 0x2AD2, 0x2AD3
RESISTANCE_RANGE, POWER_RANGE = 0x2AD6, 0x2AD8
FTMS_CONTROL_POINT, FTMS_STATUS = 0x2AD9, 0x2ADA
CP_MEASUREMENT, CP_FEATURE, SENSOR_LOCATION = 0x2A63, 0x2A65, 0x2A5D
HR_MEASUREMENT = 0x2A37

PROP_READ, PROP_WRITE, PROP_NOTIFY, PROP_INDICATE = 0x01, 0x02, 0x04, 0x08

SERVICES: dict[int, list[tuple[int, int]]] = {
    FTMS: [
        (FTMS_FEATURE, PROP_READ),
        (INDOOR_BIKE_DATA, PROP_NOTIFY),
        (TRAINING_STATUS, PROP_READ | PROP_NOTIFY),
        (RESISTANCE_RANGE, PROP_READ),
        (POWER_RANGE, PROP_READ),
        (FTMS_CONTROL_POINT, PROP_WRITE | PROP_INDICATE),
        (FTMS_STATUS, PROP_NOTIFY),
    ],
    CPS: [(CP_MEASUREMENT, PROP_NOTIFY), (CP_FEATURE, PROP_READ), (SENSOR_LOCATION, PROP_READ)],
    HRS: [(HR_MEASUREMENT, PROP_NOTIFY)],
}
UUID_TO_SHORT = {u16(s): s for s in SERVICES} | {u16(c): c for cs in SERVICES.values() for c, _ in cs}
CHAR_PROPS = {c: p for cs in SERVICES.values() for c, p in cs}

STATIC_READS = {
    # machine features: cadence, heart rate, power; targets: resistance, power, indoor bike simulation
    FTMS_FEATURE: struct.pack("<II", (1 << 1) | (1 << 10) | (1 << 14), (1 << 2) | (1 << 3) | (1 << 13)),
    TRAINING_STATUS: bytes([0x00, 0x01]),  # idle
    RESISTANCE_RANGE: struct.pack("<hhH", 0, 1000, 10),
    POWER_RANGE: struct.pack("<hhH", 0, 1500, 1),
    CP_FEATURE: struct.pack("<I", 0),
    SENSOR_LOCATION: bytes([0x0D]),  # rear hub
}

# DirCon messages and response codes
MSG_DISCOVER_SERVICES = 0x01
MSG_DISCOVER_CHARS = 0x02
MSG_READ = 0x03
MSG_WRITE = 0x04
MSG_ENABLE_NOTIFY = 0x05
MSG_NOTIFICATION = 0x06
MSG_ERROR = 0xFF

RESP_OK = 0x00
RESP_UNKNOWN_MESSAGE = 0x01
RESP_SERVICE_NOT_FOUND = 0x03
RESP_CHAR_NOT_FOUND = 0x04
RESP_OP_NOT_SUPPORTED = 0x05

# FTMS control point
OP_REQUEST_CONTROL = 0x00
OP_RESET = 0x01
OP_TARGET_RESISTANCE = 0x04
OP_TARGET_POWER = 0x05
OP_START = 0x07
OP_STOP = 0x08
OP_SIMULATION = 0x11
OP_RESPONSE = 0x80
RESULT_SUCCESS, RESULT_NOT_SUPPORTED, RESULT_INVALID = 0x01, 0x02, 0x03


def frame(msg_id: int, seq: int, resp: int, payload: bytes = b"") -> bytes:
    return struct.pack(">BBBBH", 1, msg_id, seq & 0xFF, resp, len(payload)) + payload


def split_frames(buf: bytes) -> tuple[list[tuple[int, int, bytes]], bytes]:
    """Parse complete frames from ``buf``: ([(msg_id, seq, payload)], leftover bytes)."""
    out = []
    while len(buf) >= 6:
        _ver, msg_id, seq, _resp, length = struct.unpack(">BBBBH", buf[:6])
        if len(buf) < 6 + length:
            break
        out.append((msg_id, seq, buf[6 : 6 + length]))
        buf = buf[6 + length :]
    return out, buf


class Request:
    """One DirCon request, with the UUID it is about."""

    def __init__(self, msg_id: int, seq: int, payload: bytes):
        self.msg_id, self.seq, self.payload = msg_id, seq, payload
        self.uid = payload[:16]
        self.short = UUID_TO_SHORT.get(self.uid)

    def reply(self, resp: int, payload: bytes = b"") -> bytes:
        return frame(self.msg_id, self.seq, resp, payload)

    def unknown_characteristic(self) -> bytes:
        log.debug("app: message 0x%02X for unknown uuid %s", self.msg_id, self.uid.hex())
        return self.reply(RESP_CHAR_NOT_FOUND, self.uid)


class Client:
    def __init__(self, writer):
        self.writer = writer
        self.notify: set[int] = set()
        self.peer = writer.get_extra_info("peername")


class DirconServer:
    def __init__(self, state: State, controls: Controls):
        self.state = state
        self.controls = controls
        self.clients: list[Client] = []
        self._last_sim: tuple[int, int] | None = None

    # -- connection handling
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        client = Client(writer)
        self.clients.append(client)
        log.info("app connected from %s", client.peer)
        buf = b""
        try:
            while chunk := await reader.read(4096):
                frames, buf = split_frames(buf + chunk)
                for msg_id, seq, payload in frames:
                    for out in self.process(client, msg_id, seq, payload):
                        writer.write(out)
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self.clients.remove(client)
            log.info("app disconnected %s", client.peer)
            writer.close()

    def process(self, client: Client, msg_id: int, seq: int, payload: bytes) -> list[bytes]:
        """Answer one DirCon request: a list of frames to send back."""
        handler = {
            MSG_DISCOVER_SERVICES: self._discover_services,
            MSG_DISCOVER_CHARS: self._discover_characteristics,
            MSG_READ: self._read,
            MSG_ENABLE_NOTIFY: self._enable_notifications,
            MSG_WRITE: self._write,
        }.get(msg_id)
        if handler is None:
            return [frame(MSG_ERROR, seq, RESP_UNKNOWN_MESSAGE)]
        return handler(client, Request(msg_id, seq, payload))

    @staticmethod
    def _discover_services(client: Client, req: Request) -> list[bytes]:
        return [req.reply(RESP_OK, b"".join(u16(s) for s in SERVICES))]

    @staticmethod
    def _discover_characteristics(client: Client, req: Request) -> list[bytes]:
        if req.short not in SERVICES:
            return [req.reply(RESP_SERVICE_NOT_FOUND, req.uid)]
        return [req.reply(RESP_OK, req.uid + b"".join(u16(c) + bytes([p]) for c, p in SERVICES[req.short]))]

    def _read(self, client: Client, req: Request) -> list[bytes]:
        if req.short not in CHAR_PROPS:
            return [req.unknown_characteristic()]
        value = STATIC_READS.get(req.short)
        if value is None:
            value = self.value_of(req.short) or b""
        return [req.reply(RESP_OK, req.uid + value)]

    @staticmethod
    def _enable_notifications(client: Client, req: Request) -> list[bytes]:
        if req.short not in CHAR_PROPS:
            return [req.unknown_characteristic()]
        enable = req.payload[16] if len(req.payload) > 16 else 1
        (client.notify.add if enable else client.notify.discard)(req.short)
        log.debug("app: notifications 0x%04X %s", req.short, "on" if enable else "off")
        return [req.reply(RESP_OK, req.uid)]

    def _write(self, client: Client, req: Request) -> list[bytes]:
        if req.short not in CHAR_PROPS:
            return [req.unknown_characteristic()]
        if req.short != FTMS_CONTROL_POINT:
            return [req.reply(RESP_OP_NOT_SUPPORTED, req.uid)]
        result = self.control_point(req.payload[16:])
        # write response, then the control point's indication with the result
        return [req.reply(RESP_OK, req.uid), frame(MSG_NOTIFICATION, 0, RESP_OK, req.uid + result)]

    # -- FTMS control point
    def control_point(self, data: bytes) -> bytes:
        """Act on a control point write; returns the indication (0x80, op, result)."""
        if not data:
            return bytes([OP_RESPONSE, 0x00, RESULT_INVALID])
        op = data[0]
        min_length, handler = {
            OP_REQUEST_CONTROL: (1, lambda _d: log.info("app: request control")),
            OP_RESET: (1, lambda _d: log.info("app: reset")),
            OP_TARGET_RESISTANCE: (2, self._target_resistance),
            OP_TARGET_POWER: (3, self._target_power),
            OP_START: (1, lambda _d: log.info("app: start")),
            OP_STOP: (1, lambda _d: log.info("app: stop")),
            OP_SIMULATION: (7, self._simulation),
        }.get(op, (None, None))
        if handler is None or len(data) < min_length:
            log.info("app: unsupported control op 0x%02X %s", op, data.hex())
            return bytes([OP_RESPONSE, op, RESULT_NOT_SUPPORTED])
        handler(data)
        return bytes([OP_RESPONSE, op, RESULT_SUCCESS])

    def _target_resistance(self, data: bytes) -> None:
        level = data[1] * 0.1  # 0.1 units, 0..25.5
        log.info("app: resistance level %.1f", level)
        self.controls.basic_resistance(level / 25.5 * 100)

    def _target_power(self, data: bytes) -> None:
        watts = struct.unpack("<h", data[1:3])[0]
        log.info("app: target power %d W", watts)
        self.controls.target_power(watts)
        self.status(bytes([0x08]) + data[1:3])

    def _simulation(self, data: bytes) -> None:
        _wind, grade = struct.unpack("<hh", data[1:5])  # wind 0.001 m/s, grade 0.01 %
        crr = data[5] * 0.0001
        if (grade, data[5]) != self._last_sim:  # apps resend this every second
            log.info("app: simulation grade %+.1f%% crr %.4f", grade / 100.0, crr)
            self._last_sim = (grade, data[5])
        self.controls.simulation(grade / 100.0, crr)
        self.status(bytes([0x12]) + data[1:7])

    def status(self, value: bytes) -> None:
        """Send a Fitness Machine Status notification to subscribed apps."""
        for c in self.clients:
            if FTMS_STATUS in c.notify:
                c.writer.write(frame(MSG_NOTIFICATION, 0, RESP_OK, u16(FTMS_STATUS) + value))

    # -- data
    def value_of(self, short: int) -> bytes | None:
        s = self.state.snapshot()
        if short == INDOOR_BIKE_DATA:
            # flags: instantaneous cadence (bit 2), instantaneous power (bit 6), heart rate (bit 9);
            # instantaneous speed is always present (bit 0 clear)
            flags = (1 << 2) | (1 << 6) | ((1 << 9) if s.hr else 0)
            v = struct.pack("<HHHh", flags, int(s.speed_ms * 3.6 * 100), s.cadence * 2, s.power)
            return v + (bytes([s.hr]) if s.hr else b"")
        if short == CP_MEASUREMENT:
            return struct.pack("<Hh", 0, s.power)
        if short == HR_MEASUREMENT:
            return bytes([0x00, s.hr]) if s.hr else None
        return None

    async def notifier(self, interval: float = 1.0) -> None:
        """Push live data to every subscribed app once a second, like a trainer does."""
        while True:
            await asyncio.sleep(interval)
            for c in list(self.clients):
                for short in (INDOOR_BIKE_DATA, CP_MEASUREMENT, HR_MEASUREMENT):
                    if short in c.notify and (value := self.value_of(short)) is not None:
                        c.writer.write(frame(MSG_NOTIFICATION, 0, RESP_OK, u16(short) + value))
                with contextlib.suppress(ConnectionError):
                    await c.writer.drain()
