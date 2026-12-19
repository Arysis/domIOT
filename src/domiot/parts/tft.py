"""Colour TFT screen on SPI: ILI9341, ILI9342C (the ESP32-S3-BOX-3's), ST7789.

The firmware sends a command byte with D/C low, then its arguments and pixels
with D/C high. The model keeps the picture the firmware draws, in its own
coordinates: column (CASET) and row (RASET) windows, then pixels (RAMWR, RAMWRC),
16-bit RGB565 or 18-bit (COLMOD). Rotation, mirroring, BGR and inversion
(MADCTL, INVON) are how the firmware fits its drawing to the glass: they are
left out, so the picture shows as it shows on a well set-up screen.

A new picture counts once the firmware's burst of writes ends with a picture
that differs from the last one shown, at most once per simulated second: the
web UI and the log get it as a PNG.
"""

from __future__ import annotations

import base64
import hashlib
import struct
import zlib
from typing import Any

from . import SpiPart

SWRESET, SLPOUT, INVOFF, INVON, DISPOFF, DISPON = 0x01, 0x11, 0x20, 0x21, 0x28, 0x29
CASET, RASET, RAMWR, MADCTL, COLMOD, RAMWRC = 0x2A, 0x2B, 0x2C, 0x36, 0x3A, 0x3C
SECOND = 10**9


class Model(SpiPart):
    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.width = int(part.get("width", 320))
        self.height = int(part.get("height", 240))
        self.fb = bytearray(self.width * self.height * 2)  # RGB565, big-endian
        self.cmd: int | None = None
        self.args = bytearray()
        self.on = False
        self.pixel_bytes = 2
        self.pending = bytearray()  # a pixel split between two transfers
        self.cols = (0, self.width - 1)
        self.rows = (0, self.height - 1)
        self.x, self.y = 0, 0
        self.changes = 0
        self.drawn = False  # pixels written since the last picture counted
        self.shown_hash = b""
        self.shown_t = -SECOND

    def write(self, t_ns: int, data: bytes, dc: bool) -> None:
        if not dc:
            for byte in data:
                self._end_burst(t_ns)
                self.cmd, self.args = byte, bytearray()
                self._command()
            return
        if self.cmd in (RAMWR, RAMWRC):
            self._pixels(data)
            return
        self.args += data
        self._arguments()

    def _command(self) -> None:
        if self.cmd == SWRESET:
            self.on, self.pixel_bytes = False, 2
        elif self.cmd == DISPON:
            self.on = True
        elif self.cmd == DISPOFF:
            self.on = False
        elif self.cmd == RAMWR:
            self.x, self.y = self.cols[0], self.rows[0]
            self.pending.clear()

    def _arguments(self) -> None:
        a = self.args
        if self.cmd == CASET and len(a) >= 4:
            self.cols = (a[0] << 8 | a[1], a[2] << 8 | a[3])
        elif self.cmd == RASET and len(a) >= 4:
            self.rows = (a[0] << 8 | a[1], a[2] << 8 | a[3])
        elif self.cmd == COLMOD and len(a) >= 1:
            self.pixel_bytes = 3 if a[0] & 0x07 == 0x06 else 2

    def _pixels(self, data: bytes) -> None:
        self.drawn = True
        # A pixel can be split between two transfers: its first bytes wait
        data = bytes(self.pending) + data
        whole = len(data) - len(data) % self.pixel_bytes
        self.pending = bytearray(data[whole:])
        data = data[:whole]
        if self.pixel_bytes == 3:
            data = b"".join(_rgb666_to_565(data[i : i + 3]) for i in range(0, whole, 3))
        x0, x1 = self.cols
        y1 = self.rows[1]
        i = 0
        while i + 1 < len(data):
            if self.y > y1 or self.y >= self.height:
                break  # past the window: the controller drops them
            run = min(x1 - self.x + 1, (len(data) - i) // 2)
            if run <= 0:
                break
            if 0 <= self.y < self.height and self.x < self.width:
                visible = min(run, self.width - self.x)
                at = (self.y * self.width + self.x) * 2
                self.fb[at : at + 2 * visible] = data[i : i + 2 * visible]
            i += 2 * run
            self.x += run
            if self.x > x1:
                self.x = x0
                self.y += 1

    def _end_burst(self, t_ns: int) -> None:
        """Pixels were drawn and the firmware moves on: a new picture, maybe."""
        if not self.drawn or t_ns - self.shown_t < SECOND:
            return
        digest = hashlib.blake2b(self.fb, digest_size=16).digest()
        self.drawn = False
        if digest != self.shown_hash:
            self.shown_hash, self.shown_t = digest, t_ns
            self.changes += 1

    def frame(self) -> dict[str, Any] | None:
        if not self.on and not self.shown_hash:
            return None
        return {
            "format": "png",
            "width": self.width,
            "height": self.height,
            "on": self.on,
            "png": base64.b64encode(rgb565_png(self.fb, self.width, self.height)).decode(),
        }


def _rgb666_to_565(p: bytes) -> bytes:
    r, g, b = p[0] & 0xFC, p[1] & 0xFC, p[2] & 0xFC
    value = (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)
    return bytes((value >> 8, value & 0xFF))


def rgb565_png(fb: bytes | bytearray, width: int, height: int) -> bytes:
    """A big-endian RGB565 picture as a PNG (8-bit RGB)."""
    lut_r = bytes((v & 0xF8) | (v >> 5) for v in range(256))
    raw = bytearray()
    for y in range(height):
        row = fb[y * width * 2 : (y + 1) * width * 2]
        hi, lo = row[0::2], row[1::2]
        r = hi.translate(lut_r)
        g = bytes(((h & 0x07) << 5 | (lw >> 3) & 0x1C) | (h & 0x07) >> 1 for h, lw in zip(hi, lo))
        b = bytes(((lw & 0x1F) << 3) | (lw & 0x1F) >> 2 for lw in lo)
        line = bytearray(3 * width)
        line[0::3], line[1::3], line[2::3] = r, g, b
        raw += b"\x00" + line

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + chunk(b"IEND", b"")
    )
