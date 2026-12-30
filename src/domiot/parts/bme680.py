"""BME680 temperature, humidity, pressure and gas sensor (Bosch), 0x76 or 0x77.

A register device like the BME280, with another compensation (Bosch's bme68x driver): the
raw readings are found by running it backwards on the calibration of one part. The gas
sensor is a resistance that falls when the air holds more gas: ``clean_air`` without any,
half of it at 100 ppm of the world's gas."""

from __future__ import annotations

from typing import Any

from . import I2cPart
from .bme280 import _search

T1, T2, T3 = 26031, 26469, 3
P1, P2, P3, P4, P5 = 36477, -10421, 88, 7046, -73
P6, P7, P8, P9, P10 = 30, 42, -1404, -2488, 30
H1, H2, H3, H4, H5, H6, H7 = 781, 1016, 0, 45, 20, 120, -100
G1, G2, G3 = -30, -5969, 18
CTRL_MEAS, FIELD, CALIB1, CHIP_ID, CALIB2, VARIANT = 0x74, 0x1D, 0x8A, 0xD0, 0xE1, 0xF0
RESET = 0xE0
CLEAN_AIR_PPM = 100.0
# What the gas sensor's ranges are off by, in % (the driver's two tables)
K1 = {5: -1.0, 7: -0.8, 10: -0.2, 11: -0.5, 13: -1.0}
K2 = {4: 0.1, 5: 0.7, 7: -0.8, 8: -0.1}


def t_fine(adc: int) -> float:
    a = adc / 16384 - T1 / 1024
    b = adc / 131072 - T1 / 8192
    return a * T2 + b * b * T3 * 16


def temperature(adc: int) -> float:
    return t_fine(adc) / 5120


def pressure(adc: int, fine: float) -> float:
    var1 = fine / 2 - 64000
    var2 = var1 * var1 * P6 / 131072 + var1 * P5 * 2
    var2 = var2 / 4 + P4 * 65536
    var1 = (P3 * var1 * var1 / 16384 + P2 * var1) / 524288
    var1 = (1 + var1 / 32768) * P1
    p = (1048576 - adc - var2 / 4096) * 6250 / var1
    var1 = P9 * p * p / 2147483648
    var2 = p * P8 / 32768
    var3 = (p / 256) ** 3 * P10 / 131072
    return p + (var1 + var2 + var3 + P7 * 128) / 16


def humidity(adc: int, celsius: float) -> float:
    var1 = adc - (H1 * 16 + H3 / 2 * celsius)
    var2 = var1 * H2 / 262144 * (1 + H4 / 16384 * celsius + H5 / 1048576 * celsius * celsius)
    return var2 + (H6 / 16384 + H7 / 2097152 * celsius) * var2 * var2


def gas(ohms: float) -> tuple[int, int]:
    """(raw reading, range) of a resistance: the range where it is the most in the middle."""
    found = []
    for r in range(16):
        k1, k2 = 1340 * (1 + K1.get(r, 0) / 100), 1 + K2.get(r, 0) / 100
        adc = round((1 / (ohms * k2 * 1.25e-7 * (1 << r)) - 1) * k1 + 512)
        found.append((abs(adc - 512), max(0, min(1023, adc)), r))
    return min(found)[1:]


def _le16(value: int) -> bytes:
    return (value & 0xFFFF).to_bytes(2, "little")


def _s8(value: int) -> int:
    return value & 0xFF


class Model(I2cPart):
    ADDRESSES = (0x77, 0x76)

    def __init__(self, part: dict, env: Any):
        super().__init__(part, env)
        self.clean_air = self.param("clean_air", "ohm", "50 kohm")
        regs = bytearray(256)
        regs[CALIB1 : CALIB1 + 23] = b"".join((
            _le16(T2), bytes([_s8(T3), 0]), _le16(P1), _le16(P2), bytes([_s8(P3), 0]), _le16(P4),
            _le16(P5), bytes([_s8(P7), _s8(P6), 0, 0]), _le16(P8), _le16(P9), bytes([P10]),
        ))  # fmt: skip
        regs[CALIB2 : CALIB2 + 14] = b"".join((
            bytes([H2 >> 4, (H2 & 15) << 4 | H1 & 15, H1 >> 4]),
            bytes(_s8(h) for h in (H3, H4, H5, H6, H7)), _le16(T1), _le16(G2),
            bytes([_s8(G1), _s8(G3)]),
        ))  # fmt: skip
        regs[0x00:0x05] = bytes([40, 0, 0x10, 0, 0])  # the heater's own calibration
        regs[CHIP_ID], regs[VARIANT] = 0x61, 0
        self.regs = regs

    def write(self, t_ns: int, data: bytes) -> None:
        # Pairs: a register, its value, the next register, its value
        for at, value in zip(data[::2], data[1::2], strict=False):
            self.regs[at] = value
        self.regs[RESET] = 0
        self.regs[CTRL_MEAS] &= ~0x03  # it measured, and sleeps again

    def ohms(self, t_ns: int) -> float:
        return self.clean_air / (1 + self.env.world.at("gas", t_ns) / CLEAN_AIR_PPM)

    def raw(self, t_ns: int) -> tuple[int, int, int]:
        world = self.env.world
        top = (1 << 20) - 1
        adc_t = _search(temperature, world.at("temperature", t_ns), 0, top, rising=True)
        fine = t_fine(adc_t)
        adc_p = _search(
            lambda a: pressure(a, fine), world.at("pressure", t_ns), 0, top, rising=False
        )
        adc_h = _search(
            lambda a: humidity(a, fine / 5120), world.at("humidity", t_ns), 0, 65535, rising=True
        )
        return adc_t, adc_p, adc_h

    def device(self, t_ns: int) -> dict[str, Any]:
        adc_t, adc_p, adc_h = self.raw(t_ns)
        adc_g, gas_range = gas(self.ohms(t_ns))
        field = bytearray(17)
        field[0] = 0x80  # new data
        field[2:5] = (adc_p << 4).to_bytes(3, "big")
        field[5:8] = (adc_t << 4).to_bytes(3, "big")
        field[8:10] = adc_h.to_bytes(2, "big")
        field[13] = adc_g >> 2
        field[14] = (adc_g & 3) << 6 | 0x30 | gas_range  # valid, the heater is hot
        self.regs[FIELD : FIELD + 17] = field
        return {"regs": bytes(self.regs).hex()}

    def readings(self, t_ns: int) -> dict[str, float]:
        world = self.env.world
        values = {name: world.at(name, t_ns) for name in ("temperature", "humidity", "pressure")}
        return values | {"gas_resistance": round(self.ohms(t_ns))}
