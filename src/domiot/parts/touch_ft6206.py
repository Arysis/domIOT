"""FT6206 capacitive touch panel (FocalTech), 0x38, the one laid on an ILI9341 screen: how
many fingers at 0x02, then the first one's place. A hand touches it (domiot.controls), in
the panel's own pixels: x to the right, y down, the screen held upright."""

from __future__ import annotations

from typing import Any

from . import I2cPart


class Model(I2cPart):
    ADDRESSES = (0x38,)

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.finger: tuple[int, ...] = ()
        self.regs = bytearray(256)
        self.regs[0xA3] = 0x06  # chip id
        self.regs[0xA8] = 0x11  # FocalTech

    def place(self, finger: tuple[int, ...]) -> None:
        self.finger = finger

    def write(self, t_ns: int, data: bytes) -> None:
        for i, byte in enumerate(data[1:]):
            if 0x80 <= data[0] + i < 0xA0:  # its settings, like the threshold
                self.regs[data[0] + i] = byte

    def device(self, t_ns: int) -> dict[str, Any]:
        regs = self.regs
        regs[0x02:0x07] = bytes(5)
        if self.finger:
            x, y = self.finger
            regs[0x02:0x07] = bytes((1, 0x80 | x >> 8, x & 0xFF, y >> 8, y & 0xFF))
        return {"regs": bytes(regs).hex()}

    def text(self, t_ns: int) -> str:
        return "x {}, y {}".format(*self.finger) if self.finger else "no finger"
