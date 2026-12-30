"""VL53L0X laser distance sensor (ST), 0x29: the world's distance, up to about 2 m.

ST documents no register: this follows what Pololu's library does with them. A measure is
always ready, in millimetres at 0x1E; past its reach the sensor says 8190 mm."""

from __future__ import annotations

from typing import Any

from . import I2cPart, clamp

SYSRANGE_START, INTERRUPT, STATUS, RANGE_MM = 0x00, 0x13, 0x14, 0x1E
SPAD_READY, SPAD_INFO, MODEL_ID = 0x83, 0x92, 0xC0
REACH_M = 2.0
NOTHING_MM = 8190


class Model(I2cPart):
    ADDRESSES = (0x29,)

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.regs = bytearray(256)
        self.regs[MODEL_ID : MODEL_ID + 3] = b"\xee\xaa\x10"
        self.regs[SPAD_INFO] = 0x85  # 5 reference diodes, behind an aperture
        self.regs[0xB0:0xB6] = b"\xff" * 6  # all of them work
        self.regs[0x91] = 0x3C
        self.regs[0xF8:0xFA] = b"\x01\x00"  # its slow clock, for the timed mode

    def write(self, t_ns: int, data: bytes) -> None:
        for i, byte in enumerate(data[1:]):
            self.regs[(data[0] + i) & 0xFF] = byte
        self.regs[SYSRANGE_START] &= 0x06  # a start goes back to 0 once it measures
        self.regs[SPAD_READY] |= 1

    def millimetres(self, t_ns: int) -> int:
        metres = self.env.world.at("distance", t_ns)
        return NOTHING_MM if metres > REACH_M else clamp(metres * 1000, 0, NOTHING_MM)

    def device(self, t_ns: int) -> dict[str, Any]:
        mm = self.millimetres(t_ns)
        regs = self.regs
        regs[INTERRUPT] = 0x07
        regs[STATUS] = (4 if mm == NOTHING_MM else 11) << 3
        regs[RANGE_MM : RANGE_MM + 2] = mm.to_bytes(2, "big")
        # What it does by itself between two pauses of the run
        replies = {"0001": "0000", "0041": "0000", "8300": "8301"}
        return {"regs": bytes(regs).hex(), "replies": replies}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"distance": self.env.world.at("distance", t_ns)}
