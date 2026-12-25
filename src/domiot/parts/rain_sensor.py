"""Rain sensor plate with its comparator board (YL-83, FC-37), analog output: the
water between the tracks pulls the output down, from the supply when dry to about
a fifth of it when the plate streams (the world's rain, % of the plate wet)."""

from __future__ import annotations

from . import AnalogPart


class Model(AnalogPart):
    def volts(self, t_ns: int) -> float:
        supply = self.param("supply", "V", f"{self.env.supply} V")
        wet = max(0.0, min(100.0, self.env.world.at("rain", t_ns))) / 100
        return supply * (1 - 0.8 * wet)

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"rain": self.env.world.at("rain", t_ns), **super().readings(t_ns)}
