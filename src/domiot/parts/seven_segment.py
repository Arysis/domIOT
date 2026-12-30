"""A 7-segment display of one to four digits, driven segment by segment.

One digit has its segments a to g (and the point) on the pins. Several share the segments,
and the firmware lights them in turn, one digit pin at a time: a digit shows what it had
long enough to be seen, and goes dark when it is no longer refreshed."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import Env, OutputPart

MS = 1_000_000
SEEN_NS = MS // 10  # a shorter light is a change going on, pin after pin
KEPT_NS = 100 * MS  # what the eye keeps of a digit lit in turn
SEGMENTS = "abcdefg"
FORWARD_V = {"red": 2.0, "yellow": 2.1, "green": 3.0, "blue": 3.0, "white": 3.0}
# The segments that make a character, a in bit 0; 5 and S look the same, as 0 and O
SHAPES = {
    0x00: " ", 0x3F: "0", 0x06: "1", 0x5B: "2", 0x4F: "3", 0x66: "4", 0x6D: "5", 0x7D: "6",
    0x07: "7", 0x27: "7", 0x7F: "8", 0x6F: "9", 0x67: "9", 0x7C: "b", 0x77: "A", 0x39: "C",
    0x58: "c", 0x5E: "d", 0x79: "E", 0x71: "F", 0x76: "H", 0x74: "h", 0x38: "L", 0x54: "n",
    0x5C: "o", 0x73: "P", 0x50: "r", 0x78: "t", 0x3E: "U", 0x1C: "u", 0x6E: "y", 0x40: "-",
    0x08: "_", 0x63: "°",
}  # fmt: skip


def written(digits: list[int]) -> str:
    """The text of the digits' segments, the point in bit 7; "?" is no character."""
    return "".join(SHAPES.get(d & 0x7F, "?") + ("." if d & 0x80 else "") for d in digits)


class Model(OutputPart):
    SLICE_NS = 100 * MS
    EDGES = (*SEGMENTS, "dp", "d1", "d2", "d3", "d4")

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        pins = part.get("pins") or {}
        self.gpios = {pin_number(p): role for role, p in pins.items()}
        self.anode = part.get("common", "cathode") == "anode"
        self.resistor = self.param("resistor", "ohm", "330 ohm")
        self.drop = FORWARD_V.get(str(part.get("color", "red")), 2.0)
        roles = {*pins, *(part.get("through") or {})}
        self.columns = [n for n in range(1, 5) if f"d{n}" in roles]
        self.lit = 0  # the segments now, the point in bit 7
        # A digit is on while its common pin is on the other side of the LEDs' supply
        self.chosen: set[int] = set()
        self.since = 0
        self.seen = {n: (0, 0) for n in self.columns or [1]}  # digit -> (segments, when)

    def pins(self) -> dict[int, str]:
        return dict(self.gpios)

    def _settle(self, t_ns: int) -> None:
        """What was lit until t: seen, if it lasted."""
        if t_ns - self.since >= SEEN_NS:
            for n in self.chosen if self.columns else (1,):
                self.seen[n] = (self.lit, t_ns)

    def level(self, t_ns: int, role: str, high: bool) -> None:
        self._settle(t_ns)
        on = high != self.anode
        if role[0] == "d" and role != "dp" and role != "d":
            digit = int(role[1:])
            (self.chosen.discard if on else self.chosen.add)(digit)
        else:
            bit = 0x80 if role == "dp" else 1 << SEGMENTS.index(role)
            self.lit = self.lit | bit if on else self.lit & ~bit
        self.since = t_ns

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        self.level(t_ns, role, duty > 50)

    def tick(self, t_ns: int) -> None:
        self._settle(t_ns)
        for n, (segments, when) in self.seen.items():
            if segments and t_ns - when > KEPT_NS:
                self.seen[n] = (0, when)

    def digits(self) -> list[int]:
        return [segments for segments, _ in self.seen.values()]

    def current(self) -> float:
        on = self.lit.bit_count() if self.chosen or not self.columns else 0
        return on * max(0.0, self.env.supply - self.drop) / self.resistor

    def state(self) -> dict[str, Any]:
        return {"digits": self.digits(), "shows": self.text()}

    def text(self) -> str:
        return written(self.digits()).rstrip() or "off"
