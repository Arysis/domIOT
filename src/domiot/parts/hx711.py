"""HX711 amplifier and its load cell: the world's weight, in counts of 24 bits.

``zero`` is what it reads with nothing on the scale and ``scale`` the counts for a gram:
no two load cells have the same, so a program weighs an empty scale, then a known weight."""

from __future__ import annotations

from typing import Any

from . import Env, LogicPart, clamp

FULL = 1 << 23


class Model(LogicPart):
    ROLES = ("sck", "dout")

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.scale = float(part.get("scale", 420))
        self.zero = float(part.get("zero", 84000))
        self.rated = self.param("max_weight", "g", "5 kg")

    def weight(self, t_ns: int) -> float:
        return min(float(self.env.world.at("weight", t_ns)), self.rated * 1.5)

    def logic(self, t_ns: int) -> dict[str, Any]:
        value = clamp(self.zero + self.scale * self.weight(t_ns), -FULL, FULL - 1)
        return {"type": "hx711", **self.pins, "value": value}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"weight": self.weight(t_ns)}
