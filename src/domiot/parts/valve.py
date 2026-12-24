"""Solenoid valve driven through a MOSFET or a relay: open while its pin is active.
Its coil runs from its own supply (12 V); ``board_current`` is what it takes from
the board's 5 V rail, if anything (a relay module's coil)."""

from __future__ import annotations

from typing import Any

from .load import influence
from .relay import Model as Relay


class Model(Relay):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.coil = self.param("board_current", "A", "0 mA")
        self.influence = influence(self)

    def level(self, t_ns: int, role: str, high: bool) -> None:
        super().level(t_ns, role, high)
        if self.influence is not None:
            self.influence.drive(t_ns, float(self.on))

    def state(self) -> dict[str, Any]:
        return {"open": self.on, "changes": self.clicks}

    def text(self) -> str:
        return "open" if self.on else "closed"
