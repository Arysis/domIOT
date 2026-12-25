"""A RGB LED, three pins (red, green, blue), common cathode or anode."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import OutputPart

ROLES = ("red", "green", "blue")
FORWARD_V = {"red": 2.0, "green": 3.0, "blue": 3.0}


class Model(OutputPart):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.anode = part.get("common") == "anode"
        self.resistor = self.param("resistor", "ohm", "220 ohm")
        self.value = {role: 0.0 for role in ROLES}  # 0 to 1

    def pins(self) -> dict[int, str]:
        pins = self.part.get("pins") or {}
        return {pin_number(pins[r]): r for r in ROLES if r in pins}

    def level(self, t_ns: int, role: str, high: bool) -> None:
        self.value[role] = 1.0 if high != self.anode else 0.0

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        self.value[role] = (100.0 - duty if self.anode else duty) / 100

    def current(self) -> float:
        return sum(
            max(0.0, self.env.supply - FORWARD_V[r]) / self.resistor * v
            for r, v in self.value.items()
        )

    def rgb(self) -> tuple[int, int, int]:
        return tuple(round(255 * self.value[r]) for r in ROLES)  # type: ignore[return-value]

    def state(self) -> dict[str, Any]:
        return {"rgb": "#{:02x}{:02x}{:02x}".format(*self.rgb())}

    def text(self) -> str:
        return "off" if not any(self.rgb()) else "#{:02x}{:02x}{:02x}".format(*self.rgb())
