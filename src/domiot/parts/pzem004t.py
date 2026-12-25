"""PZEM-004T v3 mains meter (Peacefair), Modbus RTU on a UART at 9600 baud.

The firmware reads its ten input registers (function 0x04 from 0): voltage in
0.1 V, current in mA and power in 0.1 W on two registers each (low word first),
energy in Wh, frequency in 0.1 Hz, power factor in hundredths, the alarm. The
load draws the world's power at ``voltage`` and ``power_factor``; the energy is
counted from the start of the run."""

from __future__ import annotations

from typing import Any

from . import Env, UartPart, crc16_modbus


def frame(body: bytes) -> bytes:
    return body + crc16_modbus(body)


class Model(UartPart):
    def __init__(self, part: dict, env: Env):
        super().__init__(part, env)
        self.address = int(str(part.get("address", 1)), 0)
        self.voltage = self.param("voltage", "V", "230 V")
        self.frequency = self.param("frequency", "Hz", "50 Hz")
        self.pf = float(part.get("power_factor", 1.0))
        self.energy_wh = 0.0
        self.t_ns = 0

    def power(self, t_ns: int) -> float:
        return max(0.0, float(self.env.world.at("power", t_ns)))

    def registers(self, t_ns: int) -> list[int]:
        if t_ns > self.t_ns:  # the energy: the mean power over the step
            mean = (self.power(self.t_ns) + self.power(t_ns)) / 2
            self.energy_wh += mean * (t_ns - self.t_ns) / 3.6e12
            self.t_ns = t_ns
        power = self.power(t_ns)
        current = power / (self.voltage * self.pf) if power else 0.0
        v = round(self.voltage * 10)
        a = round(current * 1000)
        w = round(power * 10)
        wh = round(self.energy_wh)
        return [
            v, a & 0xFFFF, a >> 16, w & 0xFFFF, w >> 16, wh & 0xFFFF, wh >> 16,
            round(self.frequency * 10), round(self.pf * 100), 0,
        ]  # fmt: skip

    def device(self, t_ns: int) -> dict[str, Any]:
        # Its own address, or the general one, which any meter alone on the line answers
        requests = [frame(bytes([a, 0x04, 0, 0, 0, 10])) for a in (self.address, 0xF8)]
        data = b"".join(r.to_bytes(2, "big") for r in self.registers(t_ns))
        reply = frame(bytes([self.address, 0x04, len(data)]) + data)
        return {"replies": {r.hex(): reply.hex() for r in requests}, "delay_us": 2000}

    def readings(self, t_ns: int) -> dict[str, float]:
        return {"power": self.power(t_ns), "voltage": self.voltage}

    def state(self) -> dict[str, Any]:
        return {"power_w": round(self.power(self.t_ns), 1), "energy_wh": round(self.energy_wh, 1)}
