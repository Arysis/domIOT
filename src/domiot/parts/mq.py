"""MQ gas sensors (Winsen/Hanwei) on their usual module: the sensing resistor Rs
falls as the gas rises, Rs/R0 = A x ppm^B from the datasheet's curve, and the module
gives Vc x RL / (RL + Rs). Most modules run at 5 V: ``scale`` is the divider that
brings the output down for the ESP32's ADC (2/3 by default, 10 k over 20 k).

MQ-2: smoke and LPG, the world's gas. MQ-135: air quality, the world's co2. The
heater draws about 150 mA from the 5 V rail all the time (not counted yet:
mains-powered projects)."""

from __future__ import annotations

from . import AnalogPart, Env

# Per type: (quantity, A, B, R0 / RL), fitted on the datasheets' curves
CURVES = {
    "mq2": ("gas", 21.3, -0.47, 1.0),  # LPG, Rs/R0 about 9.8 in clean air
    "mq135": ("co2", 110.47, -2.862, 1.0),  # Rs/R0 = (ppm / 110.47) ^ (1 / -2.862)
}


class Model(AnalogPart):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.quantity, self.a, self.b, self.r0 = CURVES[self.type]

    def ratio(self, ppm: float) -> float:
        """Rs / R0 at ppm (clean air below the curve's start)."""
        if self.type == "mq135":
            return float((max(ppm, 1.0) / self.a) ** (1 / self.b))
        return min(9.8, self.a * max(ppm, 1.0) ** self.b) if ppm > 0 else 9.8

    def volts(self, t_ns: int) -> float:
        supply = self.param("supply", "V", "5 V")
        scale = float(self.part.get("scale", 2 / 3))
        rs = self.ratio(float(self.env.world.at(self.quantity, t_ns))) * self.r0  # in RL
        return supply * 1 / (1 + rs) * scale

    def readings(self, t_ns: int) -> dict[str, float]:
        return {self.quantity: self.env.world.at(self.quantity, t_ns), **super().readings(t_ns)}
