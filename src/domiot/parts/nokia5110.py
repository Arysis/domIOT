"""Nokia 5110 / 3310 screen on SPI (Philips PCD8544), 84 x 48, dark on light. Commands with
D/C low, then bytes of eight dots, top one first, with D/C high."""

from __future__ import annotations

from typing import Any

from . import SpiPart

WIDTH, BANKS = 84, 6


class Model(SpiPart):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.ram = bytearray(WIDTH * BANKS)
        self.x, self.y = 0, 0
        self.extended = self.vertical = False
        self.asleep = True
        self.control = 0x08  # blank
        self.changes = 0

    def write(self, t_ns: int, data: bytes, dc: bool) -> None:
        for byte in data:
            if dc:
                self._data(byte)
            else:
                self._command(byte)

    def _command(self, byte: int) -> None:
        if byte & 0xF8 == 0x20:
            self.asleep = bool(byte & 4)
            self.vertical, self.extended = bool(byte & 2), bool(byte & 1)
        elif self.extended:
            return  # contrast, bias, temperature
        elif byte & 0x80:
            self.x = min(byte & 0x7F, WIDTH - 1)
        elif byte & 0xF8 == 0x40:
            self.y = min(byte & 7, BANKS - 1)
        elif byte & 0xFA == 0x08 and self.control != byte:
            self.control = byte
            self.changes += 1

    def _data(self, byte: int) -> None:
        at = self.y * WIDTH + self.x
        if self.ram[at] != byte:
            self.ram[at] = byte
            self.changes += 1
        if self.vertical:
            self.y = (self.y + 1) % BANKS
            self.x = (self.x + (self.y == 0)) % WIDTH
        else:
            self.x = (self.x + 1) % WIDTH
            self.y = (self.y + (self.x == 0)) % BANKS

    def _dot(self, x: int, y: int) -> bool:
        if self.asleep or self.control == 0x08:
            return False
        if self.control == 0x09:  # every dot
            return True
        return bool(self.ram[y // 8 * WIDTH + x] >> (y % 8) & 1) != (self.control == 0x0D)

    def frame(self) -> dict[str, Any]:
        bits = bytearray()
        for y in range(8 * BANKS):
            row = sum(self._dot(x, y) << (87 - x) for x in range(WIDTH))
            bits += row.to_bytes(11, "big")  # 84 dots, then 4 of padding
        return {"width": WIDTH, "height": 8 * BANKS, "bits": bits.hex(),
                "on": not self.asleep, "ink": True}  # fmt: skip
