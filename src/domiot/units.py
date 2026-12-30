"""Quantities with their unit: the one convention of every domIOT file.

A physical value is written as text, a number then its unit, the way it is printed
on the part: ``3000 mAh``, ``100 kohm``, ``3.3 V``, ``1 W``, ``100 nF``, ``30 deg``.
The space is optional (``100kohm``). Keys never carry the unit (``capacity``, not
``capacity_mah``), so a value can be written in any prefix of its unit: ``3 Ah`` and
``3000 mAh`` are the same capacity.

Prefixes: n, u (or µ), m, k, M, h for hPa and c for cm. ``mohm`` is a milliohm and ``Mohm``
a megohm. Temperatures are in ``°C`` (or ``degC``), with no prefix.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

# Base unit -> what it measures, in words for messages.
DIMENSIONS = {
    "V": "a voltage",
    "A": "a current",
    "W": "a power",
    "Wh": "an energy",
    "Ah": "a charge",
    "L": "a volume",
    "ohm": "a resistance",
    "F": "a capacitance",
    "Hz": "a frequency",
    "s": "a duration",
    "%": "a percentage",
    "deg": "an angle",
    "degC": "a temperature",
    "lx": "an illuminance",
    "Pa": "a pressure",
    "ppm": "a concentration",
    "m": "a length",
    "g": "a weight",
    "L/min": "a flow",
}
# °C before °: the order counts
_ALIASES = {"°C": "degC", "Ω": "ohm", "°": "deg"}
_PREFIXES = {
    "n": Fraction(1, 10**9),
    "u": Fraction(1, 10**6),
    "µ": Fraction(1, 10**6),
    "m": Fraction(1, 10**3),
    "k": Fraction(10**3),
    "M": Fraction(10**6),
    "h": Fraction(100),  # hPa only
    "c": Fraction(1, 100),  # cm only
}
_NO_PREFIX = {"%", "deg", "degC", "ppm"}
_TEXT = re.compile(r"^(?P<number>-?\d+(?:\.\d+)?)\s*(?P<unit>[A-Za-zµΩ°%/]+)$")
# The same rule for JSON Schema (it cannot tell units apart: domiot check does).
PATTERN = r"^-?[0-9]+(\.[0-9]+)?\s*[A-Za-zµΩ°%/]+$"


class UnitError(ValueError):
    """A value that is not a number followed by a known unit."""


def split_unit(unit: str) -> tuple[Fraction, str]:
    """``mAh`` -> (1/1000, ``Ah``). Raise UnitError for an unknown unit."""
    for alias, base in _ALIASES.items():
        unit = unit.replace(alias, base)
    if unit in DIMENSIONS:
        return Fraction(1), unit
    prefix, base = unit[:1], unit[1:]
    if prefix == "h" and base != "Pa":
        raise UnitError(f"unknown unit {unit!r}")
    if prefix == "c" and base != "m":
        raise UnitError(f"unknown unit {unit!r}")
    if prefix in _PREFIXES and base in DIMENSIONS and base not in _NO_PREFIX:
        return _PREFIXES[prefix], base
    raise UnitError(f"unknown unit {unit!r}")


def same_dimension(a: str, b: str) -> bool:
    """Whether two units measure the same thing (``mA`` and ``A``, ``kohm`` and ``ohm``)."""
    return split_unit(a)[1] == split_unit(b)[1]


@dataclass(frozen=True)
class Quantity:
    number: Fraction
    unit: str  # as written, for example mAh

    @property
    def base_unit(self) -> str:
        return split_unit(self.unit)[1]

    def to(self, unit: str) -> Fraction:
        """The value in another unit of the same dimension: 3 Ah .to('mAh') == 3000."""
        factor, base = split_unit(self.unit)
        target_factor, target_base = split_unit(unit)
        if base != target_base:
            raise UnitError(f"{self} is {DIMENSIONS[base]}, it cannot be written in {unit}")
        return self.number * factor / target_factor

    def __str__(self) -> str:
        number = self.number
        text = str(number.numerator) if number.denominator == 1 else f"{float(number):g}"
        return f"{text} {self.unit}"


def parse(text: str) -> Quantity:
    """``'3000 mAh'`` -> Quantity(3000, 'mAh')."""
    match = _TEXT.match(str(text).strip())
    if not match:
        raise UnitError(f"{text!r} is not a number followed by a unit, like '3000 mAh'")
    split_unit(match.group("unit"))
    return Quantity(Fraction(match.group("number")), match.group("unit"))


def example(unit: str) -> str:
    """A sample value for messages: ``'3000 mAh'`` for mAh."""
    samples = {"V": "3.3", "A": "1", "W": "1", "ohm": "100", "F": "100", "Hz": "100", "s": "5",
               "degC": "20", "Pa": "1013", "m": "1", "L/min": "10"}  # fmt: skip
    base = split_unit(unit)[1]
    return f"{samples.get(base, '100')} {unit}"
