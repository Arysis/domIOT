"""MAX7219 LED matrices, 8 x 8 each, in a chain on SPI: 16 bits per module, a register then
its value, the farthest module's first. A row register's bit 7 is the left LED.

The chip takes them when its chip select rises. The model has every module's words by then:
it counts 2 bytes per module, as every driver sends them."""

from __future__ import annotations

from typing import Any

from . import SpiPart

NOOP, DECODE, INTENSITY, SCAN, SHUTDOWN, TEST = 0x00, 0x09, 0x0A, 0x0B, 0x0C, 0x0F


class Model(SpiPart):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.count = int(part.get("modules", 1))
        self.rows = [bytearray(8) for _ in range(self.count)]
        self.regs = [{SHUTDOWN: 0, SCAN: 7, TEST: 0} for _ in range(self.count)]
        self.pending = bytearray()
        self.shown = self._bits()
        self.changes = 0

    def write(self, t_ns: int, data: bytes, dc: bool) -> None:
        self.pending += data
        size = 2 * self.count
        while len(self.pending) >= size:
            words, self.pending = self.pending[:size], self.pending[size:]
            for i in range(self.count):
                self._word(self.count - 1 - i, words[2 * i] & 0x0F, words[2 * i + 1])
        bits = self._bits()
        if bits != self.shown:
            self.shown = bits
            self.changes += 1

    def _word(self, module: int, register: int, value: int) -> None:
        if 1 <= register <= 8:
            self.rows[module][register - 1] = value
        elif register != NOOP:
            self.regs[module][register] = value

    def _row(self, module: int, y: int) -> int:
        regs = self.regs[module]
        if regs[TEST] & 1:
            return 0xFF
        lit = regs[SHUTDOWN] & 1 and y <= regs[SCAN] & 7
        return self.rows[module][y] if lit else 0

    def _bits(self) -> bytes:
        return bytes(self._row(m, y) for y in range(8) for m in range(self.count))

    def frame(self) -> dict[str, Any]:
        on = any(regs[SHUTDOWN] & 1 or regs[TEST] & 1 for regs in self.regs)
        return {"width": 8 * self.count, "height": 8, "bits": self.shown.hex(), "on": on}
