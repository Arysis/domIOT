"""SH1107 OLED display (Sino Wealth), 128 x 128, 0x3C or 0x3D: written like an SSD1306, but
with 16 pages and no column nor page windows: the firmware gives each page's start."""

from __future__ import annotations

from typing import Any

from . import ssd1306


class Model(ssd1306.Model):
    ARGS = dict.fromkeys((0x81, 0xA8, 0xAD, 0xD3, 0xD5, 0xD9, 0xDA, 0xDB, 0xDC), 1)

    def __init__(self, part: dict, env: Any):
        super().__init__({**part, "height": 128}, env)

    def _play(self, cmd: list[int]) -> None:
        op = cmd[0]
        if op in (0x20, 0x21):  # by page, or by column
            self.mode = 2 if op == 0x20 else 1
        elif 0xB0 <= op <= 0xBF:
            self.page = op & 0x0F
        elif 0x10 <= op <= 0x17:
            self.col = (self.col & 0x0F) | (op & 0x07) << 4
        elif op <= 0x0F or op in (0xAE, 0xAF, 0xA6, 0xA7):
            super()._play(cmd)
