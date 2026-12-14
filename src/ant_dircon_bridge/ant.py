"""The ANT+ side: one USB stick, an FE-C trainer channel and an optional heart-rate channel."""

from __future__ import annotations

import contextlib
import logging
import threading
import time

from . import fec, openant_fixes
from .commands import CommandWorker
from .fec import Command
from .openant_fixes import RADIO, StickLostFilter
from .state import Controls, State

log = logging.getLogger("ant_dircon_bridge")

# USB ids of the common ANT+ sticks (Dynastream / Garmin).
ANT_VENDOR = 0x0FCF
ANT_PRODUCTS = (0x1008, 0x1009)  # ANTUSB2, ANTUSB-m

BROADCAST_GAP_S = 0.25  # one trainer message period (4 Hz)
SENDS_PER_ATTEMPT = 3
ATTEMPTS = 4
CONFIRM_TIMEOUT_S = 1.5


def stick_present() -> bool:
    """Whether an ANT+ stick is on the USB bus (needs libusb)."""
    import usb.core

    try:
        return any(usb.core.find(idVendor=ANT_VENDOR, idProduct=p) is not None for p in ANT_PRODUCTS)
    except usb.core.NoBackendError:
        return False


class AntLink:
    """Reads the trainer and HR strap into ``state`` and sends ``controls`` to the trainer.

    Commands are sent as FE-C *broadcast* pages and confirmed by asking the trainer for its
    command-status page (71). Acknowledged sends would be the textbook way, but on ANTUSB2
    sticks they can get stuck for good ("transfer in progress") after a channel collision.
    """

    def __init__(self, state: State, controls: Controls, fec_id: int = 0, hr_id: int | None = 0):
        openant_fixes.apply()
        from openant.devices import ANTPLUS_NETWORK_KEY
        from openant.devices.fitness_equipment import FitnessEquipment
        from openant.devices.heart_rate import HeartRate
        from openant.easy.node import Node

        self.state = state
        self.controls = controls
        self.stick_lost = threading.Event()  # the stick left the USB bus
        self.stopped = threading.Event()
        self.node = Node()  # starts openant's USB threads
        try:
            # The stick can miss the first commands right after another program let go of it
            # (openant then raises AntException). Stop the node's threads, or they keep the
            # process alive and the stick claimed.
            self.node.set_network_key(0x00, ANTPLUS_NETWORK_KEY)

            self.fe = FitnessEquipment(self.node, device_id=fec_id)
            self.fe.on_found = lambda: log.info("ANT+ trainer found (FE-C id %s)", self.fe.device_id)
            self.fe.on_device_data = self._on_fe
            self._fe_on_data = self.fe.on_data
            self.fe.on_data = self._on_fe_raw

            self.hr = None
            if hr_id is not None:
                self.hr = HeartRate(self.node, device_id=hr_id)
                self.hr.on_found = lambda: log.info("ANT+ heart-rate strap found (id %s)", self.hr.device_id)
                self.hr.on_device_data = self._on_hr
                self._hr_on_data = self.hr.on_data
                self.hr.on_data = self._on_hr_raw
        except BaseException:
            with contextlib.suppress(Exception):
                self.node.stop()
            raise

        self._status_cond = threading.Condition()
        self._last_status: tuple[float, list[int]] | None = None

        self._filter = StickLostFilter(self.stick_lost, self.stop)
        logging.getLogger("openant.base.ant").addFilter(self._filter)
        self.worker = CommandWorker(controls, state, self.send_confirmed, self.stopped)
        threading.Thread(target=self.worker.run, name="fec-commands", daemon=True).start()

    # -- incoming
    def _on_fe_raw(self, data):
        RADIO.count(self.fe.channel.id, "rx")
        if data[0] == fec.PAGE_COMMAND_STATUS:
            with self._status_cond:
                self._last_status = (time.monotonic(), list(data))
                self._status_cond.notify_all()
        self._fe_on_data(data)

    def _on_fe(self, page, page_name, data):
        if page_name == "standard_power":
            self.state.update_power(data.instantaneous_power, data.cadence)
        elif page_name == "general_fe":
            self.state.update_speed(data.speed)

    def _on_hr_raw(self, data):
        ch = self.hr.channel.id
        RADIO.count(ch, "rx")
        if (data[0] & 0x0F) <= 7 and data[7] == 0:
            RADIO.count(ch, "zero")  # straps send 0 bpm when they have no skin contact
        self._hr_on_data(data)

    def _on_hr(self, page, page_name, data):
        if page_name == "heart_rate":
            self.state.update_hr(data.heart_rate)

    # -- outgoing
    def _broadcast(self, page: list[int], times: int) -> None:
        for _ in range(times):
            self.node.ant.send_broadcast_data(self.fe.channel.id, list(page))
            time.sleep(BROADCAST_GAP_S)

    def send_confirmed(self, command: Command) -> bool:
        """Broadcast a command page until the trainer's status page shows it took it."""
        page = command.page()
        for attempt in range(1, ATTEMPTS + 1):
            self._broadcast(page, SENDS_PER_ATTEMPT)
            asked = time.monotonic()
            self._broadcast(fec.REQUEST_COMMAND_STATUS, 2)
            deadline = asked + CONFIRM_TIMEOUT_S
            with self._status_cond:
                while True:
                    st = self._last_status
                    if st and st[0] >= asked and fec.confirms(st[1], page):
                        return True
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    self._status_cond.wait(left)
            log.debug("trainer has not confirmed %s yet (attempt %d)", command.label, attempt)
        return False

    # -- lifecycle
    def radio_line(self) -> str:
        parts = []
        for name, dev in (("trainer", self.fe), ("HR", self.hr)):
            ch = getattr(getattr(dev, "channel", None), "id", None)
            if ch is None:
                continue
            c = RADIO.take(ch)
            keys = ["rx", "fail"] + [k for k in ("zero", "coll", "search", "timeout") if k in c]
            parts.append(name + " " + " ".join(f"{k} {c.get(k, 0)}" for k in keys))
        return "  |  ".join(parts)

    def run(self) -> None:
        """Blocks until :meth:`stop` (or the stick is unplugged)."""
        self.node.start()

    def stop(self) -> None:
        if self.stopped.is_set():
            return
        self.stopped.set()  # also ends the command worker
        if self.stick_lost.is_set():
            log.error("ANT+ stick disconnected")
        else:
            for dev in (self.fe, self.hr):
                if dev is not None:
                    with contextlib.suppress(Exception):
                        dev.close_channel()
        try:
            self.node.stop()
        except Exception as e:  # the USB device may already be gone
            log.debug("stopping ANT node: %r", e)
        logging.getLogger("openant.base.ant").removeFilter(self._filter)
