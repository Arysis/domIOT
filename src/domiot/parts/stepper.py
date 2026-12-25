"""Stepper motors (M17). ``stepper_a4988`` is a step/dir driver (A4988, DRV8825):
each rising edge of STEP moves it one step, DIR high forward. ``stepper_uln2003``
is a 28BYJ-48 on its ULN2003 board: the firmware sets the four coils in turn, and
the order of the patterns gives the direction (half steps, 4096 a turn).

The timeline shows the position in turns, to the tenth: a move of a few hundred
steps is a few lines, not one per step."""

from __future__ import annotations

from typing import Any

from ..catalogue import pin_number
from . import Env, OutputPart

# The eight half-step patterns of the coils (in1..in4), in the forward order
HALF_STEPS = [0b1000, 0b1100, 0b0100, 0b0110, 0b0010, 0b0011, 0b0001, 0b1001]


class Model(OutputPart):
    RAIL = "5v"

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.uln = self.type == "stepper_uln2003"
        default = 4096 if self.uln else 200
        self.per_turn = int(part.get("steps_per_turn", default))
        pins = part.get("pins") or {}
        self.gpios = {pin_number(p): role for role, p in pins.items()}
        self.levels: dict[str, bool] = {}
        self.position = 0
        self.phase: int | None = None

    def pins(self) -> dict[int, str]:
        return dict(self.gpios)

    def level(self, t_ns: int, role: str, high: bool) -> None:
        before = self.levels.get(role, False)
        self.levels[role] = high
        if not self.uln:
            if role == "step" and high and not before and not self.levels.get("enable", False):
                self.position += 1 if self.levels.get("dir", False) else -1
            return
        coils = sum(1 << (3 - i) for i, r in enumerate(("in1", "in2", "in3", "in4"))
                    if self.levels.get(r))  # fmt: skip
        if coils not in HALF_STEPS:
            return  # between two patterns, or off
        phase = HALF_STEPS.index(coils)
        if self.phase is not None:
            delta = (phase - self.phase) % 8
            self.position += delta if delta <= 4 else delta - 8
        self.phase = phase

    def turns(self) -> float:
        return self.position / self.per_turn

    def current(self) -> float:
        on = sum(self.levels.get(r, False) for r in ("in1", "in2", "in3", "in4"))
        return 0.07 * on if self.uln else 0.0  # an A4988's motor has its own supply

    def state(self) -> dict[str, Any]:
        return {"steps": self.position, "turns": round(self.turns(), 3)}

    def text(self) -> str:
        return f"{self.turns():.1f} turns"
