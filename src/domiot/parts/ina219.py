"""INA219 current and voltage monitor (Texas Instruments), 0x40 to 0x4F.

Six 16-bit registers, most significant byte first: configuration, shunt voltage
(10 uV per bit), bus voltage (4 mV per bit, from bit 3), power, current and
calibration. The current and power registers follow the calibration the firmware
wrote, as on the chip. The part measures the battery's current and voltage of the
energy model (``measures: battery``), or fixed values (``current``, ``voltage``)."""

from __future__ import annotations

from typing import Any

from . import I2cPart, clamp

CONFIG_RESET = 0x399F


class Model(I2cPart):
    ADDRESSES = tuple(range(0x40, 0x50))

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.shunt = self.param("shunt", "ohm", "100 mohm")
        self.fixed = (self.param("voltage", "V", "5 V"), self.param("current", "A", "100 mA"))
        self.reg = [CONFIG_RESET, 0, 0, 0, 0, 0]

    def write(self, t_ns: int, data: bytes) -> None:
        if len(data) >= 3 and data[0] < 6:
            value = data[1] << 8 | data[2]
            if data[0] == 0 and value & 0x8000:  # reset
                self.reg = [CONFIG_RESET, 0, 0, 0, 0, 0]
            elif data[0] in (0, 5):
                self.reg[data[0]] = value

    def measure(self) -> tuple[float, float]:
        if self.part.get("measures", "battery") == "battery" and self.env.electric is not None:
            return self.env.electric()
        return self.fixed

    def device(self, t_ns: int) -> dict[str, Any]:
        volts, amps = self.measure()
        shunt = clamp(amps * self.shunt / 10e-6, -32768, 32767)
        bus = clamp(volts / 4e-3, 0, 8191)
        cal = self.reg[5]
        current = clamp(shunt * cal / 4096, -32768, 32767)
        power = clamp(current * bus / 5000, 0, 65535)
        self.reg[1:5] = [shunt & 0xFFFF, bus << 3 | 0b10, power, current & 0xFFFF]
        return {"regs": b"".join(r.to_bytes(2, "big") for r in self.reg).hex(), "stride": 2}

    def readings(self, t_ns: int) -> dict[str, float]:
        volts, amps = self.measure()
        return {"voltage": volts, "current": amps}
