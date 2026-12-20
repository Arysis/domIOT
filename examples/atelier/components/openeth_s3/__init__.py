"""Lets ESPHome build its OPENETH network on chips without the ESP32's EMAC.

ESPHome 2026.11 declares the RMII clock mode in its ethernet component for every
non-SPI type, OPENETH included, but ESP-IDF only defines emac_rmii_clock_mode_t on
the classic ESP32. OPENETH never reads that field, so an int stands in for it.
Simulator only: the real board uses wifi:.
"""

import esphome.codegen as cg
import esphome.config_validation as cv

CODEOWNERS: list[str] = []
CONFIG_SCHEMA = cv.Schema({})


async def to_code(config):
    cg.add_build_flag("-Demac_rmii_clock_mode_t=int")
    cg.add_build_flag("-DEMAC_CLK_EXT_IN=0")
