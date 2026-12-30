"""A resistor in series between a pin, or what drives it, and a load: it passes the level
on. domIOT computes no voltage; the value counts for the current of the LED behind it."""

from __future__ import annotations

from . import Env, OutputPart


class Model(OutputPart):
    RAIL = "none"  # its current is the load's

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.duty = 0.0

    def level(self, t_ns: int, role: str, high: bool) -> None:
        self.duty = 100.0 if high else 0.0

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        self.duty, self.hz = duty, freq

    def feeds(self) -> dict[str, float]:
        return {"out": self.duty}
