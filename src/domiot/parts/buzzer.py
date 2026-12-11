"""A buzzer: active (it beeps while its pin is high) or passive (it plays the PWM's
frequency while the duty is not zero)."""

from __future__ import annotations

from typing import Any

from . import OutputPart

ACTIVE_HZ = 2300.0


class Model(OutputPart):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.passive = part.get("kind", "active") == "passive"
        self.tone = 0.0  # Hz, 0 when silent

    def level(self, t_ns: int, role: str, high: bool) -> None:
        if not self.passive:
            self.tone = ACTIVE_HZ if high else 0.0

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        self.tone = freq if 0 < duty < 100 else 0.0

    def current(self) -> float:
        return 0.03 if self.tone else 0.0

    def state(self) -> dict[str, Any]:
        return {"tone_hz": round(self.tone)}

    def text(self) -> str:
        return f"{self.tone:.0f} Hz" if self.tone else "silent"
