"""A hobby servo (SG90): the PWM's pulse width, 500 to 2500 us, gives 0 to 180 deg."""

from __future__ import annotations

from typing import Any

from . import OutputPart


class Model(OutputPart):
    RAIL = "5v"

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.min_us = self.param("min_pulse", "s", "500 us") * 1e6
        self.max_us = self.param("max_pulse", "s", "2500 us") * 1e6
        self.angle: float | None = None
        self.moving = False

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        if freq <= 0 or duty <= 0:
            self.moving = False
            return  # no pulses: the servo holds where it is, loose
        pulse = duty / 100 / freq * 1e6
        span = self.max_us - self.min_us
        angle = max(0.0, min(180.0, (pulse - self.min_us) / span * 180))
        self.moving = self.angle is None or abs(angle - self.angle) > 0.5
        self.angle = angle

    def current(self) -> float:
        return 0.15 if self.moving else 0.01

    def state(self) -> dict[str, Any]:
        return {"angle": None if self.angle is None else round(self.angle, 1)}

    def text(self) -> str | None:
        return None if self.angle is None else f"{self.angle:.0f} deg"
