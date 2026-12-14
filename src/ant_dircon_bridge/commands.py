"""Decides when to send which command to the trainer. No radio code here, so it is testable."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable

from .fec import Command
from .state import Controls, State

log = logging.getLogger("ant_dircon_bridge")

KEEPALIVE_S = 30.0  # re-send an unchanged target this often, in case the trainer restarted
RETRY_S = 5.0  # wait this long after an unconfirmed command before trying again


class CommandWorker:
    """Sends the newest requested command, confirmed, and nothing while the trainer is silent.

    - A burst of commands (apps ramp targets every second) collapses to the newest one.
    - An unchanged command is only re-sent as a keepalive.
    - While the trainer sends no data (off, asleep, out of range) commands are held, not
      retried forever; once it is back the current target is sent again.
    """

    def __init__(
        self,
        controls: Controls,
        state: State,
        send: Callable[[Command], bool],
        stop: threading.Event,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.controls = controls
        self.state = state
        self.send = send
        self.stop = stop
        self.clock = clock
        self.wanted: Command | None = controls.last  # resume the target after a stick replug
        self.applied: Command | None = None
        self.last_ok = float("-inf")
        self.retry_at = float("-inf")
        self.holding = False

    def run(self) -> None:
        while not self.stop.is_set():
            self.step()

    def step(self, timeout: float = 1.0) -> None:
        try:
            self.wanted = self.controls.queue.get(timeout=timeout)
            self.retry_at = float("-inf")  # a new request goes out straight away
            while True:
                self.wanted = self.controls.queue.get_nowait()
        except queue.Empty:
            pass
        if self.wanted is None:
            return
        if not self.state.trainer_alive():
            if not self.holding:
                log.warning("no data from the trainer; holding %s until it is back", self.wanted.label)
                self.holding = True
            self.applied = None  # it may have restarted: send the target again once it is back
            return
        if self.holding:
            log.info("trainer is back; sending %s", self.wanted.label)
            self.holding = False
        now = self.clock()
        if now < self.retry_at:
            return
        if self.wanted == self.applied and now - self.last_ok < KEEPALIVE_S:
            return
        try:
            ok = self.send(self.wanted)
        except Exception as e:  # a USB error mid-send: treat as not confirmed
            log.warning("trainer command %s: %r", self.wanted.label, e)
            ok = False
        if ok:
            if self.wanted != self.applied:
                log.info("trainer accepted %s", self.wanted.label)
            self.applied, self.last_ok = self.wanted, now
            with self.state.lock:
                self.state.target = self.wanted.label
        else:
            log.warning("trainer did not confirm %s; will retry", self.wanted.label)
            self.retry_at = now + RETRY_S
