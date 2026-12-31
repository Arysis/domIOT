"""TM1637 display: four 7-segment digits on two wires, with the colon of a clock.

The emulator receives what the firmware writes and answers it; it tells the digits and the
brightness when they change."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import Env, OutputPart
from .seven_segment import written

ON = 0x08
# Of the driver's pulse width, for each brightness
DUTY = (1, 2, 4, 10, 11, 12, 13, 14)
SEGMENT_A = 0.008


class Model(OutputPart):
    RAIL = "3v3"

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.wires = {role: pin_number(pin) for role, pin in (part.get("pins") or {}).items()}
        self.lit = [0, 0, 0, 0]
        self.control = 0

    def pins(self) -> dict[int, str]:
        return {}  # the emulator listens to them

    def logic(self, t_ns: int) -> dict[str, Any]:
        return {"type": "tm1637", **self.wires}

    def told(self, msg: dict[str, Any]) -> None:
        self.lit = list(bytes.fromhex(str(msg["digits"]))[:4])
        self.control = int(msg["control"])

    @property
    def on(self) -> bool:
        return bool(self.control & ON)

    @property
    def colon(self) -> bool:
        return self.on and bool(self.lit[1] & 0x80)

    def digits(self) -> list[int]:
        return [d & 0x7F if self.on else 0 for d in self.lit]

    def current(self) -> float:
        """Its digits are lit in turn: a quarter of the time each."""
        segments = sum(d.bit_count() for d in self.digits()) + 2 * self.colon
        return segments * SEGMENT_A / 4 * DUTY[self.control & 7] / 16

    def state(self) -> dict[str, Any]:
        return {
            "digits": self.digits(), "colon": self.colon,
            "level": (self.control & 7) + 1 if self.on else 0, "shows": self.text(),
        }  # fmt: skip

    def text(self) -> str:
        shown = written(self.digits())
        if self.colon:
            shown = f"{shown[:2]}:{shown[2:]}"
        return shown if shown.strip() else "off"
