"""Workarounds for openant behaviour that breaks trainer control on USB ANT+ sticks.

Each fix is a small patch applied once by :func:`apply`. See docs/how-it-works.md for
the measurements behind them.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

log = logging.getLogger("ant_dircon_bridge")

HR_DEVICE_TYPE = 120

# ANT channel events
EV_RX_SEARCH_TIMEOUT = 0x01
EV_RX_FAIL = 0x02
EV_TX = 0x03
EV_TX_COMPLETED = 0x05
EV_TX_FAILED = 0x06
EV_CHANNEL_CLOSED = 0x07
EV_RX_FAIL_GO_TO_SEARCH = 0x08
EV_CHANNEL_COLLISION = 0x09
RESPONSE_TO_ACKNOWLEDGED = 0x4F

ENODEV = 19  # "No such device": the stick left the USB bus


def _open_channel_sync(self, extended=True, channel_type=None, ext_assign=None):
    """Replacement for ``AntPlusDevice.open_channel``.

    1. openant opens every channel with extended assignment 0x01 (background scanning).
       On an ANTUSB2/ANTUSB-m stick that delivers ~0.4 messages/s per device instead of
       ~4/s. A plain synchronous slave channel gets every message.
    2. openant gives every channel an infinite *high-priority* search. While a heart-rate
       strap is absent (not worn yet), that search takes over the radio and the trainer
       channel misses its slots, so commands rarely reach the trainer. The HR channel
       searches at low priority instead, which never interrupts a tracking channel.
    """
    from openant.base.message import Message
    from openant.easy.channel import Channel

    self.channel = self.node.new_channel(Channel.Type.BIDIRECTIONAL_RECEIVE, 0x00, None)
    self.channel.on_broadcast_data = self._on_data
    self.channel.on_burst_data = self._on_data
    self.channel.on_acknowledge = self._on_data
    if self.device_type == HR_DEVICE_TYPE:
        self.channel.set_search_timeout(0)  # no high-priority search
        self.node.ant.write_message(Message(Message.ID.LOW_PRIORITY_CHANNEL_SEARCH_TIMEOUT, [self.channel.id, 0xFF]))
        self.channel.wait_for_response(Message.ID.LOW_PRIORITY_CHANNEL_SEARCH_TIMEOUT)
    else:
        self.channel.set_search_timeout(0xFF)
    self.channel.set_id(self.device_id, self.device_type, self.trans_type)
    if extended:
        self.channel.enable_extended_messages(1)
    self.channel.set_period(self.period)
    self.channel.set_rf_freq(self.rf_freq)
    self.channel.open()


class RadioStats:
    """Per-channel event counters (messages, misses, collisions, re-searches).

    It also swallows the per-message channel events openant would otherwise queue
    forever in ``Node._events``, which nothing in openant consumes.
    """

    NAMES = {
        EV_RX_FAIL: "fail",
        EV_CHANNEL_COLLISION: "coll",
        EV_RX_FAIL_GO_TO_SEARCH: "search",
        EV_RX_SEARCH_TIMEOUT: "timeout",
    }
    SWALLOW = {EV_RX_FAIL, EV_TX, EV_CHANNEL_COLLISION, EV_TX_COMPLETED, EV_TX_FAILED}

    def __init__(self):
        self._lock = threading.Lock()
        self._counts: dict[int, dict[str, int]] = {}

    def count(self, channel: int, what: str) -> None:
        with self._lock:
            c = self._counts.setdefault(channel, {})
            c[what] = c.get(what, 0) + 1

    def take(self, channel: int) -> dict[str, int]:
        """Counts since the last call, then reset."""
        with self._lock:
            return self._counts.pop(channel, {})

    def on_event(self, channel: int, event: int) -> bool:
        """Count an event; True if openant should not see it."""
        if event in self.NAMES:
            self.count(channel, self.NAMES[event])
        return event in self.SWALLOW


RADIO = RadioStats()
_applied = False


def apply() -> None:
    """Patch openant once (idempotent)."""
    global _applied
    if _applied:
        return
    from openant.devices import common
    from openant.easy.node import Node

    common.AntPlusDevice.open_channel = _open_channel_sync

    orig_event = Node._worker_event
    orig_response = Node._worker_response

    def worker_event(node, channel, event, data):
        if RADIO.on_event(channel, event):
            return None
        return orig_event(node, channel, event, data)

    def worker_response(node, channel, event, data):
        if event == RESPONSE_TO_ACKNOWLEDGED:
            log.debug("channel %s response 0x%02x", channel, data[0] if data else -1)
            return None
        return orig_response(node, channel, event, data)

    Node._worker_event = worker_event
    Node._worker_response = worker_response
    _applied = True


class StickLostFilter(logging.Filter):
    """openant's USB reader logs a USBError and retries in a tight loop forever once the
    stick is unplugged: gigabytes of log in minutes. Drop those records and call
    ``on_lost`` once instead.

    Attach to the ``openant.base.ant`` logger.
    """

    def __init__(self, lost: threading.Event, on_lost: Callable[[], None]):
        super().__init__()
        self.lost = lost
        self.on_lost = on_lost

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        if not any(isinstance(a, tuple) and a and a[0] == ENODEV for a in args):
            return True
        if self.lost.is_set():
            return False
        self.lost.set()
        # Stop from another thread: openant joins its USB reader thread, which is the one logging this.
        threading.Thread(target=self.on_lost, name="stick-lost", daemon=True).start()
        return False
