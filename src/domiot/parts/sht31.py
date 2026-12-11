"""SHT31 temperature and humidity sensor (Sensirion), 0x44 or 0x45.

A measurement command (single shot or a periodic fetch) is followed by a read of
six bytes: temperature and humidity, 16 bits each, each with its CRC."""

from __future__ import annotations

from typing import Any

from . import I2cPart, clamp, crc8

MEASURE = ("2400", "240b", "2416", "2c06", "2c0d", "2c10", "e000")
SERIAL = 0x0D1C_0A11  # any fixed number


def words(*values: int) -> bytes:
    out = b""
    for value in values:
        word = bytes([value >> 8, value & 0xFF])
        out += word + bytes([crc8(word)])
    return out


class Model(I2cPart):
    ADDRESSES = (0x44, 0x45)

    def device(self, t_ns: int) -> dict[str, Any]:
        world = self.env.world
        temp = clamp((world.at("temperature", t_ns) + 45) / 175 * 65535, 0, 65535)
        rh = clamp(world.at("humidity", t_ns) / 100 * 65535, 0, 65535)
        data = words(temp, rh).hex()
        replies = {cmd: data for cmd in MEASURE}
        replies["3780"] = replies["3682"] = words(SERIAL >> 16, SERIAL & 0xFFFF).hex()
        replies["f32d"] = words(0).hex()
        return {"replies": replies}

    def readings(self, t_ns: int) -> dict[str, float]:
        world = self.env.world
        return {
            "temperature": world.at("temperature", t_ns),
            "humidity": world.at("humidity", t_ns),
        }
