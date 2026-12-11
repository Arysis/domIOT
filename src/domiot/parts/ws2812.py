"""A WS2812 (NeoPixel) strip or ring: the firmware's RMT transmission, 24 bits per
LED in green, red, blue order; a bit is a 1 when its high time is the longer."""

from __future__ import annotations

from typing import Any

from . import OutputPart

IDLE_A = 0.001  # each LED's own draw, dark
FULL_A = 0.020  # each colour at full


class Model(OutputPart):
    RAIL = "5v"

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.count = int(part.get("count", 8))
        self.colors = [(0, 0, 0)] * self.count

    def rmt(
        self, t_ns: int, role: str, symbols: list[tuple[int, int, int, int]], tick_ns: float
    ) -> None:
        bits = [1 if l0 and d0 > d1 else 0 for l0, d0, _, d1 in symbols if d0 and d1]
        colors = []
        for i in range(0, min(len(bits) // 24, self.count) * 24, 24):
            value = int("".join(map(str, bits[i : i + 24])), 2)
            g, r, b = value >> 16, (value >> 8) & 0xFF, value & 0xFF
            colors.append((r, g, b))
        self.colors = colors + self.colors[len(colors) :]

    def current(self) -> float:
        return self.count * IDLE_A + sum(sum(c) / 255 * FULL_A for c in self.colors)

    def state(self) -> dict[str, Any]:
        return {"leds": ["#{:02x}{:02x}{:02x}".format(*c) for c in self.colors]}

    def text(self) -> str:
        lit = [c for c in self.colors if any(c)]
        if not lit:
            return "off"
        first = "#{:02x}{:02x}{:02x}".format(*lit[0])
        same = all(c == lit[0] for c in lit)
        return f"{len(lit)} of {self.count} lit, " + (first if same else f"{first} and others")
