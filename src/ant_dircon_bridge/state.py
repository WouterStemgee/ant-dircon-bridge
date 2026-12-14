"""Live values shared between the ANT+ side and the DirCon server, plus the command hand-off."""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass

from .fec import Command

TRAINER_STALE_S = 3.0  # report 0 W / 0 rpm once trainer data is this old
HR_STALE_S = 5.0
TRAINER_SILENT_S = 5.0  # hold commands once the trainer has sent nothing for this long


@dataclass(frozen=True)
class Snapshot:
    power: int
    cadence: int
    speed_ms: float
    hr: int


class State:
    """Thread-safe latest readings from the trainer and HR strap."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self.lock = threading.Lock()
        self.power = 0
        self.cadence = 0
        self.speed_ms = 0.0
        self.hr = 0
        self.fe_seen = float("-inf")
        self.hr_seen = float("-inf")
        self.target = "none"

    def update_power(self, power: int, cadence: int) -> None:
        with self.lock:
            self.power, self.cadence, self.fe_seen = int(power), int(cadence), self._clock()

    def update_speed(self, speed_ms: float) -> None:
        with self.lock:
            if speed_ms < 65:  # 0xFFFF mm/s means "invalid"
                self.speed_ms = float(speed_ms)
            self.fe_seen = self._clock()

    def update_hr(self, bpm: int) -> None:
        if bpm:
            with self.lock:
                self.hr, self.hr_seen = int(bpm), self._clock()

    def trainer_alive(self) -> bool:
        with self.lock:
            return self._clock() - self.fe_seen < TRAINER_SILENT_S

    def snapshot(self) -> Snapshot:
        with self.lock:
            now = self._clock()
            fe = now - self.fe_seen < TRAINER_STALE_S
            hr = now - self.hr_seen < HR_STALE_S
            return Snapshot(
                self.power if fe else 0,
                self.cadence if fe else 0,
                self.speed_ms if fe else 0.0,
                self.hr if hr else 0,
            )


class Controls:
    """What the app wants the trainer to do. Outlives the ANT+ connection, so a replugged
    stick picks up the last ERG / simulation target again."""

    def __init__(self):
        self.queue: queue.Queue[Command] = queue.Queue()
        self.last: Command | None = None

    def set(self, command: Command) -> None:
        self.last = command
        self.queue.put(command)

    def target_power(self, watts: int) -> None:
        self.set(Command.target_power(watts))

    def simulation(self, grade_pct: float, crr: float) -> None:
        self.set(Command.track(grade_pct, crr))

    def basic_resistance(self, percent: float) -> None:
        self.set(Command.basic(percent))
