"""SCD40/SCD41 CO2, temperature and humidity sensor (Sensirion), 0x62.

Commands of two bytes; a read after a command returns its words, each with its CRC
(as the SHT31). The firmware starts periodic measurement and polls "data ready"; a
measurement is always ready here, the world's value at the time of the read."""

from __future__ import annotations

from typing import Any

from . import I2cPart, clamp
from .sht31 import words

SERIAL = (0x1A2B, 0x3C4D, 0x5E6F)


class Model(I2cPart):
    ADDRESSES = (0x62,)

    def device(self, t_ns: int) -> dict[str, Any]:
        world = self.env.world
        co2 = round(clamp(world.at("co2", t_ns), 0, 40000))
        temp = round(clamp((world.at("temperature", t_ns) + 45) / 175 * 65535, 0, 65535))
        rh = round(clamp(world.at("humidity", t_ns) / 100 * 65535, 0, 65535))
        replies = {
            "ec05": words(co2, temp, rh).hex(),  # read_measurement
            "e4b8": words(0x8006).hex(),  # get_data_ready_status: ready
            "3682": words(*SERIAL).hex(),  # get_serial_number
            "202f": words(0x0000).hex(),  # get_sensor_variant: SCD40
            "2318": words(0x0912).hex(),  # get_temperature_offset: 4 °C
            "2322": words(0).hex(),  # get_sensor_altitude
            "2313": words(1).hex(),  # get_automatic_self_calibration_enabled
            "3639": words(0).hex(),  # perform_self_test: no malfunction
        }
        return {"replies": replies, "default": words(0, 0, 0).hex()}

    def readings(self, t_ns: int) -> dict[str, float]:
        world = self.env.world
        return {
            "co2": world.at("co2", t_ns),
            "temperature": world.at("temperature", t_ns),
            "humidity": world.at("humidity", t_ns),
        }
