"""MPU-6050 accelerometer and gyroscope (InvenSense), 0x68 or 0x69.

A register device: WHO_AM_I 0x68, asleep at power-on, and the measures at 0x3B to 0x48 on
the scales the firmware chose. A new scale takes effect at once: the emulator puts the
measures in it by itself ("replies" of a register device). A hand tilts, turns over or
shakes it (domiot.controls); its thermometer reads the world's temperature."""

from __future__ import annotations

from typing import Any

from ..controls import MOTION
from . import I2cPart, clamp

GYRO_CONFIG, ACCEL_CONFIG, PWR_MGMT_1 = 0x1B, 0x1C, 0x6B
ACCEL, TEMP, GYRO, WHO_AM_I = 0x3B, 0x41, 0x43, 0x75


def _words(values: tuple[float, ...], lsb: float) -> bytes:
    raws = (clamp(v * lsb, -32768, 32767) for v in values)
    return b"".join((r & 0xFFFF).to_bytes(2, "big") for r in raws)


class Model(I2cPart):
    ADDRESSES = (0x68, 0x69)

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.accel: tuple[float, ...]
        self.gyro: tuple[float, ...]
        self.accel, self.gyro = MOTION["level"]
        self._reset()

    def _reset(self) -> None:
        self.regs = bytearray(128)
        self.regs[PWR_MGMT_1] = 0x40
        self.regs[WHO_AM_I] = 0x68

    def place(self, motion: tuple[tuple[float, ...], tuple[float, ...]]) -> None:
        self.accel, self.gyro = motion

    def write(self, t_ns: int, data: bytes) -> None:
        if len(data) < 2:
            return
        if data[0] == PWR_MGMT_1 and data[1] & 0x80:
            self._reset()
            return
        for i, byte in enumerate(data[1:]):
            at = data[0] + i
            if at < len(self.regs) and not ACCEL <= at < GYRO + 6 and at != WHO_AM_I:
                self.regs[at] = byte

    def device(self, t_ns: int) -> dict[str, Any]:
        accel = [_words(self.accel, 16384 / (1 << fs)) for fs in range(4)]
        gyro = [_words(self.gyro, 131 / (1 << fs)) for fs in range(4)]
        celsius = self.env.world.at("temperature", t_ns)
        regs = self.regs
        regs[ACCEL:TEMP] = accel[regs[ACCEL_CONFIG] >> 3 & 3]
        regs[TEMP:GYRO] = _words((celsius - 36.53,), 340)
        regs[GYRO : GYRO + 6] = gyro[regs[GYRO_CONFIG] >> 3 & 3]
        # A reset puts every register back, the measures on the finest scale
        fresh = bytearray(128)
        fresh[PWR_MGMT_1], fresh[WHO_AM_I] = 0x40, 0x68
        fresh[ACCEL : GYRO + 6] = accel[0] + regs[TEMP:GYRO] + gyro[0]
        reset = f"00{fresh.hex()}"
        replies = {f"6b{0x80 | low:02x}": reset for low in (0x00, 0x01, 0x40, 0x41)}
        for fs in range(4):
            replies[f"1c{fs << 3:02x}"] = f"3b{accel[fs].hex()}"
            replies[f"1b{fs << 3:02x}"] = f"43{gyro[fs].hex()}"
        return {"regs": bytes(regs).hex(), "replies": replies}

    def readings(self, t_ns: int) -> dict[str, float]:
        x, y, z = self.accel
        return {"accel_x": x, "accel_y": y, "accel_z": z}
