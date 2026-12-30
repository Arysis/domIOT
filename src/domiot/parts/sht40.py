"""SHT40 temperature and humidity sensor (Sensirion), 0x44.

A one-byte command, then a read of six bytes: temperature and humidity, 16 bits each,
each with its CRC. The humidity is not on the same scale as the SHT31's."""

from __future__ import annotations

from typing import Any

from . import I2cPart, clamp
from .sht31 import SERIAL, words

# High, medium and low repeatability, then the measures with the heater
MEASURE = ("fd", "f6", "e0", "39", "32", "2f", "24", "1e", "15")


class Model(I2cPart):
    ADDRESSES = (0x44, 0x45, 0x46)

    def device(self, t_ns: int) -> dict[str, Any]:
        world = self.env.world
        temp = clamp((world.at("temperature", t_ns) + 45) / 175 * 65535, 0, 65535)
        rh = clamp((world.at("humidity", t_ns) + 6) / 125 * 65535, 0, 65535)
        replies = dict.fromkeys(MEASURE, words(temp, rh).hex())
        replies["89"] = words(SERIAL >> 16, SERIAL & 0xFFFF).hex()
        return {"replies": replies}

    def readings(self, t_ns: int) -> dict[str, float]:
        world = self.env.world
        return {name: world.at(name, t_ns) for name in ("temperature", "humidity")}
