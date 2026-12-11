"""DHT22 (AM2302) and DHT11 temperature and humidity sensors (Aosong).

After the firmware's start signal (the line low for at least 500 us), the sensor
answers 40 bits: humidity, temperature and a checksum, each bit a 50 us low then
a high of 26 us (0) or 70 us (1). The emulator plays that timing; domIOT gives it
the 5 bytes for the time the firmware reads them."""

from __future__ import annotations

from typing import Any

from . import WirePart, clamp


def dht22_bytes(temp: float, rh: float) -> bytes:
    h = clamp(rh * 10, 0, 1000)
    t = clamp(abs(temp) * 10, 0, 0x7FFF) | (0x8000 if temp < 0 else 0)
    data = bytes([h >> 8, h & 0xFF, t >> 8, t & 0xFF])
    return data + bytes([sum(data) & 0xFF])


def dht11_bytes(temp: float, rh: float) -> bytes:
    h = clamp(rh * 10, 0, 1000)
    t = clamp(abs(temp) * 10, 0, 500)
    data = bytes([h // 10, h % 10, t // 10, (t % 10) | (0x80 if temp < 0 else 0)])
    return data + bytes([sum(data) & 0xFF])


class Model(WirePart):
    def device(self, t_ns: int) -> dict[str, Any]:
        world = self.env.world
        temp, rh = world.at("temperature", t_ns), world.at("humidity", t_ns)
        data = dht11_bytes(temp, rh) if self.type == "dht11" else dht22_bytes(temp, rh)
        return {"type": "dht", "data": data.hex()}

    def readings(self, t_ns: int) -> dict[str, float]:
        world = self.env.world
        return {
            "temperature": world.at("temperature", t_ns),
            "humidity": world.at("humidity", t_ns),
        }
