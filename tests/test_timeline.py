"""Simulated times as dates: the scenario's start and its time zone (finding 22)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from domiot.scenario import DAY, MIN, H, S
from domiot.timeline import Clock, expand

PARIS = ZoneInfo("Europe/Paris")


def test_every_day_keeps_its_wall_clock_time_across_the_change() -> None:
    # Summer time starts in Paris on Sunday 2027-03-28 at 02:00 (the day lasts 23 h)
    scenario = {
        "start": "2027-03-27T00:00:00+01:00",
        "timezone": "Europe/Paris",
        "events": [{"every": "day at 10:12", "do": "reed.open"}],
    }
    times = [a.t_ns for a in expand(scenario, 3 * DAY)]
    assert times == [10 * H + 12 * MIN, DAY + 9 * H + 12 * MIN, 2 * DAY + 9 * H + 12 * MIN]
    clock = Clock.of(scenario)
    assert [clock.label(t) for t in times] == [
        "day 1 10:12:00.000",
        "day 2 10:12:00.000",
        "day 3 10:12:00.000",
    ]
    assert clock.wall(times[1]) == "2027-03-28T10:12:00.000+02:00"


def test_a_fixed_offset_does_not_follow_the_change() -> None:
    scenario = {
        "start": "2027-03-27T00:00:00+01:00",
        "events": [{"every": "day at 10:12", "do": "reed.open"}],
    }
    times = [a.t_ns for a in expand(scenario, 3 * DAY)]
    assert times == [10 * H + 12 * MIN, DAY + 10 * H + 12 * MIN, 2 * DAY + 10 * H + 12 * MIN]


def test_skipped_and_repeated_clock_times() -> None:
    spring = Clock(datetime(2027, 3, 28, tzinfo=PARIS), PARIS)  # 02:00 -> 03:00
    assert spring.label(spring.at(1, 2 * H + 30 * MIN)) == "day 1 03:30:00.000"
    autumn = Clock(datetime(2027, 10, 31, tzinfo=PARIS), PARIS)  # 03:00 -> 02:00
    first = autumn.at(1, 2 * H + 30 * MIN)
    assert first == 2 * H + 30 * MIN  # the first 02:30, still in summer time
    assert autumn.label(first + H) == "day 1 02:30:00.000"  # the second one
    assert autumn.at(2, 0) == 25 * H  # that day lasts 25 hours


def test_weekdays_and_naive_starts_in_a_zone() -> None:
    scenario = {
        "start": "2027-03-26T12:00:00",  # a Friday, local time
        "timezone": "Europe/Paris",
        "events": [{"every": "monday at 08:00", "do": "b.press"}],
    }
    # Monday 2027-03-29 08:00 +02:00 is 2 days 20 h - 1 h after Friday 12:00 +01:00
    assert [a.t_ns for a in expand(scenario, 7 * DAY)] == [2 * DAY + 19 * H]


def test_without_start() -> None:
    clock = Clock()
    assert clock.label(DAY + 1500 * 10**6) == "day 2 00:00:01.500"
    assert clock.wall(0) is None
    assert clock.at(2, 3 * S) == DAY + 3 * S


def test_the_weather_keeps_its_length() -> None:
    scenario = {"events": [{"at": "day 2 00:00", "do": "weather.overcast", "for": "72h"}]}
    (action,) = expand(scenario, 7 * DAY)
    assert (action.t_ns, action.ref, action.length_ns) == (DAY, "weather.overcast", 72 * H)
