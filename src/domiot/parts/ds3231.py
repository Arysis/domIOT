"""DS3231 real-time clock (Maxim), 0x68: a DS1307 that keeps better time, with a thermometer
and two alarms. The alarms are kept and read back; their interrupt pin is not played."""

from __future__ import annotations

from typing import Any

from . import clamp, ds1307

CONTROL, TEMPERATURE = 0x0E, 0x11


class Model(ds1307.Model):
    SIZE = 0x13
    STOPS = False

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.memory[CONTROL] = 0x1C

    def device(self, t_ns: int) -> dict[str, Any]:
        quarters = clamp(self.env.world.at("temperature", t_ns) * 4, -512, 511)
        self.memory[TEMPERATURE : TEMPERATURE + 2] = (quarters << 6 & 0xFFFF).to_bytes(2, "big")
        return super().device(t_ns)

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"temperature": self.env.world.at("temperature", t_ns)}
