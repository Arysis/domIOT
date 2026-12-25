"""A photoresistor module (GL5528): the cell from the pin to ground, its resistor from 3.3 V
to the pin, so that the voltage falls as the light grows.
R = R10 x (10 lx / light) ^ gamma, the datasheet's straight line on a logarithmic scale."""

from __future__ import annotations

from . import AnalogPart

DARK_LX = 0.01  # about 1 Mohm: a photoresistor is never open


class Model(AnalogPart):
    def ohms(self, light: float) -> float:
        gamma = float(self.part.get("gamma", 0.7))
        return self.param("r10", "ohm", "20 kohm") * float((10 / max(light, DARK_LX)) ** gamma)

    def volts(self, t_ns: int) -> float:
        fixed = self.param("resistor", "ohm", "10 kohm")
        ohms = self.ohms(self.env.world.at("light", t_ns))
        return self.env.supply * ohms / (fixed + ohms)

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"light": self.env.world.at("light", t_ns), **super().readings(t_ns)}
