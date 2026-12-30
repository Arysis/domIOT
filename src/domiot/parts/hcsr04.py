"""HC-SR04 ultrasonic distance sensor: the world's distance, from 2 cm to 4 m.

ECHO stays high for as long as the sound takes to go and come back, which depends on the
air's temperature. The emulator times it (``logic_dev``)."""

from __future__ import annotations

from typing import Any

from . import Env, LogicPart

NEAREST_M, REACH_M = 0.02, 4.0


class Model(LogicPart):
    ROLES = ("trig", "echo")

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.reach = self.param("reach", "m", "4 m")

    def echo_ns(self, t_ns: int) -> int:
        """0: no echo."""
        metres = float(self.env.world.at("distance", t_ns))
        if metres > self.reach:
            return 0
        speed = 331.3 + 0.606 * float(self.env.world.at("temperature", t_ns))
        return round(2 * max(NEAREST_M, metres) / speed * 1e9)

    def logic(self, t_ns: int) -> dict[str, Any]:
        return {"type": "hcsr04", **self.pins, "echo_ns": self.echo_ns(t_ns)}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"distance": self.env.world.at("distance", t_ns)}
