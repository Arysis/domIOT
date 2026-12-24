"""A relay module: its coil draws while it is on; each change clicks."""

from __future__ import annotations

from typing import Any

from . import OutputPart


class Model(OutputPart):
    RAIL = "5v"

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.active_low = part.get("active", "high") == "low"
        self.coil = self.param("coil_current", "A", "70 mA")
        self.on = False
        self.clicks = 0

    def level(self, t_ns: int, role: str, high: bool) -> None:
        on = high != self.active_low
        if on != self.on:
            self.clicks += 1
        self.on = on

    def feeds(self) -> dict[str, float]:
        return {"no": 100.0 if self.on else 0.0, "nc": 0.0 if self.on else 100.0}

    def current(self) -> float:
        return self.coil if self.on else 0.0

    def state(self) -> dict[str, Any]:
        return {"on": self.on, "clicks": self.clicks}

    def text(self) -> str:
        return "on" if self.on else "off"
