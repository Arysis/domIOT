import pytest

from domiot.scenario import (
    DAY,
    MIN,
    MS,
    At,
    EventCheck,
    Every,
    GrammarError,
    H,
    QuantityCheck,
    S,
    format_duration,
    parse_at,
    parse_check,
    parse_duration,
    parse_every,
)


@pytest.mark.parametrize(
    "text,ns",
    [("7d", 7 * DAY), ("250ms", 250 * MS), ("1.5h", 90 * MIN), ("0.5us", 500), ("3s", 3 * S)],
)
def test_parse_duration_returns_integer_nanoseconds(text, ns):
    value = parse_duration(text)
    assert value == ns
    assert isinstance(value, int)


@pytest.mark.parametrize("text", ["seven days", "7", "7 d", "-1s", "0.0001us"])
def test_parse_duration_rejects(text):
    with pytest.raises(GrammarError):
        parse_duration(text)


def test_format_duration():
    assert format_duration(72 * H) == "3d"
    assert format_duration(90 * MIN) == "90min"
    assert format_duration(1500) == "1500ns"


def test_parse_at():
    assert parse_at("day 3 18:00") == At(2 * DAY + 18 * H, clock=True)
    assert parse_at("18:00:30") == At(18 * H + 30 * S, clock=True)
    assert parse_at("2h") == At(2 * H)
    assert parse_at("day 1 08:00").from_start(8 * H) == 0
    assert parse_at("2h").from_start(8 * H) == 2 * H


@pytest.mark.parametrize("text", ["day 0 10:00", "25:00", "10:61", "tomorrow"])
def test_parse_at_rejects(text):
    with pytest.raises(GrammarError):
        parse_at(text)


def test_parse_every():
    assert parse_every("day at 10:12") == Every(10 * H + 12 * MIN, DAY, None, 10 * H + 12 * MIN)
    assert parse_every("monday at 08:00").weekday == "monday"
    assert parse_every("30min") == Every(30 * MIN, 30 * MIN)


def test_parse_check():
    assert parse_check("batterie.voltage > 3.3 V always") == QuantityCheck(
        "batterie", "voltage", ">", 3.3, "V", "always"
    )
    assert parse_check("batterie.soc >= 20 % at end").when == "end"
    check = parse_check("batterie.soc >= 20 % at day 3 12:00")
    assert (check.when, check.at) == ("at", At(2 * DAY + 12 * H, clock=True))
    assert parse_check("ha_notification within 30s after reed_trappe.open") == EventCheck(
        "ha_notification", 30 * S, "reed_trappe", "open"
    )


@pytest.mark.parametrize(
    "text", ["this is not a check", "batterie.voltage is fine", "ha_notification after x.y"]
)
def test_parse_check_rejects(text):
    with pytest.raises(GrammarError):
        parse_check(text)
