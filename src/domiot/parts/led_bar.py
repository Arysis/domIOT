"""A bar of ten LEDs (B10BGR and the like), each on its pin with its resistor."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import OutputPart

LED_V = 2.1


class Model(OutputPart):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.active_low = part.get("active") == "low"
        self.resistor = self.param("resistor", "ohm", "330 ohm")
        self.leds = [0.0] * 10  # the brightness of each, in %

    def pins(self) -> dict[int, str]:
        pins = self.part.get("pins") or {}
        return {pin_number(pin): role for role, pin in pins.items()}

    def level(self, t_ns: int, role: str, high: bool) -> None:
        self.leds[int(role.removeprefix("led")) - 1] = 100.0 if high != self.active_low else 0.0

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        on = 100.0 - duty if self.active_low else duty
        self.leds[int(role.removeprefix("led")) - 1] = on

    def current(self) -> float:
        return (self.env.supply - LED_V) / self.resistor * sum(self.leds) / 100

    def state(self) -> dict[str, Any]:
        return {"bar": [round(x, 1) for x in self.leds]}

    def text(self) -> str:
        return f"{sum(x > 0.05 for x in self.leds)} of {len(self.pins())} lit"
