"""List the ANT+ devices in range, to find your trainer's and strap's ids."""

from __future__ import annotations

import threading

DEVICE_TYPES = {
    11: "power meter",
    17: "FE-C trainer",
    120: "heart rate",
    121: "speed+cadence",
    122: "cadence",
    123: "speed",
}


def scan(seconds: float = 20.0) -> dict[tuple[int, int], int]:
    """Listen for ``seconds`` and print each device once. Returns {(id, type): transmission type}."""
    from openant.devices import ANTPLUS_NETWORK_KEY
    from openant.devices.scanner import Scanner
    from openant.easy.node import Node

    seen: dict[tuple[int, int], int] = {}
    node = Node()
    node.set_network_key(0x00, ANTPLUS_NETWORK_KEY)
    scanner = Scanner(node, device_id=0, device_type=0)

    def on_found(device):
        device_id, device_type, trans_type = device
        if (device_id, device_type) not in seen:
            seen[(device_id, device_type)] = trans_type
            name = DEVICE_TYPES.get(device_type, f"type {device_type}")
            print(f"  {name:14s} id {device_id:<6d} (device type {device_type})", flush=True)

    scanner.on_found = on_found

    def stop():
        try:
            scanner.close_channel()
        finally:
            node.stop()

    timer = threading.Timer(seconds, stop)
    timer.start()
    print(f"Listening for ANT+ devices for {seconds:.0f} s (pedal the trainer, wear the strap)...", flush=True)
    try:
        node.start()
    except KeyboardInterrupt:
        timer.cancel()
        stop()
    print(f"Found {len(seen)} device(s).", flush=True)
    return seen
