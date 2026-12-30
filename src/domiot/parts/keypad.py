"""Matrix keypad (4x4, or 4x3): a pressed key joins its row to its column.

The emulator joins them as the firmware scans the lines. ``press_<key>`` holds a key
down (star and hash for * and #), ``release`` lets them all go."""

from __future__ import annotations

from typing import Any

from . import Env, LogicPart

PRESS = "press_"
RELEASE = "release"
KEYS = ("123A", "456B", "789C", "*0#D")
NAMES = {"*": "star", "#": "hash"}
ROWS = ("r1", "r2", "r3", "r4")
COLUMNS = ("c1", "c2", "c3", "c4")


def actions(part: dict) -> dict[str, tuple[int, int]]:
    """press_<key> -> its row and its column, for the keys that are wired."""
    wired = part.get("pins") or {}
    return {
        PRESS + NAMES.get(key, key.lower()): (r, c)
        for r, line in enumerate(KEYS)
        for c, key in enumerate(line)
        if ROWS[r] in wired and COLUMNS[c] in wired
    }


def held(part: dict, action: str) -> tuple[int, int] | None:
    """The key an action holds down; None: not one of its actions but release."""
    return actions(part).get(action)


class Model(LogicPart):
    ROLES = (*ROWS, *COLUMNS)

    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.key: tuple[int, int] | None = None

    def place(self, position: Any) -> None:
        self.key = position or None

    def logic(self, t_ns: int) -> dict[str, Any]:
        lines = [bytes(self.pins[r] for r in roles if r in self.pins) for roles in (ROWS, COLUMNS)]
        pressed = "" if self.key is None else "{:x}{:x}".format(*self.key)
        return {"type": "keypad", "rows": lines[0].hex(), "cols": lines[1].hex(),
                "pressed": pressed}  # fmt: skip
