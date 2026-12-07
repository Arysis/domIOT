"""The scenario as a list of dated actions, and how simulated times are written.

``domiot check`` has already validated the scenario; this module turns its
``events`` into the exact moments (integer nanoseconds from the start of the
run) at which the orchestrator changes a pin.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from . import scenario as grammar

# Actions on a part watched by a GPIO: True puts the pin in its active state (the
# opposite of the pull resistor), False brings it back to rest. For a reed switch,
# "open" means that what it watches opens (the flap, the door): the magnet moves and
# the switch connects the pin to the other rail.
PIN_ACTIONS: dict[str, dict[str, bool]] = {
    "reed_switch": {"open": True, "close": False},
    "hall_sensor": {"magnet_near": True, "magnet_away": False},
    "push_button": {"press": True, "release": False},
}
# What undoes an action at the end of its "for"
_UNDO = {"open": "close", "magnet_near": "magnet_away", "press": "release"}


@dataclass(frozen=True, order=True)
class Action:
    """One thing the scenario does, at t_ns from the start of the run."""

    t_ns: int
    order: int  # keeps the file order for actions at the same time
    target: str  # part id, or "weather"
    action: str
    rule: int  # index of the event rule in the scenario

    @property
    def ref(self) -> str:
        return f"{self.target}.{self.action}"


def start_of(scenario: dict) -> datetime | None:
    text = scenario.get("start")
    return datetime.fromisoformat(text) if isinstance(text, str) else None


def _time_of_day_ns(start: datetime | None) -> int:
    if start is None:
        return 0
    seconds = (start.hour * 60 + start.minute) * 60 + start.second
    return seconds * grammar.S + start.microsecond * grammar.US


def _first_weekday_ns(start: datetime, weekday: str, time_of_day_ns: int) -> int:
    """Offset from midnight on day 1 of the first such weekday at that time."""
    days = (grammar.WEEKDAYS.index(weekday) - start.weekday()) % 7
    return days * grammar.DAY + time_of_day_ns


def expand(scenario: dict, duration_ns: int) -> list[Action]:
    """Every action of the scenario in [0, duration_ns), in time order.

    An event with ``for`` on a part adds the opposite action that much later
    (``open`` then ``close``); those that would fall after the end are left out.
    The weather's ``for`` is kept for the energy model (M3).
    """
    start = start_of(scenario)
    tod = _time_of_day_ns(start)
    moments: list[tuple[int, str, int]] = []  # (t, "part.action", rule)
    for rule, event in enumerate(scenario.get("events") or []):
        ref = event["do"]
        if "at" in event:
            times = [grammar.parse_at(event["at"]).from_start(tod)]
        elif "every" in event:
            every = grammar.parse_every(event["every"])
            if every.weekday:
                assert start is not None and every.time_of_day_ns is not None
                first = _first_weekday_ns(start, every.weekday, every.time_of_day_ns) - tod
            elif every.time_of_day_ns is not None:
                first = every.first_ns - tod
            else:
                first = every.first_ns
            while first < 0:
                first += every.period_ns
            times = list(range(first, duration_ns, every.period_ns))
        else:
            times = [0]
        length = grammar.parse_duration(event["for"]) if "for" in event else None
        target, action = ref.split(".", 1)
        for t in times:
            moments.append((t, ref, rule))
            if length is not None and action in _UNDO:
                moments.append((t + length, f"{target}.{_UNDO[action]}", rule))
    actions = []
    for order, (t, ref, rule) in enumerate(sorted(moments, key=lambda m: m[0])):
        if 0 <= t < duration_ns:
            target, action = ref.split(".", 1)
            actions.append(Action(t, order, target, action, rule))
    return actions


def day_clock(t_ns: int, start: datetime | None) -> str:
    """'day 2 06:00:04.25' for a time from the start of the run (milliseconds kept)."""
    total = _time_of_day_ns(start) + t_ns
    day, rest = divmod(total, grammar.DAY)
    ms = rest // grammar.MS
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    seconds, ms = divmod(ms, 1000)
    return f"day {day + 1} {hours:02d}:{minutes:02d}:{seconds:02d}.{ms:03d}"


def wall_clock(t_ns: int, start: datetime | None) -> str | None:
    """The date and time in the scenario's time zone, or None without ``start``."""
    if start is None:
        return None
    return (start + timedelta(microseconds=t_ns // grammar.US)).isoformat(timespec="milliseconds")


def span(ns: int) -> str:
    """A rough length for people: '6 h', '10 min', '3 s'."""
    if ns >= grammar.H and ns % grammar.H < grammar.MIN:
        return f"{ns // grammar.H} h"
    if ns >= grammar.H:
        return f"{ns // grammar.H} h {ns % grammar.H // grammar.MIN} min"
    if ns >= grammar.MIN:
        return f"{round(ns / grammar.MIN)} min"
    return f"{ns / grammar.S:.1f} s"
