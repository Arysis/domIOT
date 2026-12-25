"""A board of up to eight relays, one pin each; most are on when their pin is low."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import Env, OutputPart


class Model(OutputPart):
    RAIL = "5v"

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.active_low = part.get("active", "low") == "low"
        self.coil = self.param("coil_current", "A", "70 mA")
        pins = part.get("pins") or {}
        self.gpios = {pin_number(p): role for role, p in pins.items()}
        self.on: set[int] = set()

    def pins(self) -> dict[int, str]:
        return dict(self.gpios)

    def level(self, t_ns: int, role: str, high: bool) -> None:
        relay = int(role.removeprefix("in"))
        if high != self.active_low:
            self.on.add(relay)
        else:
            self.on.discard(relay)

    def feeds(self) -> dict[str, float]:
        return {f"k{n}": 100.0 if n in self.on else 0.0 for n in range(1, 9)}

    def current(self) -> float:
        return self.coil * len(self.on)

    def state(self) -> dict[str, Any]:
        return {"on": sorted(self.on), "level": 100 if self.on else 0}

    def text(self) -> str:
        return ", ".join(map(str, sorted(self.on))) + " on" if self.on else "off"
