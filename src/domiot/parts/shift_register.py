"""A 74HC595 shift register: three pins of the board make eight outputs.

Each rising edge of the clock takes the level of the data pin in, and a rising edge of
the latch shows the eight bits taken last on Q0 to Q7. With shiftOut(..., MSBFIRST, b), Qn
is the bit n of b. Q7S gives the oldest bit to the data pin of a next register, on the
same clock and latch. While the optional OE pin is high, the outputs are off."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import Env, OutputPart


class Model(OutputPart):
    RAIL = "none"  # a few uA
    EDGES = ("data", "clock", "latch")

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        pins = part.get("pins") or {}
        self.gpios = {pin_number(p): role for role, p in pins.items()}
        self.levels = dict.fromkeys(("data", "clock", "latch"), False)
        self.bits = 0  # taken in, the oldest in bit 7
        self.shown = 0  # on the outputs
        self.dark = 0.0  # % of the time OE turns them off

    def pins(self) -> dict[int, str]:
        return dict(self.gpios)

    def level(self, t_ns: int, role: str, high: bool) -> None:
        if role == "oe":
            self.dark = 100.0 if high else 0.0
            return
        rises = high and not self.levels[role]
        self.levels[role] = high
        if rises and role == "clock":
            self.bits = (self.bits << 1 | self.levels["data"]) & 0xFF
        elif rises and role == "latch":
            self.shown = self.bits

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        if role == "oe":  # the usual way to dim what it drives
            self.dark, self.hz = duty, freq

    def feeds(self) -> dict[str, float]:
        lit = 100.0 - self.dark
        out = {f"q{n}": lit if self.shown >> n & 1 else 0.0 for n in range(8)}
        return out | {"q7s": 100.0 if self.bits & 0x80 else 0.0}

    def state(self) -> dict[str, Any]:
        return {"on": [n for n in range(8) if self.shown >> n & 1], "value": self.shown}

    def text(self) -> str:
        on = [f"q{n}" for n in range(8) if self.shown >> n & 1]
        return ", ".join(on) + " on" if on and self.dark < 100 else "off"
