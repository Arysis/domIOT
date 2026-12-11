"""BH1750 ambient light sensor (Rohm), 0x23 or 0x5C.

A reading is two bytes, counts = lux x 1.2 x MTreg / 69 (twice that in the H2
modes). The firmware may change MTreg (two one-byte writes, 01000hhh and 011lllll)
just before it reads, with no pause between: the emulator keeps those bytes
("latch") and picks the reply by them and the mode."""

from __future__ import annotations

from typing import Any

from . import I2cPart, clamp

MODES = {0x10: 1, 0x11: 2, 0x13: 1, 0x20: 1, 0x21: 2, 0x23: 1}  # mode -> factor
DEFAULT_MTREG = 69


class Model(I2cPart):
    ADDRESSES = (0x23, 0x5C)

    def device(self, t_ns: int) -> dict[str, Any]:
        lux = self.env.world.at("light", t_ns)
        replies = {}
        for mtreg in range(31, 255):
            key = f"{0x40 | mtreg >> 5:02x}.{0x60 | mtreg & 0x1F:02x}"
            for mode, factor in MODES.items():
                counts = clamp(lux * 1.2 * mtreg / DEFAULT_MTREG * factor, 0, 65535)
                replies[f"{key}.{mode:02x}"] = f"{counts:04x}"
        return {"replies": replies, "latch": ["e0:40:42", "e0:60:65"]}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"light": self.env.world.at("light", t_ns)}
