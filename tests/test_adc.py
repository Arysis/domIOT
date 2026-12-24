"""The chips' analog inputs: channels of the bridge, and ESP-IDF's calibration."""

import pytest

from domiot import adc, catalogue


@pytest.mark.parametrize("name", ["esp32-c3-devkitm-1", "esp32-s3-devkitc-1", "esp32-devkitc-v4"])
def test_every_analog_pin_of_the_board_has_a_channel(name: str) -> None:
    board = catalogue.boards()[name]
    chip = adc.chip_name({"board": name})
    assert chip == board.chip
    pins = {int(p.removeprefix("GPIO")): info["adc"] for p, info in board.pins.items() if info.get("adc")}  # fmt: skip
    if chip == "esp32c3":
        assert pins.pop(5) == 2 and adc.channel(chip, 5) is None  # its ADC2 is not read
    channels = {gpio: adc.channel(chip, gpio) for gpio in pins}
    assert None not in channels.values() and len(set(channels.values())) == len(pins)
    first = {"esp32c3": 5, "esp32s3": 10, "esp32": 8}[chip]
    for gpio, unit in pins.items():
        assert (channels[gpio] >= first) == (unit == 2), gpio
    assert adc.channel(chip, 48) is None


@pytest.mark.parametrize(("chip", "gpio"), [("esp32c3", 4), ("esp32s3", 6), ("esp32s3", 15),
                                            ("esp32", 32), ("esp32", 25)])  # fmt: skip
def test_the_firmware_reads_back_the_voltage(chip: str, gpio: int) -> None:
    for mv in (200, 900, 1650, 2100, 2700):
        assert adc.raw_to_mv(adc.mv_to_raw(mv, chip, gpio), chip, gpio) == pytest.approx(mv, abs=1)
    assert adc.mv_to_raw(0, chip, gpio) == 0 and adc.mv_to_raw(9999, chip, gpio) == 4095
