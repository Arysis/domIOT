"""A continuous rotation servo (FS90R): the pulse sets its speed, 1.5 ms stops it."""

from __future__ import annotations

from typing import Any

from . import Env, OutputPart


class Model(OutputPart):
    RAIL = "5v"

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.speed = 0  # %, to 5 %: negative in reverse

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        if freq <= 0 or duty <= 0:
            self.speed = 0
            return
        pulse = duty / 100 / freq * 1e6
        self.speed = round(max(-100.0, min(100.0, (pulse - 1500) / 5)) / 5) * 5

    def current(self) -> float:
        return 0.15 if self.speed else 0.01

    def state(self) -> dict[str, Any]:
        return {"speed": self.speed, "level": abs(self.speed)}

    def text(self) -> str:
        if not self.speed:
            return "stopped"
        return f"{'forward' if self.speed > 0 else 'reverse'} {abs(self.speed)} %"
