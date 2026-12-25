"""An NTC thermistor (10 kohm at 25 degC) from the pin to ground, and its resistor from
3.3 V to the pin: the voltage falls as it gets hotter. R = R25 x exp(B x (1/T - 1/T25))."""

from __future__ import annotations

import math

from . import AnalogPart

T25 = 298.15


class Model(AnalogPart):
    def volts(self, t_ns: int) -> float:
        fixed = self.param("resistor", "ohm", "10 kohm")
        kelvin = max(1.0, self.env.world.at("temperature", t_ns) + 273.15)
        beta = float(self.part.get("beta", 3950))
        ohms = self.param("r25", "ohm", "10 kohm") * math.exp(beta * (1 / kelvin - 1 / T25))
        return self.env.supply * ohms / (fixed + ohms)

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"temperature": self.env.world.at("temperature", t_ns), **super().readings(t_ns)}
