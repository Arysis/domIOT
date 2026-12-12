"""E-paper screen with an SSD1680 or SSD1681 controller (black and white), on SPI.

The firmware sends a command byte with D/C low, then its arguments with D/C high.
The model plays the commands that place the picture (data entry mode, RAM X and Y
windows and counters, write RAM) and shows the black and white RAM when the
firmware starts an update (0x20, master activation). In that RAM a 1 is white."""

from __future__ import annotations

from typing import Any

from . import SpiPart

# Commands and how many argument bytes they keep (the others are taken and dropped)
SW_RESET, ENTRY, X_WINDOW, Y_WINDOW, X_COUNTER, Y_COUNTER = 0x12, 0x11, 0x44, 0x45, 0x4E, 0x4F
WRITE_BW, WRITE_RED, ACTIVATE, DEEP_SLEEP = 0x24, 0x26, 0x20, 0x10


class Model(SpiPart):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.width = int(part.get("width", 200))
        self.height = int(part.get("height", 200))
        self.stride = (self.width + 7) // 8
        self.ram = bytearray(b"\xff" * self.stride * self.height)
        self.shown: bytes | None = None
        self.cmd: int | None = None
        self.args = bytearray()
        self.changes = 0
        self._reset()

    def _reset(self) -> None:
        self.entry = 0x03  # X then Y, both increasing
        self.x_range = (0, self.stride - 1)
        self.y_range = (0, self.height - 1)
        self.x, self.y = 0, 0

    def write(self, t_ns: int, data: bytes, dc: bool) -> None:
        if not dc:
            for byte in data:  # each byte a command
                self.cmd, self.args = byte, bytearray()
                self._command()
            return
        for byte in data:
            if self.cmd in (WRITE_BW, WRITE_RED):
                self._ram(byte)
            else:
                self.args.append(byte)
                self._arguments()

    def _command(self) -> None:
        if self.cmd == SW_RESET:
            self._reset()
        elif self.cmd == ACTIVATE:
            self.shown = bytes(self.ram)
            self.changes += 1

    def _arguments(self) -> None:
        a = self.args
        if self.cmd == ENTRY and len(a) == 1:
            self.entry = a[0] & 0x07
        elif self.cmd == X_WINDOW and len(a) == 2:
            self.x_range = (a[0] & 0x3F, a[1] & 0x3F)
        elif self.cmd == Y_WINDOW and len(a) == 4:
            self.y_range = (a[0] | (a[1] & 1) << 8, a[2] | (a[3] & 1) << 8)
        elif self.cmd == X_COUNTER and len(a) == 1:
            self.x = a[0] & 0x3F
        elif self.cmd == Y_COUNTER and len(a) == 2:
            self.y = a[0] | (a[1] & 1) << 8

    def _ram(self, byte: int) -> None:
        if self.cmd == WRITE_BW and 0 <= self.x < self.stride and 0 <= self.y < self.height:
            self.ram[self.y * self.stride + self.x] = byte
        x_up, y_up, y_first = bool(self.entry & 1), bool(self.entry & 2), bool(self.entry & 4)
        (x0, x1), (y0, y1) = self.x_range, self.y_range
        if not y_first:
            self.x += 1 if x_up else -1
            if not min(x0, x1) <= self.x <= max(x0, x1):
                self.x = x0
                self.y += 1 if y_up else -1
        else:
            self.y += 1 if y_up else -1
            if not min(y0, y1) <= self.y <= max(y0, y1):
                self.y = y0
                self.x += 1 if x_up else -1

    def frame(self) -> dict[str, Any] | None:
        if self.shown is None:
            return None
        # A 1 in the frame is ink: black
        bits = bytes(~b & 0xFF for b in self.shown)
        if self.width % 8:
            return None  # rows padded to bytes: not drawn yet
        return {"width": self.width, "height": self.height, "bits": bits.hex(), "on": True,
                "ink": True}  # fmt: skip
