"""A LED with its series resistor, on a GPIO or a PWM channel (brightness)."""

from __future__ import annotations

from typing import Any

from . import OutputPart

FORWARD_V = {"red": 2.0, "yellow": 2.1, "orange": 2.1, "green": 3.0, "blue": 3.0, "white": 3.0}
RAIL_V = 3.3


class Model(OutputPart):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.color = str(part.get("color", "red"))
        self.resistor = self.param("resistor", "ohm", "330 ohm")
        self.active_low = part.get("active") == "low"
        self.brightness = 0.0  # %

    def level(self, t_ns: int, role: str, high: bool) -> None:
        self.brightness = 100.0 if high != self.active_low else 0.0

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        self.brightness = 100.0 - duty if self.active_low else duty

    def current(self) -> float:
        vf = FORWARD_V.get(self.color, 2.0)
        return max(0.0, RAIL_V - vf) / self.resistor * self.brightness / 100

    def state(self) -> dict[str, Any]:
        return {"brightness": round(self.brightness, 1), "color": self.color}

    def text(self) -> str:
        if self.brightness >= 99.95:
            return "on"
        return "off" if self.brightness <= 0.05 else f"{self.brightness:.0f} %"
