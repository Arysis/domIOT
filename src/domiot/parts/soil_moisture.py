"""Capacitive soil moisture sensor (v1.2 and the like): its output falls as the soil
gets wetter, from ``dry`` (in air) to ``wet`` (in water), in a straight line of the
world's soil_moisture."""

from __future__ import annotations

from . import AnalogPart


class Model(AnalogPart):
    def volts(self, t_ns: int) -> float:
        dry = self.param("dry", "V", "2.5 V")
        wet = self.param("wet", "V", "1.1 V")
        moisture = max(0.0, min(100.0, self.env.world.at("soil_moisture", t_ns)))
        return dry + (wet - dry) * moisture / 100

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"soil_moisture": self.env.world.at("soil_moisture", t_ns), **super().readings(t_ns)}
