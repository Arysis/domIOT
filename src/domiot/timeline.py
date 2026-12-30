"""The scenario as a list of dated actions, and how simulated times are written.

``domiot check`` has already validated the scenario; this module turns its
``events`` into the exact moments (integer nanoseconds from the start of the
run) at which the orchestrator changes a pin.

Clock times (``day 3 18:00``, ``every day at 10:12``) are read in the scenario's
time zone. With ``timezone: Europe/Paris`` they follow daylight saving time, as
Home Assistant does: ``every day at 10:12`` stays at 10:12 on the wall clock, and
the day of the change lasts 23 or 25 hours. A clock time that does not exist that
day (the hour skipped in spring) comes one hour later; one that comes twice (in
autumn) is taken the first time. Without ``timezone`` the offset of ``start``
holds for the whole run (ADR 0006).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import controls
from . import scenario as grammar

# Actions on a part watched by a GPIO: True puts the pin in its active state (the
# opposite of the pull resistor), False brings it back to rest. For a reed switch,
# "open" means that what it watches opens (the flap, the door): the magnet moves
# away and the switch changes state; whether its contact then closes or opens is
# the part's ``normally`` (parts.yaml, finding 26).
PIN_ACTIONS: dict[str, dict[str, bool]] = {
    "reed_switch": {"open": True, "close": False},
    "hall_sensor": {"magnet_near": True, "magnet_away": False},
    "push_button": {"press": True, "release": False},
    "limit_switch": {"press": True, "release": False},
    "float_switch": {"rise": True, "fall": False},
    "slide_switch": {"on": True, "off": False},
    "pir": {"motion": True, "still": False},
    "vibration_sensor": {"shake": True, "still": False},
    "touch_sensor": {"touch": True, "release": False},
    "flame_sensor": {"flame": True, "no_flame": False},
    "tilt_switch": {"tilt": True, "level": False},
    "sound_sensor": {"noise": True, "quiet": False},
}
# Modules that are active low (unless the part says active: high)
ACTIVE_LOW = {"flame_sensor", "relay_board"}
# What undoes an action at the end of its "for"
_UNDO = {
    "open": "close",
    "magnet_near": "magnet_away",
    "press": "release",
    "on": "off",
    "motion": "still",
    "shake": "still",
    "touch": "release",
    "flame": "no_flame",
    "tilt": "level",
    "noise": "quiet",
    "rise": "fall",
}


def active_high(part: dict) -> bool:
    """Whether the pin of an input the scenario drives is high while it is active:
    a contact pulls against its pull resistor (and ``normally: closed`` turns that
    around); a module drives its output, high unless ``active: low`` (or a module
    that is active low by default, like the flame sensor). A PNP transistor's too, and a common anode display's."""
    if part.get("type") == "transistor":
        return part.get("kind", "npn") in ("npn", "nmos")
    if part.get("type") == "seven_segment":
        return bool(part.get("common", "cathode") == "cathode")
    if "pull" in part:
        high = bool(part["pull"] == "down")
    else:
        default = "low" if part.get("type") in ACTIVE_LOW else "high"
        high = bool(part.get("active", default) == "high")
    if part.get("normally") == "closed":
        high = not high
    return high


@dataclass(frozen=True, order=True)
class Action:
    """One thing the scenario does, at t_ns from the start of the run."""

    t_ns: int
    order: int  # keeps the file order for actions at the same time
    target: str  # part id, or "weather"
    action: str
    rule: int  # index of the event rule in the scenario
    # How long it lasts, for an action that nothing undoes (the weather's "for")
    length_ns: int | None = field(default=None, compare=False)

    @property
    def ref(self) -> str:
        return f"{self.target}.{self.action}"


def zone_of(name: str) -> ZoneInfo:
    """The IANA time zone ``name`` (Europe/Paris); ValueError if unknown."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(
            f"unknown time zone {name!r}: write an IANA name such as Europe/Paris"
        ) from None


def _us(delta: timedelta) -> int:
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


class Clock:
    """Simulated times as dates and clock times.

    Day 1 is the date of ``start``, and each day begins at midnight in the
    scenario's time zone. Without ``start`` the run begins at midnight on day 1
    and every day lasts 24 hours.
    """

    def __init__(self, start: datetime | None = None, zone: tzinfo | None = None):
        if start is not None:
            if zone is not None:
                start = start.astimezone(zone) if start.tzinfo else start.replace(tzinfo=zone)
            elif start.tzinfo is None:
                start = start.replace(tzinfo=UTC)  # refused by domiot check anyway
            zone = start.tzinfo
        self.start = start
        self.zone = zone

    @classmethod
    def of(cls, scenario: dict) -> Clock:
        text, name = scenario.get("start"), scenario.get("timezone")
        start = datetime.fromisoformat(text) if isinstance(text, str) else None
        return cls(start, zone_of(name) if isinstance(name, str) and start else None)

    @property
    def tod_ns(self) -> int:
        """The time of day at the start."""
        if self.start is None:
            return 0
        s = self.start
        return ((s.hour * 60 + s.minute) * 60 + s.second) * grammar.S + s.microsecond * grammar.US

    def weekday(self) -> int:
        assert self.start is not None, "a weekday needs the scenario's start"
        return self.start.weekday()

    def at(self, day: int, tod_ns: int) -> int:
        """From the start of the run to ``tod_ns`` after midnight on day ``day``
        (1 is the first day), on the wall clock; negative if before the start."""
        if self.start is None:
            return (day - 1) * grammar.DAY + tod_ns
        midnight = datetime.combine(self.start.date() + timedelta(days=day - 1), time())
        # fold=0: a time skipped in spring reads as before the change, so one hour later
        wall = (midnight + timedelta(microseconds=tod_ns // grammar.US)).replace(tzinfo=self.zone)
        return _us(wall.astimezone(UTC) - self.start.astimezone(UTC)) * grammar.US + (
            tod_ns % grammar.US
        )

    def moment(self, at: grammar.At) -> int:
        """An ``at`` as an offset from the start of the run."""
        if not at.clock:
            return at.offset_ns
        day, tod = divmod(at.offset_ns, grammar.DAY)
        return self.at(day + 1, tod)

    def local(self, t_ns: int) -> datetime | None:
        if self.start is None:
            return None
        instant = self.start.astimezone(UTC) + timedelta(microseconds=t_ns // grammar.US)
        return instant.astimezone(self.zone)

    def label(self, t_ns: int) -> str:
        """'day 2 06:00:04.250' for a time from the start of the run (milliseconds kept)."""
        local = self.local(t_ns)
        if local is None or self.start is None:
            day, rest = divmod(t_ns, grammar.DAY)
            ms = rest // grammar.MS
            hours, ms = divmod(ms, 3_600_000)
            minutes, ms = divmod(ms, 60_000)
            seconds, ms = divmod(ms, 1000)
            return f"day {day + 1} {hours:02d}:{minutes:02d}:{seconds:02d}.{ms:03d}"
        day = (local.date() - self.start.date()).days + 1
        return f"day {day} {local:%H:%M:%S}.{local.microsecond // 1000:03d}"

    def wall(self, t_ns: int) -> str | None:
        """The date and time in the scenario's time zone, or None without ``start``."""
        local = self.local(t_ns)
        return None if local is None else local.isoformat(timespec="milliseconds")


def start_of(scenario: dict) -> datetime | None:
    return Clock.of(scenario).start


def expand(scenario: dict, duration_ns: int) -> list[Action]:
    """Every action of the scenario in [0, duration_ns), in time order.

    An event with ``for`` on a part adds the opposite action that much later
    (``open`` then ``close``); those that would fall after the end are left out.
    The weather's ``for`` stays on its action (``length_ns``) for the energy model.
    """
    clock = Clock.of(scenario)
    moments: list[tuple[int, str, int, int | None]] = []  # (t, "part.action", rule, length)
    for rule, event in enumerate(scenario.get("events") or []):
        ref = event["do"]
        if "at" in event:
            times = [clock.moment(grammar.parse_at(event["at"]))]
        elif "every" in event:
            times = _repeat(clock, grammar.parse_every(event["every"]), duration_ns)
        else:
            times = [0]
        length = grammar.parse_duration(event["for"]) if "for" in event else None
        target, action = ref.split(".", 1)
        undo = _UNDO.get(action) or controls.undo(action)
        for t in times:
            if undo and length is not None:
                moments.append((t, ref, rule, None))
                moments.append((t + length, f"{target}.{undo}", rule, None))
            else:
                moments.append((t, ref, rule, length))
    actions = []
    for order, (t, ref, rule, length) in enumerate(sorted(moments, key=lambda m: m[0])):
        if 0 <= t < duration_ns:
            target, action = ref.split(".", 1)
            actions.append(Action(t, order, target, action, rule, length))
    return actions


def _repeat(clock: Clock, every: grammar.Every, duration_ns: int) -> list[int]:
    if every.time_of_day_ns is None:  # a plain period, from the start
        return list(range(every.first_ns, duration_ns, every.period_ns))
    step, day = 1, 1
    if every.weekday:
        step = 7
        day += (grammar.WEEKDAYS.index(every.weekday) - clock.weekday()) % 7
    times = []
    while (t := clock.at(day, every.time_of_day_ns)) < duration_ns:
        if t >= 0:  # earlier on day 1 than the start: from the next one
            times.append(t)
        day += step
    return times


def day_clock(t_ns: int, start: datetime | None) -> str:
    """'day 2 06:00:04.250' for a time from the start of the run (fixed offset)."""
    return Clock(start).label(t_ns)


def wall_clock(t_ns: int, start: datetime | None) -> str | None:
    return Clock(start).wall(t_ns)


def span(ns: int) -> str:
    """A rough length for people, to the nearest minute: '6 h', '5 h 49 min', '3.0 s'."""
    if ns < grammar.MIN:
        return f"{ns / grammar.S:.1f} s"
    minutes = round(ns / grammar.MIN)
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h" if not minutes else f"{hours} h {minutes} min"
