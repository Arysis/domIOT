"""LCD 16 x 2 or 20 x 4 (Hitachi HD44780) behind a PCF8574 I2C backpack.

Each byte the firmware writes sets the expander's 8 outputs: P0 RS, P1 RW, P2 E,
P3 the backlight, P4 to P7 the LCD's D4 to D7. The LCD takes D4-D7 when E falls.
It starts in 8-bit mode, where one nibble is a whole command (the 0x3, 0x3, 0x3,
0x2 of the 4-bit start-up); after "function set 4-bit" it takes two nibbles per
byte, high first. The model plays the commands that place the text (clear, home,
entry mode, display on/off, set DDRAM address) and keeps the screen's characters.
"""

from __future__ import annotations

from typing import Any

from . import I2cPart

RS, E, BACKLIGHT = 0x01, 0x04, 0x08
# DDRAM address of the start of rows 1 and 2; rows 3 and 4 follow them on
ROW_START = (0x00, 0x40)
# HD44780 ROM A00: the ASCII range, plus a few common symbols
SPECIAL = {0x5C: "¥", 0x7E: "→", 0x7F: "←", 0xDF: "°", 0xE4: "µ", 0xF4: "Ω"}


class Model(I2cPart):
    ADDRESSES = (0x27, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26,
                 0x38, 0x39, 0x3A, 0x3B, 0x3C, 0x3D, 0x3E, 0x3F)  # fmt: skip

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.columns = int(part.get("columns", 16))
        self.rows = int(part.get("rows", 2))
        self.ddram = bytearray(b" " * 0x80)
        self.addr = 0
        self.step = 1  # entry mode: +1 or -1
        self.four_bit = False
        self.high: int | None = None  # the first nibble of a byte in 4-bit mode
        self.port = 0xFF
        self.on = False
        self.backlight = False
        self.changes = 0

    def device(self, t_ns: int) -> dict[str, Any]:
        # A read gives the port's pins: the last value written (the busy flag is
        # never set, the model is always ready)
        return {"replies": {}, "default": f"{self.port:02x}"}

    def write(self, t_ns: int, data: bytes) -> None:
        before = (self.text(), self.backlight)
        for byte in data:
            if self.port & E and not byte & E and not byte & 0x02:  # E falls, a write
                self._nibble(byte >> 4, bool(byte & RS))
            self.port = byte
            self.backlight = bool(byte & BACKLIGHT)
        if (self.text(), self.backlight) != before:
            self.changes += 1

    def _nibble(self, nibble: int, data: bool) -> None:
        if not self.four_bit:
            self._byte(nibble << 4, data)
            return
        if self.high is None:
            self.high = nibble
            return
        value, self.high = (self.high << 4) | nibble, None
        self._byte(value, data)

    def _byte(self, value: int, data: bool) -> None:
        if data:
            self.ddram[self.addr & 0x7F] = value
            self.addr = (self.addr + self.step) & 0x7F
        elif value & 0x80:  # set DDRAM address
            self.addr = value & 0x7F
        elif value & 0x40:  # set CGRAM address: custom characters, not drawn
            pass
        elif value & 0x20:  # function set
            self.four_bit = not value & 0x10
            self.high = None
        elif value & 0x08:  # display on/off
            self.on = bool(value & 0x04)
        elif value & 0x04:  # entry mode
            self.step = 1 if value & 0x02 else -1
        elif value & 0x02:  # home
            self.addr = 0
        elif value & 0x01:  # clear
            self.ddram[:] = b" " * 0x80
            self.addr, self.step = 0, 1

    def lines(self) -> list[str]:
        out = []
        for row in range(self.rows):
            start = ROW_START[row] if row < 2 else ROW_START[row - 2] + self.columns
            raw = self.ddram[start : start + self.columns]
            out.append("".join(SPECIAL.get(b, chr(b) if 0x20 <= b < 0x7F else " ") for b in raw))
        return out

    def text(self) -> str:
        return " | ".join(line.rstrip() for line in self.lines()) if self.on else ""

    def frame(self) -> dict[str, Any] | None:
        return {
            "format": "text", "lines": self.lines() if self.on else [" " * self.columns] * self.rows,
            "backlight": self.backlight, "on": self.on,
        }  # fmt: skip
