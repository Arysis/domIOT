"""Two small DC motors on a DRV8833: each has two pins, and the PWM is on the one that
gives its direction. Both high brakes, both low coasts."""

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
        self.duty = dict.fromkeys(("ain1", "ain2", "bin1", "bin2"), 0.0)
        self.motors = ["A", "B"] if "bin1" in pins or "bin2" in pins else ["A"]

    def pins(self) -> dict[int, str]:
        return dict(self.gpios)

    def level(self, t_ns: int, role: str, high: bool) -> None:
        self.duty[role] = 100.0 if high else 0.0

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        self.duty[role] = duty

    def speed(self, motor: str) -> int:
        """% to 5 %, negative in reverse."""
        side = motor.lower()
        return round((self.duty[f"{side}in1"] - self.duty[f"{side}in2"]) / 5) * 5

    def state(self) -> dict[str, Any]:
        speeds = {m: self.speed(m) for m in self.motors}
        return {"speeds": speeds, "level": max(map(abs, speeds.values()))}

    def text(self) -> str:
        said = []
        for motor in self.motors:
            speed = self.speed(motor)
            way = f"{'forward' if speed > 0 else 'reverse'} {abs(speed)} %" if speed else "stopped"
            said.append(f"{motor} {way}")
        return ", ".join(said)
