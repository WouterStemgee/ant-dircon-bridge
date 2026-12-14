"""Advertise the bridge on the local network the way Wahoo Direct Connect devices do."""

from __future__ import annotations

import socket
import uuid

SERVICE_TYPE = "_wahoo-fitness-tnp._tcp.local."


def lan_ip() -> str:
    """The address of the interface that would carry traffic to the internet."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # TEST-NET-1: no packet is sent, this only picks a route
        return s.getsockname()[0]
    finally:
        s.close()


def mac_address() -> str:
    node = uuid.getnode()
    return ":".join(f"{(node >> shift) & 0xFF:02X}" for shift in range(40, -8, -8))


class Advertisement:
    """mDNS/Bonjour record apps use to find DirCon devices (their "LAN" / "Direct Connect" list)."""

    def __init__(self, name: str, port: int, ip: str | None = None, serial: str = "1"):
        from zeroconf import ServiceInfo, Zeroconf

        self.ip = ip or lan_ip()
        self.info = ServiceInfo(
            SERVICE_TYPE,
            f"{name}.{SERVICE_TYPE}",
            addresses=[socket.inet_aton(self.ip)],
            port=port,
            properties={
                "ble-service-uuids": "0x1826,0x1818,0x180D",
                "mac-address": mac_address(),
                "serial-number": serial,
            },
            server=f"{socket.gethostname().split('.')[0]}.local.",
        )
        self.zc = Zeroconf()

    def start(self) -> None:
        # Wahoo's service name is longer than the 15 bytes RFC 6763 allows, hence strict=False.
        self.zc.register_service(self.info, strict=False)

    def stop(self) -> None:
        try:
            self.zc.unregister_service(self.info)
        finally:
            self.zc.close()
