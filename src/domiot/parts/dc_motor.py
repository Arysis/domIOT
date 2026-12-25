"""A DC motor on one channel of a L298N (or L9110, TB6612) driver: ENA's PWM is
its speed, IN1 and IN2 its direction (both equal: it brakes). The motor has its
own supply."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import Env, OutputPart


class Model(OutputPart):
    RAIL = "none"

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        pins = part.get("pins") or {}
        self.gpios = {pin_number(p): role for role, p in pins.items()}
        self.levels: dict[str, bool] = {}
        self.duty = 100.0 if "ena" not in pins else 0.0

    def pins(self) -> dict[int, str]:
        return dict(self.gpios)

    def level(self, t_ns: int, role: str, high: bool) -> None:
        self.levels[role] = high
        if role == "ena":
            self.duty = 100.0 if high else 0.0

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        if role == "ena":
            self.duty = duty

    def direction(self) -> str:
        in1, in2 = self.levels.get("in1", False), self.levels.get("in2", False)
        if self.duty <= 0 or in1 == in2:
            return "stopped"
        return "forward" if in1 else "reverse"

    def speed(self) -> int:
        """The duty in %, to 5 %: what a person tells apart."""
        return 0 if self.direction() == "stopped" else round(self.duty / 5) * 5

    def state(self) -> dict[str, Any]:
        return {"direction": self.direction(), "speed": self.speed()}

    def text(self) -> str:
        direction = self.direction()
        return direction if direction == "stopped" else f"{direction} {self.speed()} %"
