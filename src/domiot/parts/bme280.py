"""BME280 temperature, humidity and pressure sensor (Bosch), 0x76 or 0x77.

A register device: chip id 0x60, the calibration words of a typical part, and the
raw readings at 0xF7 to 0xFE. The raw values are found by running Bosch's integer
compensation (as in the datasheet and the drivers) backwards, so a driver that
compensates gets the world's values back to its own rounding."""

from __future__ import annotations

from typing import Any

from . import I2cPart

# The datasheet's example calibration (section 8.1 and Bosch's sample code)
T = (27504, 26435, -1000)
P = (36477, -10685, 3024, 2855, 140, -7, 15500, -14600, 6000)
H = (75, 362, 0, 313, 50, 30)


def _tdiv(a: int, b: int) -> int:
    """C's integer division, toward zero."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def t_fine(adc_t: int) -> int:
    t1, t2, t3 = T
    var1 = (((adc_t >> 3) - (t1 << 1)) * t2) >> 11
    var2 = (((((adc_t >> 4) - t1) * ((adc_t >> 4) - t1)) >> 12) * t3) >> 14
    return var1 + var2


def temperature(adc_t: int) -> float:
    return (t_fine(adc_t) * 5 + 128) / 25600


def pressure(adc_p: int, fine: int) -> float:
    p1, p2, p3, p4, p5, p6, p7, p8, p9 = P
    var1 = fine - 128000
    var2 = var1 * var1 * p6
    var2 = var2 + ((var1 * p5) << 17)
    var2 = var2 + (p4 << 35)
    var1 = ((var1 * var1 * p3) >> 8) + ((var1 * p2) << 12)
    var1 = (((1 << 47) + var1) * p1) >> 33
    if var1 == 0:
        return 0.0
    p = 1048576 - adc_p
    p = _tdiv(((p << 31) - var2) * 3125, var1)
    var1 = (p9 * (p >> 13) * (p >> 13)) >> 25
    var2 = (p8 * p) >> 19
    p = ((p + var1 + var2) >> 8) + (p7 << 4)
    return p / 256  # Pa


def humidity(adc_h: int, fine: int) -> float:
    h1, h2, h3, h4, h5, h6 = H
    v = fine - 76800
    v = ((((adc_h << 14) - (h4 << 20) - (h5 * v)) + 16384) >> 15) * (
        ((((((v * h6) >> 10) * (((v * h3) >> 11) + 32768)) >> 10) + 2097152) * h2 + 8192) >> 14
    )
    v = v - (((((v >> 15) * (v >> 15)) >> 7) * h1) >> 4)
    v = min(max(v, 0), 419430400)
    return (v >> 12) / 1024


def _search(f: Any, target: float, low: int, high: int, rising: bool) -> int:
    """The input of a monotonic f in [low, high] whose output is closest to target."""
    lo, hi = low, high
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if (f(mid) < target) == rising:
            lo = mid
        else:
            hi = mid
    return min((lo, hi), key=lambda x: abs(f(x) - target))


def raw(temp_c: float, pressure_pa: float, rh: float) -> tuple[int, int, int]:
    adc_t = _search(temperature, temp_c, 0, (1 << 20) - 1, rising=True)
    fine = t_fine(adc_t)
    adc_p = _search(lambda a: pressure(a, fine), pressure_pa, 0, (1 << 20) - 1, rising=False)
    adc_h = _search(lambda a: humidity(a, fine), rh, 0, 65535, rising=True)
    return adc_t, adc_p, adc_h


def _le16(value: int) -> bytes:
    return (value & 0xFFFF).to_bytes(2, "little")


class Model(I2cPart):
    ADDRESSES = (0x76, 0x77)

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        regs = bytearray(256)
        cal = b"".join(_le16(v) for v in T + P)
        regs[0x88 : 0x88 + len(cal)] = cal
        h1, h2, h3, h4, h5, h6 = H
        regs[0xA1] = h1
        regs[0xE1:0xE3] = _le16(h2)
        regs[0xE3] = h3
        regs[0xE4] = (h4 >> 4) & 0xFF
        regs[0xE5] = (h4 & 0x0F) | ((h5 & 0x0F) << 4)
        regs[0xE6] = (h5 >> 4) & 0xFF
        regs[0xE7] = h6 & 0xFF
        regs[0xD0] = 0x60  # chip id
        self.regs = regs

    def write(self, t_ns: int, data: bytes) -> None:
        if len(data) < 2:
            return
        for i, byte in enumerate(data[1:]):
            self.regs[(data[0] + i) & 0xFF] = byte
        self.regs[0xE0] = 0  # a soft reset reads back as 0
        self.regs[0xF3] = 0  # never measuring, the NVM copied

    def device(self, t_ns: int) -> dict[str, Any]:
        world = self.env.world
        adc_t, adc_p, adc_h = raw(
            world.at("temperature", t_ns), world.at("pressure", t_ns), world.at("humidity", t_ns)
        )
        regs = self.regs
        regs[0xF7:0xFA] = (adc_p << 4).to_bytes(3, "big")
        regs[0xFA:0xFD] = (adc_t << 4).to_bytes(3, "big")
        regs[0xFD:0xFF] = adc_h.to_bytes(2, "big")
        return {"regs": bytes(regs).hex()}

    def readings(self, t_ns: int) -> dict[str, float]:
        world = self.env.world
        return {name: world.at(name, t_ns) for name in ("temperature", "humidity", "pressure")}
