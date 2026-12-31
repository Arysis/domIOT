"""SCT-013 current clamp around a mains wire, on its small board: a sine at 50 Hz about the
middle of the supply, whose height follows the current. It reads the world's power."""

from __future__ import annotations

import math
from typing import Any

from ..adc import mv_to_raw
from . import AnalogPart, Env

AROUND_MV = 300


class Model(AnalogPart):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.full = self.param("range", "A", "30 A")
        self.output = self.param("signal", "V", "1 V")
        self.voltage = self.param("voltage", "V", "230 V")
        self.frequency = self.param("frequency", "Hz", "50 Hz")
        self.middle = env.supply / 2

    def amperes(self, t_ns: int) -> float:
        """The current in the wire (RMS)."""
        return max(0.0, float(self.env.world.at("power", t_ns))) / self.voltage

    def volts(self, t_ns: int) -> float:
        """The mean: what a slow meter would read."""
        return self.middle

    def logic(self, t_ns: int) -> dict[str, Any]:
        peak_mv = self.amperes(t_ns) / self.full * self.output * math.sqrt(2) * 1000
        middle_mv = self.middle * 1000
        low, middle, high = (
            mv_to_raw(middle_mv + d, self.env.chip, self.gpio) for d in (-AROUND_MV, 0, AROUND_MV)
        )
        slope = (high - low) / (2 * AROUND_MV)  # counts for a millivolt, around the middle
        return {"type": "wave", "gpio": self.gpio, "middle": middle * 1000,
                "swing": round(peak_mv * slope * 1000), "mhz": round(self.frequency * 1000)}  # fmt: skip

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"current": round(self.amperes(t_ns), 3)}
