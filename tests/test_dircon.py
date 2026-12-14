import struct

from ant_dircon_bridge import dircon
from ant_dircon_bridge.dircon import (
    FTMS,
    FTMS_CONTROL_POINT,
    FTMS_FEATURE,
    HR_MEASUREMENT,
    INDOOR_BIKE_DATA,
    MSG_DISCOVER_CHARS,
    MSG_DISCOVER_SERVICES,
    MSG_ENABLE_NOTIFY,
    MSG_NOTIFICATION,
    MSG_READ,
    MSG_WRITE,
    RESP_CHAR_NOT_FOUND,
    RESP_OK,
    DirconServer,
    frame,
    split_frames,
    u16,
)
from ant_dircon_bridge.fec import Command
from ant_dircon_bridge.state import Controls, State


class FakeWriter:
    def __init__(self):
        self.written = []

    def get_extra_info(self, _name):
        return ("127.0.0.1", 50000)

    def write(self, data):
        self.written.append(data)


def server():
    state = State(clock=lambda: 100.0)
    controls = Controls()
    return DirconServer(state, controls), state, controls


def parse(data):
    frames, rest = split_frames(data)
    assert rest == b""
    return frames


def test_split_frames_keeps_partial_frame():
    data = frame(1, 1, 0, b"abc") + frame(2, 2, 0, b"defg")[:5]
    frames, rest = split_frames(data)
    assert frames == [(1, 1, b"abc")]
    assert len(rest) == 5


def test_discover_services_lists_ftms_power_and_hr():
    srv, _, _ = server()
    client = dircon.Client(FakeWriter())
    [(msg, seq, payload)] = parse(b"".join(srv.process(client, MSG_DISCOVER_SERVICES, 3, b"")))
    assert (msg, seq) == (MSG_DISCOVER_SERVICES, 3)
    assert [payload[i : i + 16] for i in range(0, len(payload), 16)] == [u16(0x1826), u16(0x1818), u16(0x180D)]


def test_discover_characteristics_includes_control_point_props():
    srv, _, _ = server()
    out = srv.process(dircon.Client(FakeWriter()), MSG_DISCOVER_CHARS, 1, u16(FTMS))
    [(_, _, payload)] = parse(b"".join(out))
    chars = {payload[i : i + 16]: payload[i + 16] for i in range(16, len(payload), 17)}
    assert chars[u16(FTMS_CONTROL_POINT)] == dircon.PROP_WRITE | dircon.PROP_INDICATE


def test_read_feature_and_unknown_characteristic():
    srv, _, _ = server()
    client = dircon.Client(FakeWriter())
    [(_, _, payload)] = parse(b"".join(srv.process(client, MSG_READ, 1, u16(FTMS_FEATURE))))
    machine, targets = struct.unpack("<II", payload[16:])
    assert targets & (1 << 3) and targets & (1 << 13)  # power target, indoor bike simulation
    [(msg, _, _)] = parse(b"".join(srv.process(client, MSG_READ, 2, u16(0x2A00))))
    raw = srv.process(client, MSG_READ, 2, u16(0x2A00))[0]
    assert raw[3] == RESP_CHAR_NOT_FOUND


def test_enable_notifications_tracks_subscriptions():
    srv, _, _ = server()
    client = dircon.Client(FakeWriter())
    srv.process(client, MSG_ENABLE_NOTIFY, 1, u16(INDOOR_BIKE_DATA) + b"\x01")
    assert INDOOR_BIKE_DATA in client.notify
    srv.process(client, MSG_ENABLE_NOTIFY, 2, u16(INDOOR_BIKE_DATA) + b"\x00")
    assert INDOOR_BIKE_DATA not in client.notify


def test_target_power_write_queues_command_and_indicates_success():
    srv, _, controls = server()
    client = dircon.Client(FakeWriter())
    out = srv.process(client, MSG_WRITE, 9, u16(FTMS_CONTROL_POINT) + b"\x05" + struct.pack("<h", 180))
    (msg1, seq1, _), (msg2, _, payload2) = parse(b"".join(out))
    assert (msg1, seq1) == (MSG_WRITE, 9)
    assert msg2 == MSG_NOTIFICATION and payload2[16:] == bytes([0x80, 0x05, 0x01])
    assert controls.queue.get_nowait() == Command.target_power(180)


def test_simulation_write_queues_track_command():
    srv, _, controls = server()
    data = b"\x11" + struct.pack("<hh", 0, -250) + bytes([40, 51])  # wind 0, grade -2.5 %, crr 0.004
    srv.process(dircon.Client(FakeWriter()), MSG_WRITE, 1, u16(FTMS_CONTROL_POINT) + data)
    assert controls.queue.get_nowait() == Command.track(-2.5, 0.004)


def test_unsupported_control_op_is_reported():
    srv, _, _ = server()
    out = srv.process(dircon.Client(FakeWriter()), MSG_WRITE, 1, u16(FTMS_CONTROL_POINT) + b"\x13")
    assert parse(b"".join(out))[1][2][16:] == bytes([0x80, 0x13, 0x02])


def test_indoor_bike_data_with_and_without_heart_rate():
    srv, state, _ = server()
    state.update_power(215, 90)
    state.update_speed(10.0)  # m/s
    v = srv.value_of(INDOOR_BIKE_DATA)
    flags, speed, cadence, power = struct.unpack("<HHHh", v[:8])
    assert (speed, cadence, power) == (3600, 180, 215) and not flags & 0x200
    state.update_hr(142)
    v = srv.value_of(INDOOR_BIKE_DATA)
    assert struct.unpack("<H", v[:2])[0] & 0x200 and v[8] == 142
    assert srv.value_of(HR_MEASUREMENT) == bytes([0, 142])


def test_stale_readings_report_zero():
    now = {"t": 0.0}
    state = State(clock=lambda: now["t"])
    state.update_power(200, 85)
    now["t"] = 10.0
    snap = state.snapshot()
    assert (snap.power, snap.cadence) == (0, 0)
    assert not state.trainer_alive()


def test_ok_frame_header():
    assert frame(MSG_READ, 300, RESP_OK, b"xy") == bytes([1, 3, 44, 0, 0, 2]) + b"xy"


def test_unknown_message_id_gets_error_frame():
    srv, _, _ = server()
    [(msg, seq, _)] = parse(b"".join(srv.process(dircon.Client(FakeWriter()), 0x42, 5, b"")))
    assert (msg, seq) == (dircon.MSG_ERROR, 5)


def test_short_control_point_write_is_not_supported():
    srv, _, controls = server()
    assert srv.control_point(b"\x05\x10") == bytes([0x80, 0x05, 0x02])  # power needs 2 bytes
    assert controls.queue.empty()
