"""PCF8574 I/O expander (NXP, TI), 0x20 to 0x27, or 0x38 to 0x3F for the PCF8574A: eight
more pins, P0 to P7.

It has no register: a byte written is the level of its pins, and a read gives them back. A
pin written high is held weakly, so a contact to ground can pull it down: that is how it
reads one. For the same reason it lights a LED from 3V3 to its pin, not the other way."""

from __future__ import annotations

from typing import Any

from . import I2cPart


class Model(I2cPart):
    ADDRESSES = (*range(0x20, 0x28), *range(0x38, 0x40))

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.latch = 0xFF  # at power-on
        self.wired: dict[int, bool] = {}

    def write(self, t_ns: int, data: bytes) -> None:
        if data:
            self.latch = data[-1]

    def read(self, channel: str, source: Any) -> None:
        self.wired[int(channel[1:])] = bool(source)

    def place(self, moved: tuple[str, bool]) -> None:
        self.read(*moved)

    def device(self, t_ns: int) -> dict[str, Any]:
        low = sum(1 << n for n, high in self.wired.items() if not high)
        # The answer follows the byte the firmware wrote last, before the next pause too
        return {
            "replies": {f"{b:02x}": f"{b & ~low:02x}" for b in range(256)},
            "default": f"{self.latch & ~low & 0xFF:02x}",
        }

    def feeds(self) -> dict[str, float]:
        return {f"p{n}": 100.0 if self.latch >> n & 1 else 0.0 for n in range(8)}
