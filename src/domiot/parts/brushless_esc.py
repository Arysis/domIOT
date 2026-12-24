"""A brushless motor behind its electronic speed controller (ESC), driven like a servo:
pulses from ``stop_pulse`` (1000 us) to ``full_pulse`` (2000 us), 50 to 490 Hz.

As on a real one, the motor does not start before the ESC is armed: one second of the
stop pulse. Without pulses it stops, and must be armed again."""

from __future__ import annotations

from typing import Any

from . import Env, OutputPart

ARM_NS = 1_000_000_000
LOW = 5.0  # % of throttle that still counts as stopped


class Model(OutputPart):
    RAIL = "none"
    SLICE_NS = 1_000_000_000

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.stop_us = self.param("stop_pulse", "s", "1000 us") * 1e6
        self.full_us = self.param("full_pulse", "s", "2000 us") * 1e6
        if self.full_us <= self.stop_us:
            raise ValueError("full_pulse must be longer than stop_pulse")
        self.throttle: float | None = None  # %, None without pulses
        self.low_since: int | None = None
        self.armed = False

    def tick(self, t_ns: int) -> None:
        if self.low_since is not None and t_ns - self.low_since >= ARM_NS:
            self.armed = True

    def pwm(self, t_ns: int, role: str, duty: float, freq: float) -> None:
        self.tick(t_ns)
        if freq <= 0 or duty <= 0:
            self.throttle, self.low_since, self.armed = None, None, False
            return
        pulse = duty / 100 / freq * 1e6
        span = self.full_us - self.stop_us
        self.throttle = max(0.0, min(100.0, (pulse - self.stop_us) / span * 100))
        if self.throttle > LOW:
            self.low_since = None
        elif self.low_since is None:
            self.low_since = t_ns

    def speed(self) -> int:
        """The throttle the motor follows, to 5 %."""
        if not self.armed or self.throttle is None or self.throttle <= LOW:
            return 0
        return max(5, round(self.throttle / 5) * 5)

    def state(self) -> dict[str, Any]:
        return {"armed": self.armed, "level": self.speed()}

    def text(self) -> str:
        if self.throttle is None:
            return "no signal"
        if not self.armed:
            return "not armed"
        return f"{self.speed()} %" if self.speed() else "armed"
