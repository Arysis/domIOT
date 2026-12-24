"""SSD1306 OLED display (Solomon Systech), 128 x 64 or 128 x 32, 0x3C or 0x3D.

Write-only: each write starts with a control byte, 0x00 for commands and 0x40 for
picture data (with the continuation bit 0x80, one byte then another control
byte). The model plays the commands that place the data (addressing modes,
column and page windows, page mode's start addresses) and keeps the picture, the
display on or off and inverted or not."""

from __future__ import annotations

from typing import Any

from . import I2cPart

# Commands and how many bytes follow them
ARGS = {
    0x20: 1, 0x21: 2, 0x22: 2, 0x26: 6, 0x27: 6, 0x29: 5, 0x2A: 5, 0x81: 1, 0x8D: 1,
    0xA3: 2, 0xA8: 1, 0xD3: 1, 0xD5: 1, 0xD9: 1, 0xDA: 1, 0xDB: 1,
}  # fmt: skip


class Model(I2cPart):
    ADDRESSES = (0x3C, 0x3D)
    ARGS = ARGS

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.width = 128
        self.height = int(part.get("height", 64))
        self.pages = self.height // 8
        self.ram = bytearray(self.width * self.pages)
        self.mode = 2  # page addressing after reset
        self.col = 0
        self.page = 0
        self.cols = (0, self.width - 1)
        self.page_range = (0, self.pages - 1)
        self.on = False
        self.inverted = False
        self.pending: list[int] = []  # a command waiting for its arguments
        self.changes = 0

    def device(self, t_ns: int) -> dict[str, Any]:
        return {"replies": {}}

    def write(self, t_ns: int, data: bytes) -> None:
        i = 0
        while i < len(data):
            control = data[i]
            i += 1
            if control & 0x80:  # one byte, then another control byte
                if i < len(data):
                    self._byte(control, data[i])
                i += 1
                continue
            for byte in data[i:]:
                self._byte(control, byte)
            break

    def _byte(self, control: int, byte: int) -> None:
        if control & 0x40:
            self._data(byte)
        else:
            self._command(byte)

    def _command(self, byte: int) -> None:
        if self.pending:
            self.pending.append(byte)
            if len(self.pending) <= self.ARGS[self.pending[0]]:
                return
            self._play(self.pending)
            self.pending = []
            return
        if byte in self.ARGS:
            self.pending = [byte]
            return
        self._play([byte])

    def _play(self, cmd: list[int]) -> None:
        op = cmd[0]
        if op == 0x20:
            self.mode = cmd[1] & 3
        elif op == 0x21:
            self.cols = (cmd[1] & 0x7F, cmd[2] & 0x7F)
            self.col = self.cols[0]
        elif op == 0x22:
            self.page_range = (cmd[1] & 7, cmd[2] & 7)
            self.page = self.page_range[0]
        elif 0xB0 <= op <= 0xB7:
            self.page = op & 7
        elif op <= 0x0F:
            self.col = (self.col & 0xF0) | op
        elif 0x10 <= op <= 0x1F:
            self.col = (self.col & 0x0F) | (op & 0x0F) << 4
        elif op in (0xAE, 0xAF):
            self.on = op == 0xAF
            self.changes += 1
        elif op in (0xA6, 0xA7):
            self.inverted = op == 0xA7
            self.changes += 1

    def _data(self, byte: int) -> None:
        if self.page < self.pages and self.col < self.width:
            index = self.page * self.width + self.col
            if self.ram[index] != byte:
                self.ram[index] = byte
                self.changes += 1
        if self.mode == 2:  # page: the column goes on, the page stays
            self.col = min(self.col + 1, self.width)
            return
        first, last = self.cols
        pfirst, plast = self.page_range
        if self.mode == 0:  # horizontal
            self.col += 1
            if self.col > last:
                self.col = first
                self.page = pfirst if self.page >= plast else self.page + 1
        else:  # vertical
            self.page += 1
            if self.page > plast:
                self.page = pfirst
                self.col = first if self.col >= last else self.col + 1

    def pixels(self) -> list[list[int]]:
        """Rows of 0 and 1, lit as seen (off: all dark)."""
        rows = []
        for y in range(self.height):
            page, bit = divmod(y, 8)
            row = [(self.ram[page * self.width + x] >> bit) & 1 for x in range(self.width)]
            if self.inverted:
                row = [1 - p for p in row]
            rows.append(row if self.on else [0] * self.width)
        return rows

    def frame(self) -> dict[str, Any]:
        bits = bytearray()
        for row in self.pixels():
            for x in range(0, self.width, 8):
                byte = 0
                for b in range(8):
                    byte = byte << 1 | row[x + b]
                bits.append(byte)
        return {"width": self.width, "height": self.height, "bits": bits.hex(), "on": self.on}
