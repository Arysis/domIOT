"""A potentiometer between 3.3 V and ground, turned or slid by hand (domiot.controls)."""

from __future__ import annotations

from . import AnalogPart, Env


class Model(AnalogPart):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.percent = self.param("position", "%", "50 %")

    def place(self, percent: float) -> None:
        self.percent = percent

    def volts(self, t_ns: int) -> float:
        return self.env.supply * self.percent / 100

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"position": self.percent, **super().readings(t_ns)}
