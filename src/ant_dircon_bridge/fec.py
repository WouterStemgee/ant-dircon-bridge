"""ANT+ FE-C (fitness equipment control) pages: encoding commands and checking confirmations.

Pure functions only, so they can be tested without a radio. Page layouts follow the
ANT+ Fitness Equipment Device Profile.
"""

from __future__ import annotations

from dataclasses import dataclass

PAGE_BASIC_RESISTANCE = 0x30  # 48
PAGE_TARGET_POWER = 0x31  # 49
PAGE_TRACK_RESISTANCE = 0x33  # 51
PAGE_REQUEST = 0x46  # 70
PAGE_COMMAND_STATUS = 0x47  # 71

STATUS_PASS = 0
STATUS_PENDING = 4

# Bytes of the command-status page (71) that echo each command page's data.
ECHO_BYTES = {
    PAGE_TARGET_POWER: (6, 7),
    PAGE_TRACK_RESISTANCE: (5, 6, 7),
    PAGE_BASIC_RESISTANCE: (7,),
}

# Page 70 asking the trainer to send page 71 twice (byte 5: times, byte 7: 0x01 = data page).
REQUEST_COMMAND_STATUS = [PAGE_REQUEST, 0xFF, 0xFF, 0xFF, 0xFF, 0x02, PAGE_COMMAND_STATUS, 0x01]


@dataclass(frozen=True)
class Command:
    """A trainer mode the app asked for. Equal commands are not re-sent until the keepalive."""

    kind: str  # "power", "track" or "basic"
    args: tuple

    @classmethod
    def target_power(cls, watts: int) -> Command:
        return cls("power", (max(0, min(1500, int(watts))),))

    @classmethod
    def track(cls, grade_pct: float, crr: float) -> Command:
        return cls("track", (round(grade_pct, 1), round(crr, 4)))

    @classmethod
    def basic(cls, percent: float) -> Command:
        return cls("basic", (max(0.0, min(100.0, float(percent))),))

    @property
    def label(self) -> str:
        if self.kind == "power":
            return f"ERG {self.args[0]} W"
        if self.kind == "track":
            return f"SIM {self.args[0]:+.1f}%"
        return f"RES {self.args[0]:.0f}%"

    def page(self) -> list[int]:
        """The 8-byte FE-C data page for this command."""
        if self.kind == "power":
            raw = self.args[0] * 4  # 0.25 W units
            return [PAGE_TARGET_POWER, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, raw & 0xFF, (raw >> 8) & 0xFF]
        if self.kind == "track":
            grade, crr = self.args
            raw_grade = int(round((max(-200.0, min(200.0, grade)) + 200.0) * 100))  # 0.01 %, offset -200 %
            raw_crr = 0xFF if crr <= 0 else max(0, min(254, int(round(crr / 0.00005))))  # 5e-5 units
            return [PAGE_TRACK_RESISTANCE, 0xFF, 0xFF, 0xFF, 0xFF, raw_grade & 0xFF, (raw_grade >> 8) & 0xFF, raw_crr]
        raw = int(round(self.args[0] * 2)) & 0xFF  # 0.5 % units
        return [PAGE_BASIC_RESISTANCE, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, raw]


def confirms(status_page: list[int], command_page: list[int]) -> bool:
    """True if a command-status page (71) shows the trainer took this exact command page."""
    if len(status_page) < 8 or status_page[0] != PAGE_COMMAND_STATUS:
        return False
    if status_page[1] != command_page[0] or status_page[3] not in (STATUS_PASS, STATUS_PENDING):
        return False
    return all(status_page[i] == command_page[i] for i in ECHO_BYTES[command_page[0]])
