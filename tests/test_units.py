from fractions import Fraction

import pytest

from domiot import units


@pytest.mark.parametrize(
    "text,unit,value",
    [
        ("3000 mAh", "Ah", Fraction(3)),
        ("3 Ah", "mAh", Fraction(3000)),
        ("100kohm", "ohm", Fraction(100_000)),
        ("1 MΩ", "kohm", Fraction(1000)),
        ("60 mohm", "ohm", Fraction(6, 100)),
        ("100 nF", "uF", Fraction(1, 10)),
        ("3.3 V", "mV", Fraction(3300)),
        ("30 °", "deg", Fraction(30)),
        ("100 %", "%", Fraction(100)),
        ("5 ms", "s", Fraction(1, 200)),
    ],
)
def test_conversions(text, unit, value):
    assert units.parse(text).to(unit) == value


@pytest.mark.parametrize("text", ["3000", "mAh", "3000 bananas", "3 kdeg", "1,5 V", ""])
def test_rejected(text):
    with pytest.raises(units.UnitError):
        units.parse(text)


def test_dimensions_do_not_mix():
    with pytest.raises(units.UnitError, match="is a charge"):
        units.parse("3000 mAh").to("V")
    assert units.same_dimension("mA", "A")
    assert not units.same_dimension("mV", "mA")
    assert not units.same_dimension("mohm", "ohm") is False  # milliohm is still a resistance


def test_display():
    assert str(units.parse("3000 mAh")) == "3000 mAh"
    assert str(units.parse("3.30 V")) == "3.3 V"
