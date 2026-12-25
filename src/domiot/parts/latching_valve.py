"""A latching solenoid valve: a pulse on one coil opens it, a pulse on the other closes
it, and it stays there without current. The choice for a garden on a battery."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import Env, OutputPart


class Model(OutputPart):
    RAIL = "none"

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.pulse_ns = self.param("pulse", "s", "30 ms") * 1e9
        pins = part.get("pins") or {}
        self.gpios = {pin_number(p): role for role, p in pins.items()}
        self.rose: dict[str, int | None] = {"open": None, "close": None}
        self.is_open = False
        self.moves = 0

    def pins(self) -> dict[int, str]:
        return dict(self.gpios)

    def level(self, t_ns: int, role: str, high: bool) -> None:
        since = self.rose[role]
        if high:
            self.rose[role] = t_ns if since is None else since
            return
        self.rose[role] = None
        if since is None or t_ns - since < self.pulse_ns:
            return  # too short: the plunger did not move
        if self.is_open != (role == "open"):
            self.moves += 1
        self.is_open = role == "open"

    def state(self) -> dict[str, Any]:
        return {"open": self.is_open, "moves": self.moves, "level": 100 if self.is_open else 0}

    def text(self) -> str:
        return "open" if self.is_open else "closed"
