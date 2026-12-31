"""YF-S201 water flow meter: a wheel in the pipe that gives pulses, 7.5 Hz for each litre a
minute (about 450 pulses a litre). It reads the world's flow; the emulator makes the pulses."""

from __future__ import annotations

from typing import Any

from . import Env, LogicPart

STARTS = 1.0  # L/min: below it, the wheel does not turn
MOST = 60.0


class Model(LogicPart):
    ROLES = ()

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.pulses = float(part.get("pulses_per_litre", 450))

    def flow(self, t_ns: int) -> float:
        litres = float(self.env.world.at("flow", t_ns))
        return min(litres, MOST) if litres >= STARTS else 0.0

    def logic(self, t_ns: int) -> dict[str, Any]:
        mhz = round(self.flow(t_ns) * self.pulses / 60 * 1000)
        return {"type": "pulses", "gpio": self.pins["pin"], "mhz": mhz}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"flow": self.flow(t_ns)}
