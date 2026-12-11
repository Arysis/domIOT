"""AHT20 temperature and humidity sensor (Aosong), 0x38.

The firmware starts a measurement with AC 33 00, then reads the status byte, five
data bytes (20 bits of humidity, 20 bits of temperature) and a CRC."""

from __future__ import annotations

from typing import Any

from . import I2cPart, clamp, crc8

STATUS = 0x1C  # idle, normal mode, calibrated


class Model(I2cPart):
    ADDRESSES = (0x38,)

    def measurement(self, t_ns: int) -> bytes:
        world = self.env.world
        rh = clamp(world.at("humidity", t_ns) / 100 * (1 << 20), 0, (1 << 20) - 1)
        temp = clamp((world.at("temperature", t_ns) + 50) / 200 * (1 << 20), 0, (1 << 20) - 1)
        data = bytes([
            STATUS, rh >> 12, (rh >> 4) & 0xFF, ((rh & 0xF) << 4) | (temp >> 16),
            (temp >> 8) & 0xFF, temp & 0xFF,
        ])  # fmt: skip
        return data + bytes([crc8(data)])

    def device(self, t_ns: int) -> dict[str, Any]:
        return {"replies": {"ac3300": self.measurement(t_ns).hex()}, "default": f"{STATUS:02x}"}

    def readings(self, t_ns: int) -> dict[str, float]:
        world = self.env.world
        return {
            "temperature": world.at("temperature", t_ns),
            "humidity": world.at("humidity", t_ns),
        }
