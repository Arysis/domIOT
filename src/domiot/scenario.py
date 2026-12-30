"""Grammar of the scenario files: when events happen and what checks verify.

All times are integers in nanoseconds of simulated time, like QEMU's virtual
clock, so that events are ordered exactly and long runs do not drift.

When (``at``)::

    day 3 18:00          day 3 of the scenario, at 18:00 (day 1 is the first day)
    18:00                day 1, at 18:00
    2h                   two hours after the start

Clock times are wall-clock times in the time zone of ``start``: day 1 is the
date of ``start`` and each day begins at midnight. Without ``start`` the
scenario begins at midnight on day 1.

Repeat (``every``)::

    day at 10:12         every day at 10:12
    monday at 08:00      every Monday (needs ``start`` to know the weekday)
    30min                every 30 minutes from the start

Checks::

    batterie.voltage > 3.3 V always
    batterie.soc >= 20 % at end
    ha_notification within 30s after reed_trappe.open
    ha_state within 30s after reed_trappe.open
    ha_state of light.lampe within 60s after micro.say_allume
    mqtt_message within 5s after reed_porte.open
    sensor.station_temperature follows world.temperature within 0.1 °C
    display of minitel shows "allumée" within 30s after minitel.envoi
    display of minitel shows "allumée" at end
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

NS = 1
US = 1_000
MS = 1_000_000
S = 1_000_000_000
MIN = 60 * S
H = 60 * MIN
DAY = 24 * H

_UNITS_NS = {"us": US, "ms": MS, "s": S, "min": MIN, "h": H, "d": DAY}
_DURATION = re.compile(r"^(\d+(?:\.\d+)?)(us|ms|s|min|h|d)$")
_CLOCK = r"(\d{1,2}):(\d{2})(?::(\d{2}))?"
_AT_DAY = re.compile(rf"^day (\d+) {_CLOCK}$")
_AT_CLOCK = re.compile(rf"^{_CLOCK}$")
_EVERY_DAY = re.compile(rf"^day at {_CLOCK}$")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_EVERY_WEEKDAY = re.compile(rf"^({'|'.join(WEEKDAYS)}) at {_CLOCK}$")
_REF = r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*"
_QUANTITY_CHECK = re.compile(
    rf"^(?P<ref>{_REF}) (?P<op><=|>=|==|!=|<|>) (?P<value>-?\d+(?:\.\d+)?)(?: (?P<unit>%|[a-zA-Z/]+))?"
    rf" (?P<when>always|at end|at \S.*)$"
)
_EVENT_CHECK = re.compile(
    r"^(?P<event>ha_notification|ha_state(?: of (?P<entity>[a-z_]+\.[a-z0-9_]+))?|mqtt_message"
    r"|output(?: of (?P<of>[a-z][a-z0-9_]*))?)"
    rf" within (?P<within>\S+) after (?P<after>(?:[a-z][a-z0-9_-]*/)?{_REF})$"
)  # in a system (M17), "after <device>/<part>.<action>": another device's action
EVENT_CHECKS = ("ha_notification", "ha_state", "mqtt_message", "output")
_SHOWS_CHECK = re.compile(
    rf'^display of (?P<of>[a-z][a-z0-9_]*) shows "(?P<text>[^"]+)"'
    rf"(?: (?P<end>at end)| within (?P<within>\S+) after (?P<after>{_REF}))$"
)
_FOLLOW_CHECK = re.compile(
    r"^(?P<entity>[a-z_]+\.[a-z0-9_]+) follows world\.(?P<quantity>[a-z][a-z0-9_]*)"
    r" within (?P<value>\d+(?:\.\d+)?) ?(?P<unit>%|°C|[a-zA-Z°/]+)$"
)


class GrammarError(ValueError):
    """A scenario value that does not follow the grammar."""


def parse_duration(text: str) -> int:
    """Return a duration such as '7d', '250ms' or '1.5h' in integer nanoseconds."""
    match = _DURATION.match(str(text).strip())
    if not match:
        raise GrammarError(
            f"invalid duration {text!r}, expected a number and a unit "
            "(us, ms, s, min, h, d), for example 30s or 1.5h"
        )
    value = Fraction(match.group(1)) * _UNITS_NS[match.group(2)]
    if value.denominator != 1:
        raise GrammarError(f"duration {text!r} is not a whole number of nanoseconds")
    return int(value)


def format_duration(ns: int) -> str:
    """Shortest exact text for a duration in nanoseconds, for messages."""
    for unit in ("d", "h", "min", "s", "ms", "us"):
        if ns % _UNITS_NS[unit] == 0 and ns >= _UNITS_NS[unit]:
            return f"{ns // _UNITS_NS[unit]}{unit}"
    return f"{ns}ns"


def _clock_ns(hours: str, minutes: str, seconds: str | None) -> int:
    h, m, s = int(hours), int(minutes), int(seconds or 0)
    if h > 23 or m > 59 or s > 59:
        raise GrammarError(
            f"invalid time of day {hours}:{minutes}" + (f":{seconds}" if seconds else "")
        )
    return h * H + m * MIN + s * S


@dataclass(frozen=True)
class At:
    """A single moment.

    With ``clock`` (``day 3 18:00``, ``18:00``) the offset counts from midnight
    on day 1; otherwise (``2h``) it counts from the start of the scenario.
    """

    offset_ns: int
    clock: bool = False

    def from_start(self, start_time_of_day_ns: int = 0) -> int:
        """Offset from the start of the scenario, given the time of day of ``start``."""
        return self.offset_ns - start_time_of_day_ns if self.clock else self.offset_ns


@dataclass(frozen=True)
class Every:
    """A repetition: every period_ns from first_ns, or on a weekday at a time."""

    first_ns: int
    period_ns: int
    weekday: str | None = None
    time_of_day_ns: int | None = None


def parse_at(text: str) -> At:
    text = str(text).strip()
    if match := _AT_DAY.match(text):
        day = int(match.group(1))
        if day < 1:
            raise GrammarError("days are counted from 1")
        return At((day - 1) * DAY + _clock_ns(*match.groups()[1:]), clock=True)
    if match := _AT_CLOCK.match(text):
        return At(_clock_ns(*match.groups()), clock=True)
    try:
        return At(parse_duration(text))
    except GrammarError:
        raise GrammarError(
            f"invalid 'at' {text!r}, expected 'day 3 18:00', '18:00' or a duration like '2h'"
        ) from None


def parse_every(text: str) -> Every:
    text = str(text).strip()
    if match := _EVERY_DAY.match(text):
        tod = _clock_ns(*match.groups())
        return Every(first_ns=tod, period_ns=DAY, time_of_day_ns=tod)
    if match := _EVERY_WEEKDAY.match(text):
        tod = _clock_ns(*match.groups()[1:])
        return Every(first_ns=-1, period_ns=7 * DAY, weekday=match.group(1), time_of_day_ns=tod)
    try:
        period = parse_duration(text)
    except GrammarError:
        raise GrammarError(
            f"invalid 'every' {text!r}, expected 'day at 10:12', 'monday at 08:00' "
            "or a duration like '30min'"
        ) from None
    if period <= 0:
        raise GrammarError("'every' needs a period longer than zero")
    return Every(first_ns=period, period_ns=period)


@dataclass(frozen=True)
class QuantityCheck:
    part: str
    quantity: str
    op: str
    value: float
    unit: str | None
    when: str  # "always", "end" or "at"
    at: At | None = None


@dataclass(frozen=True)
class EventCheck:
    event: str
    within_ns: int
    after_part: str
    after_action: str
    of: str | None = None  # output of <part> (M9): that part only
    entity: str | None = None  # ha_state of <entity> (M11): that entity only


@dataclass(frozen=True)
class FollowCheck:
    """A Home Assistant entity's values follow a quantity of the world (M8)."""

    entity: str
    quantity: str
    within: float
    unit: str


@dataclass(frozen=True)
class ShowsCheck:
    """A screen the firmware writes shows a text (the Minitel, M10): at the end of the
    run, or within a window after each time the scenario does an action."""

    part: str
    text: str
    within_ns: int | None = None  # None: at the end
    after_part: str | None = None
    after_action: str | None = None


def parse_check(text: str) -> QuantityCheck | EventCheck | FollowCheck | ShowsCheck:
    text = " ".join(str(text).split())
    if match := _SHOWS_CHECK.match(text):
        if match.group("end"):
            return ShowsCheck(match.group("of"), match.group("text"))
        part, action = match.group("after").split(".")
        return ShowsCheck(
            match.group("of"), match.group("text"), parse_duration(match.group("within")),
            part, action,
        )  # fmt: skip
    if match := _FOLLOW_CHECK.match(text):
        return FollowCheck(
            match.group("entity"), match.group("quantity"), float(match.group("value")),
            match.group("unit"),
        )  # fmt: skip
    if match := _EVENT_CHECK.match(text):
        part, action = match.group("after").split(".")
        event = match.group("event").split(" ")[0]
        within = parse_duration(match.group("within"))
        return EventCheck(event, within, part, action, match.group("of"), match.group("entity"))
    if match := _QUANTITY_CHECK.match(text):
        part, quantity = match.group("ref").split(".")
        when, at = match.group("when"), None
        if when == "at end":
            when = "end"
        elif when.startswith("at "):
            when, at = "at", parse_at(when[3:])
        return QuantityCheck(
            part,
            quantity,
            match.group("op"),
            float(match.group("value")),
            match.group("unit"),
            when,
            at,
        )
    raise GrammarError(
        f"invalid check {text!r}, expected for example 'batterie.voltage > 3.3 V always' "
        "or 'ha_notification within 30s after reed_trappe.open' "
        "or 'sensor.station_temperature follows world.temperature within 0.1 °C' "
        "or 'display of minitel shows \"allumée\" within 30s after minitel.envoi'"
    )
