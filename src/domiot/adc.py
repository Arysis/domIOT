"""The chips' analog inputs: the bridge's channel of each GPIO, and the raw reading that
makes the firmware read a voltage.

The bridge's ``adc_in`` numbers ADC1's channels first, then ADC2's (docs/domiot.md of
DomIOT-qemu). The firmware turns a raw reading into millivolts with ESP-IDF's
calibration (Arduino's analogReadMilliVolts, ESPHome's adc), which is not the same from
one chip to the other: domiot sends the raw value that gives back the pin's voltage.
"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from typing import Any

from . import catalogue

Curve = Sequence[tuple[int, float]]

# GPIO of each channel, for ADC1 and ADC2. The C3's ADC2 (GPIO5) is not there: ESP-IDF
# no longer reads it (chip errata)
_PINS: dict[str, tuple[Sequence[int], Sequence[int]]] = {
    "esp32c3": (range(5), ()),
    "esp32s3": (range(1, 11), range(11, 21)),
    # Arduino's boards: A0 and on
    "atmega328p": (range(catalogue.ANALOG, catalogue.ANALOG + 8), ()),
    "atmega2560": (range(catalogue.ANALOG, catalogue.ANALOG + 16), ()),
    "rp2040": ((26, 27, 28, 29), ()),
    "esp32": ((36, 37, 38, 39, 32, 33, 34, 35), (4, 0, 2, 15, 13, 12, 14, 27, 25, 26)),
}

# Raw reading (12 bits, 12 dB) -> millivolts at the pin, for ADC1 and ADC2, piecewise
# linear between the points. tests/e2e/adc_transfer.py and the analog parts' examples
# (tools/run_guides.py) check them in CI on the emulated chips.
_C3: Curve = (
    # Measured on 2026-12-10: the same with Arduino 2, 3 and 4 and the emulated eFuse
    (0, 0.0), (512, 355.0), (1024, 705.0), (1536, 1055.0), (2048, 1400.0),
    (2560, 1740.0), (3072, 2080.0), (3584, 2410.0), (4095, 2725.0),
)  # fmt: skip
# The chip has 10 bits; domiot-avr takes 12 and keeps the first ones
_AVR: Curve = ((0, 0.0), (4095, 5000.0))
_PICO: Curve = ((0, 0.0), (4095, 3300.0))
_CURVES: dict[str, tuple[Curve, Curve]] = {
    "atmega328p": (_AVR, _AVR),
    "atmega2560": (_AVR, _AVR),
    "rp2040": (_PICO, _PICO),
    "esp32c3": (_C3, _C3),
    # ESP-IDF's line fitting with the default reference of 1100 mV, computed from
    # adc_cali_line_fitting.c: below 142 mV (ADC1), a real chip reads 0 too
    "esp32": (
        ((0, 142.0), (2880, 2462.0), (3072, 2592.0), (3328, 2758.0), (3584, 2900.0),
         (3840, 3024.0), (4095, 3134.0)),
        ((0, 128.0), (2880, 2455.0), (3072, 2586.0), (3328, 2754.0), (3584, 2894.0),
         (3840, 3014.0), (4095, 3122.0)),
    ),
    # ESP-IDF's curve fitting with the emulated eFuse (no correction burnt), computed
    # from adc_cali_curve_fitting.c
    "esp32s3": (
        ((0, 0.0), (512, 491.0), (1024, 960.0), (1536, 1427.0), (2048, 1895.0),
         (2560, 2352.0), (2880, 2619.0), (3072, 2765.0), (3328, 2942.0), (3584, 3086.0),
         (3840, 3190.0), (4095, 3246.0)),
        ((0, 0.0), (512, 484.0), (1024, 944.0), (1536, 1401.0), (2048, 1862.0),
         (2560, 2311.0), (2880, 2574.0), (3072, 2718.0), (3328, 2891.0), (3584, 3034.0),
         (3840, 3135.0), (4095, 3188.0)),
    ),
}  # fmt: skip


def chip_name(project: dict[str, Any]) -> str:
    """The project's chip, as far as its analog inputs go (the ESP32-C3 by default)."""
    board = catalogue.boards().get(str(project.get("board") or ""))
    return board.chip if board and board.chip in _PINS else "esp32c3"


def channel(chip: str, gpio: int) -> int | None:
    """The bridge's channel of a GPIO, None when the emulated chip cannot read it."""
    adc1, adc2 = _PINS[chip]
    pins = [*adc1, *adc2]
    return pins.index(gpio) if gpio in pins else None


def _curve(chip: str, gpio: int) -> Curve:
    return _CURVES[chip][1 if gpio in _PINS[chip][1] else 0]


def _interp(xs: Sequence[float], ys: Sequence[float], x: float) -> float:
    i = bisect.bisect_right(xs, x)
    if i <= 0:
        return ys[0]
    if i >= len(xs):
        return ys[-1]
    return ys[i - 1] + (ys[i] - ys[i - 1]) * (x - xs[i - 1]) / (xs[i] - xs[i - 1])


def raw_to_mv(raw: int, chip: str = "esp32c3", gpio: int = 0) -> float:
    raws, volts = zip(*_curve(chip, gpio), strict=True)
    return _interp(raws, volts, raw)


def mv_to_raw(mv: float, chip: str = "esp32c3", gpio: int = 0) -> int:
    """The raw reading that makes the firmware read mv at the pin (0 to 4095)."""
    raws, volts = zip(*_curve(chip, gpio), strict=True)
    return max(0, min(4095, round(_interp(volts, raws, mv))))
