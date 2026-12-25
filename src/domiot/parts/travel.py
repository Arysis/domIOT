"""What travels between two ends, driven one way or the other: a roller shutter's tubular
motor, a linear actuator, a motorised ball valve. It takes ``travel_time`` from one end to
the other and stops there by itself.

A shutter can have a limit switch at each end (``top`` and ``bottom``), which closes to
ground: the model moves those input pins, at the run's next pause (every 100 ms while the
chip is awake), as a hand does with the parts of domiot.controls."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import Env, OutputPart

# type -> the roles of the pins that open and close it
WAYS = {
    "cover_motor": ("up", "down"),
    "linear_actuator": ("extend", "retract"),
    "motorized_valve": ("open", "close"),
}
# What a person sees: going one way, the other, and at each end
WORDS = {
    "cover_motor": ("opening", "closing", "open", "closed"),
    "linear_actuator": ("extending", "retracting", "extended", "retracted"),
    "motorized_valve": ("opening", "closing", "open", "closed"),
}
DEFAULT_TIME = {"cover_motor": "20 s", "linear_actuator": "10 s", "motorized_valve": "8 s"}


class Model(OutputPart):
    RAIL = "none"

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.time_ns = self.param("travel_time", "s", DEFAULT_TIME[self.type]) * 1e9
        self.active_low = part.get("active", "high") == "low"
        pins = part.get("pins") or {}
        gpios = {role: pin_number(p) for role, p in pins.items()}
        self.limits = {role: gpios[role] for role in ("top", "bottom") if role in gpios}
        self.gpios = {gpios[role]: role for role in WAYS[self.type] if role in gpios}
        self.driven = dict.fromkeys(WAYS[self.type], False)
        self.position = self.param("position", "%", "0 %")  # % open
        self.since = 0
        self.SLICE_NS = 100_000_000 if self.limits else 1_000_000_000

    def pins(self) -> dict[int, str]:
        return dict(self.gpios)

    def way(self) -> int:
        """1 opening, -1 closing, 0 stopped (or both at once)."""
        opens, closes = (self.driven[role] for role in WAYS[self.type])
        return int(opens) - int(closes)

    def at(self, t_ns: int) -> float:
        moved = self.way() * max(0, t_ns - self.since) / self.time_ns * 100
        return max(0.0, min(100.0, self.position + moved))

    def tick(self, t_ns: int) -> None:
        """Time went by: where it is now."""
        if t_ns > self.since:
            self.position, self.since = self.at(t_ns), t_ns

    def level(self, t_ns: int, role: str, high: bool) -> None:
        self.tick(t_ns)
        self.driven[role] = high != self.active_low

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        self.level(t_ns, role, duty >= 50)

    def inputs(self, t_ns: int) -> dict[int, bool]:
        """The limit switches: low when it is at their end."""
        ends = {"top": self.at(t_ns) >= 100, "bottom": self.at(t_ns) <= 0}
        return {gpio: not ends[role] for role, gpio in self.limits.items()}

    def state(self) -> dict[str, Any]:
        moving = 100 if self.way() and 0 < self.position < 100 else 0
        return {"position": round(self.position), "level": moving}

    def text(self) -> str:
        opening, closing, opened, closed = WORDS[self.type]
        way = self.way()
        if all(self.driven.values()):
            return "driven both ways"  # a real shutter motor burns out
        if self.position >= 100 and way >= 0:
            return opened
        if self.position <= 0 and way <= 0:
            return closed
        return {1: opening, -1: closing}.get(way) or f"stopped at {self.position:.0f} %"
