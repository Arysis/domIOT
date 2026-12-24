"""BMP180 temperature and pressure sensor (Bosch), 0x77.

A register device: chip id 0x55, the calibration words of the datasheet's example and, once
the firmware wrote a command at 0xF4 (0x2E the temperature, 0x34 the pressure, plus its
oversampling in bits 6 and 7), the raw result at 0xF6. The emulator puts it there by itself
("replies" of a register device). The raw values are found by running the datasheet's
integer compensation backwards."""

from __future__ import annotations

from typing import Any

from . import I2cPart
from .bme280 import _search, _tdiv

AC1, AC2, AC3, AC4, AC5, AC6 = 408, -72, -14383, 32741, 32757, 23153
B1, B2, MB, MC, MD = 6190, 4, -32768, -8711, 2868


def b5(ut: int) -> int:
    x1 = ((ut - AC6) * AC5) >> 15
    return x1 + _tdiv(MC << 11, x1 + MD) if x1 + MD else 0


def temperature(ut: int) -> float:
    return ((b5(ut) + 8) >> 4) / 10


def pressure(up: int, oss: int, fine: int) -> float:
    b6 = fine - 4000
    x3 = ((B2 * ((b6 * b6) >> 12)) >> 11) + ((AC2 * b6) >> 11)
    b3 = _tdiv(((AC1 * 4 + x3) << oss) + 2, 4)
    x3 = (((AC3 * b6) >> 13) + ((B1 * ((b6 * b6) >> 12)) >> 16) + 2) >> 2
    b4 = (AC4 * (x3 + 32768)) >> 15
    b7 = (up - b3) * (50000 >> oss)
    p = _tdiv(b7 * 2, b4)
    x1 = (((p >> 8) * (p >> 8)) * 3038) >> 16
    return p + ((x1 + ((-7357 * p) >> 16) + 3791) >> 4)


class Model(I2cPart):
    ADDRESSES = (0x77,)

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        regs = bytearray(256)
        words = (AC1, AC2, AC3, AC4, AC5, AC6, B1, B2, MB, MC, MD)
        regs[0xAA:0xC0] = b"".join((w & 0xFFFF).to_bytes(2, "big") for w in words)
        regs[0xD0] = 0x55
        self.regs = regs
        self.replies: dict[str, str] = {}

    def write(self, t_ns: int, data: bytes) -> None:
        done = bytes.fromhex(self.replies.get(data.hex(), ""))
        if done:  # what the emulator put in its registers
            self.regs[done[0] : done[0] + len(done) - 1] = done[1:]

    def device(self, t_ns: int) -> dict[str, Any]:
        world = self.env.world
        ut = _search(temperature, world.at("temperature", t_ns), AC6 - 2000, 65535, rising=True)
        fine, pa = b5(ut), world.at("pressure", t_ns)
        # From the control register: its start bit is down again, then the result
        self.replies = {"f42e": f"f40e00{ut:04x}00"}
        for oss in range(4):
            up = _search(lambda u, o=oss: pressure(u, o, fine), pa, 0, (1 << (16 + oss)) - 1, True)
            command = 0x34 | oss << 6
            self.replies[f"f4{command:02x}"] = f"f4{command & 0xDF:02x}00{up << (8 - oss):06x}"
        return {"regs": bytes(self.regs).hex(), "replies": self.replies}

    def readings(self, t_ns: int) -> dict[str, float]:
        world = self.env.world
        return {name: world.at(name, t_ns) for name in ("temperature", "pressure")}
